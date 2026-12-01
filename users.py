"""
Пользователи «Меню под бюджет»: вход по одноразовому коду с почты, сессии, лимиты, хранение настроек.

Хранилище — SQLite users.db рядом с программой. Пароли не хранятся вообще; коды и токены сессий —
только в виде HMAC-хешей. Письма отправляются через SMTP из .env:
  SMTP_HOST, SMTP_PORT (465 — SSL, 587 — STARTTLS), SMTP_USER, SMTP_PASSWORD, SMTP_FROM
"""
import hashlib
import hmac
import json
import logging
import re
import secrets
import smtplib
import sqlite3
import threading
import time
from email.message import EmailMessage
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "users.db"
log = logging.getLogger("users")
_local = threading.local()

CODE_TTL = 10 * 60            # код действует 10 минут
CODE_ATTEMPTS = 5             # попыток ввода на один код
SESSION_TTL = 60 * 86400      # вход запоминается на 60 дней
EMAIL_RE = re.compile(r"^[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, created REAL NOT NULL,
                                 last_login REAL, state TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS codes(email TEXT PRIMARY KEY, code_hash TEXT NOT NULL, expires REAL NOT NULL,
                                 attempts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS guests(id INTEGER PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, created REAL NOT NULL,
                                  last_seen REAL NOT NULL, state TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS events(kind TEXT NOT NULL, subject TEXT NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS events_idx ON events(kind, subject, ts);
CREATE TABLE IF NOT EXISTS shares(token TEXT PRIMARY KEY, owner INTEGER NOT NULL, created REAL NOT NULL,
                                  data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS shares_owner ON shares(owner);
"""

# лимиты: (вид события, окно в секундах, максимум)
LIMITS = {
    "code_email_min": ("code_email", 60, 1),        # не чаще раза в минуту на адрес
    "code_email_day": ("code_email", 86400, 10),    # и не больше 10 писем в сутки
    "code_ip": ("code_ip", 3600, 20),               # с одного IP — 20 писем в час
    "verify_ip": ("verify_ip", 3600, 60),           # попыток ввода кода с IP в час
    "plan_user": ("plan_user", 3600, 40),           # подборов меню в час на пользователя
    "photo_user": ("photo_user", 3600, 30),         # «Другое фото» / загрузок в час
    "guest_ip": ("guest_ip", 3600, 30),             # новых гостей с одного IP в час
}
GUEST_TTL = 30 * 86400        # гостевое меню хранится 30 дней с последнего визита


class AuthError(Exception):
    """Ошибка входа — текст можно показать пользователю."""


class RateLimited(AuthError):
    pass


def db() -> sqlite3.Connection:
    con = getattr(_local, "con", None)
    if con is None:
        con = sqlite3.connect(DB, timeout=10, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        _local.con = con
    return con


def _h(secret: str, value: str) -> str:
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()


def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise AuthError("Проверьте адрес почты.")
    return email


# ------------------------------------------------------------------ лимиты
def hit(limit: str, subject: str) -> None:
    """Учесть событие; если лимит превышен — RateLimited."""
    kind, window, mx = LIMITS[limit]
    now = time.time()
    con = db()
    n = con.execute("SELECT COUNT(*) FROM events WHERE kind=? AND subject=? AND ts>?",
                    (kind, subject, now - window)).fetchone()[0]
    if n >= mx:
        raise RateLimited("Слишком много попыток. Попробуйте позже." if window > 60
                          else "Код уже отправлен — новый можно запросить через минуту.")


def record(kind: str, subject: str) -> None:
    con = db()
    con.execute("INSERT INTO events VALUES (?,?,?)", (kind, subject, time.time()))
    if secrets.randbelow(200) == 0:                                  # изредка чистим старое
        con.execute("DELETE FROM events WHERE ts<?", (time.time() - 2 * 86400,))
        con.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        con.execute("DELETE FROM codes WHERE expires<?", (time.time(),))
        con.execute("DELETE FROM guests WHERE last_seen<?", (time.time() - GUEST_TTL,))


def limit(limit_name: str, subject: str) -> None:
    hit(limit_name, subject)
    record(LIMITS[limit_name][0], subject)


# ------------------------------------------------------------------ почта
def send_mail(env: dict, to: str, subject: str, text: str) -> None:
    host = env.get("SMTP_HOST")
    if not host:
        if env.get("WEB_DEV") == "1":
            log.warning("WEB_DEV: письмо для %s не отправлено (SMTP не настроен): %s", to, text)
            return
        raise AuthError("Отправка писем не настроена. Напишите администратору сервиса.")
    msg = EmailMessage()
    msg["From"] = env.get("SMTP_FROM") or env.get("SMTP_USER")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    port = int(env.get("SMTP_PORT", 465))
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20) as s:
                s.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.starttls()
                s.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
                s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        log.error("SMTP: %s", e)
        raise AuthError("Не получилось отправить письмо. Попробуйте ещё раз через пару минут.") from e


# ------------------------------------------------------------------ код и сессии
def request_code(env: dict, email: str, ip: str) -> str:
    email = normalize_email(email)
    hit("code_email_min", email)
    hit("code_email_day", email)
    hit("code_ip", ip)
    code = f"{secrets.randbelow(10**6):06d}"
    site = env.get("SITE_NAME", "Меню под бюджет")
    send_mail(env, email, f"Код для входа: {code}",
              f"Ваш код для входа в «{site}»: {code}\n\nКод действует 10 минут. "
              f"Если вы не запрашивали код — просто удалите это письмо.\n")
    record("code_email", email)
    record("code_ip", ip)
    db().execute("INSERT OR REPLACE INTO codes VALUES (?,?,?,0)",
                 (email, _h(env["SECRET"], "code:" + email + ":" + code), time.time() + CODE_TTL))
    return email


def verify_code(env: dict, email: str, code: str, ip: str) -> tuple[int, str]:
    """Проверить код. Возвращает (user_id, токен сессии)."""
    email = normalize_email(email)
    limit("verify_ip", ip)
    code = re.sub(r"\D", "", code or "")
    con = db()
    row = con.execute("SELECT code_hash, expires, attempts FROM codes WHERE email=?", (email,)).fetchone()
    if not row or row[1] < time.time():
        raise AuthError("Код устарел — запросите новый.")
    if row[2] >= CODE_ATTEMPTS:
        raise AuthError("Слишком много неверных попыток — запросите новый код.")
    if not hmac.compare_digest(row[0], _h(env["SECRET"], "code:" + email + ":" + code)):
        con.execute("UPDATE codes SET attempts=attempts+1 WHERE email=?", (email,))
        raise AuthError("Неверный код.")
    con.execute("DELETE FROM codes WHERE email=?", (email,))
    now = time.time()
    con.execute("INSERT OR IGNORE INTO users(email, created) VALUES (?,?)", (email, now))
    uid = con.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()[0]
    con.execute("UPDATE users SET last_login=? WHERE id=?", (now, uid))
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions VALUES (?,?,?)", (_h(env["SECRET"], "s:" + token), uid, now + SESSION_TTL))
    return uid, token


def session_user(env: dict, token: str | None) -> dict | None:
    if not token or len(token) > 100:
        return None
    row = db().execute("SELECT u.id, u.email FROM sessions s JOIN users u ON u.id=s.user_id "
                       "WHERE s.token_hash=? AND s.expires>?",
                       (_h(env["SECRET"], "s:" + token), time.time())).fetchone()
    return {"id": row[0], "email": row[1]} if row else None


def logout(env: dict, token: str | None) -> None:
    if token:
        db().execute("DELETE FROM sessions WHERE token_hash=?", (_h(env["SECRET"], "s:" + token),))


def csrf(env: dict, token: str) -> str:
    return _h(env["SECRET"], "csrf:" + token)[:32]


def delete_user(uid: int) -> None:
    con = db()
    con.execute("DELETE FROM shares WHERE owner=?", (uid,))
    con.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    con.execute("DELETE FROM users WHERE id=?", (uid,))


# ------------------------------------------------------------------ гости (без регистрации)
# Гость — человек без входа по почте. Его меню хранится на сервере по случайной cookie gid.
# Внутри программы гость — отрицательный id (-guest_id), чтобы лимиты и блокировки работали одинаково.
def create_guest(env: dict, ip: str) -> tuple[int, str]:
    limit("guest_ip", ip)
    token = secrets.token_urlsafe(32)
    now = time.time()
    cur = db().execute("INSERT INTO guests(token_hash, created, last_seen) VALUES (?,?,?)",
                       (_h(env["SECRET"], "g:" + token), now, now))
    return -cur.lastrowid, token


def guest_id(env: dict, token: str | None) -> int | None:
    if not token or len(token) > 100:
        return None
    con = db()
    row = con.execute("SELECT id, last_seen FROM guests WHERE token_hash=?", (_h(env["SECRET"], "g:" + token),)).fetchone()
    if not row:
        return None
    if time.time() - row[1] > 3600:
        con.execute("UPDATE guests SET last_seen=? WHERE id=?", (time.time(), row[0]))
    return -row[0]


def delete_guest(gid: int) -> None:
    db().execute("DELETE FROM shares WHERE owner=?", (gid,))
    db().execute("DELETE FROM guests WHERE id=?", (-gid,))


def adopt_guest(gid: int, uid: int) -> None:
    """Гость вошёл по почте: его меню и настройки переходят в аккаунт, если там ещё нет меню
    или гостевое новее."""
    g = load_state(gid)
    if g.get("plan") or g.get("cfg"):
        u = load_state(uid)
        if not u.get("plan") or g.get("plan"):
            u.update({k: v for k, v in g.items() if k in ("cfg", "seed", "plan", "photo_idx")})
            save_state(uid, u)
    db().execute("UPDATE shares SET owner=? WHERE owner=?", (uid, gid))   # ссылки «Поделиться» продолжают работать
    delete_guest(gid)


# ------------------------------------------------------------------ «Поделиться меню»
# Снимок меню (блюда по дням, магазин, суммы) без почты и других данных о человеке — по публичной ссылке /m/<token>.
def create_share(owner: int, data: dict) -> str:
    token = secrets.token_urlsafe(8)
    db().execute("INSERT INTO shares(token, owner, created, data) VALUES (?,?,?,?)",
                 (token, owner, time.time(), json.dumps(data, ensure_ascii=False)))
    return token


def get_share(token: str) -> dict | None:
    if not token or len(token) > 20:
        return None
    row = db().execute("SELECT data FROM shares WHERE token=?", (token,)).fetchone()
    return json.loads(row[0]) if row else None


# ------------------------------------------------------------------ состояние пользователя
def load_state(uid: int) -> dict:
    if uid < 0:
        row = db().execute("SELECT state FROM guests WHERE id=?", (-uid,)).fetchone()
    else:
        row = db().execute("SELECT state FROM users WHERE id=?", (uid,)).fetchone()
    st = json.loads(row[0]) if row and row[0] else {}
    st.setdefault("cfg", {})
    st.setdefault("seed", 0)
    st.setdefault("plan", None)
    return st


def save_state(uid: int, st: dict) -> None:
    data = json.dumps(st, ensure_ascii=False)
    if uid < 0:
        db().execute("UPDATE guests SET state=? WHERE id=?", (data, -uid))
    else:
        db().execute("UPDATE users SET state=? WHERE id=?", (data, uid))


def stats() -> dict:
    con = db()
    now = time.time()
    return {"users": con.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "active_7d": con.execute("SELECT COUNT(*) FROM users WHERE last_login>?", (now - 7 * 86400,)).fetchone()[0],
            "new_7d": con.execute("SELECT COUNT(*) FROM users WHERE created>?", (now - 7 * 86400,)).fetchone()[0],
            "guests_7d": con.execute("SELECT COUNT(*) FROM guests WHERE last_seen>?", (now - 7 * 86400,)).fetchone()[0]}
