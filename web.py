#!/usr/bin/env python3
"""
Веб-интерфейс «Меню под бюджет» — только стандартная библиотека Python.

Путь пользователя (мобильный интерфейс, нижняя навигация из 4 вкладок):
  /setup?step=1..3 — мастер: семья и дни → бюджет на неделю и магазины → пожелания → «Подобрать меню»
  /                — «Неделя»: бюджет, дни недели, блюда выбранного дня
  /dishes          — «Блюда»: все блюда периода, замена (/swap/<блюдо>), «Подобрать другие блюда»
  /list            — «Покупки»: список по отделам, галочки, выбор товара (/item/<продукт>), отправка списка
  /account         — «Профиль»: сохранение по почте, настройки, удаление данных

Многопользовательский режим: вход по коду с почты (users.py), у каждого пользователя свои настройки,
меню и фото. Сервис слушает 127.0.0.1 и открывается наружу через nginx с HTTPS (см. README).
Настройки в .env: WEB_PORT (8080), WEB_HOST (127.0.0.1), SECRET (создаётся сам), SMTP_*, ADMIN_EMAILS,
SITE_NAME, SITE_HOST, OPERATOR_NAME, OPERATOR_CONTACT, WEB_DEV=1 (коды входа пишутся в журнал вместо почты).
"""
import base64
import re
import hashlib
import hmac
import html
import json
import logging
import secrets
import threading
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from email.parser import BytesParser
from email.policy import default as email_default
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, quote, unquote

import dish_art
import favicon
import seo_menus
import photos
import planner
import users

BASE = Path(__file__).resolve().parent
ENV = BASE / ".env"
STATE = BASE / "web_state.json"
PHOTOS = BASE / "photos"
PHOTO_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("web")
_req = threading.local()            # текущий запрос: пользователь, CSRF-токен, состояние
_user_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()
PLAN_SEM = threading.BoundedSemaphore(2)   # одновременно подбираются не больше двух меню


def user_lock(uid: int) -> threading.Lock:
    with _locks_guard:
        return _user_locks.setdefault(uid, threading.Lock())
E = html.escape
WEEKDAYS_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]


# ------------------------------------------------------------------ env / state
def read_env() -> dict:
    env = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def ensure_secret(env: dict) -> dict:
    """Секрет для подписи кодов и сессий — создаётся один раз и хранится в .env."""
    if not env.get("SECRET"):
        with open(ENV, "a", encoding="utf-8") as f:
            f.write(f"\nSECRET={secrets.token_urlsafe(32)}\n")
        ENV.chmod(0o600)
        env = read_env()
    return env


def migrate_old_state(env: dict, uid: int, email: str) -> None:
    """Меню из однопользовательской версии (web_state.json) переносится администратору при первом входе."""
    admins = {e.strip().lower() for e in env.get("ADMIN_EMAILS", "").split(",") if e.strip()}
    if email in admins and STATE.exists() and not users.load_state(uid).get("plan"):
        users.save_state(uid, json.loads(STATE.read_text(encoding="utf-8")))
        STATE.rename(STATE.with_suffix(".migrated"))
        log.info("Перенесено старое меню пользователю %s", email)


def now_msk() -> datetime:
    """Время пользователя: сервис для Москвы и области, а часы сервера могут идти по UTC."""
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Europe/Moscow"))


def cfg_of(st: dict) -> dict:
    c = {**planner.DEFAULTS, **st.get("cfg", {})}
    if "start_day" not in st.get("cfg", {}):       # новое меню — с сегодняшнего дня
        c["start_day"] = now_msk().weekday()
    if "lunch" not in st.get("cfg", {}) and "lunch_days" in c:      # настройки прошлой версии
        c["lunch"] = {(5, 6): "weekend", tuple(range(7)): "always", (): "never"}.get(tuple(c["lunch_days"]), "weekend")
    c["variety_breakfast"] = c["variety_breakfast"] or 3
    c["variety_main"] = c["variety_main"] or 4
    c["must"], c["only_selected"] = [], False                       # выбор блюд теперь — заменой вариантов
    return c


def generate(st: dict, avoid: list | None = None) -> None:
    users.limit("plan_user", str(_req.uid))
    st["seed"] = st.get("seed", 0) + 1
    c = {**cfg_of(st), "seed": st["seed"], "avoid": avoid or []}
    if not PLAN_SEM.acquire(timeout=45):
        raise planner.PlanError("Сервер сейчас занят подбором меню для других семей — попробуйте через минуту.")
    try:
        p = planner.make_plan(c)
    finally:
        PLAN_SEM.release()
    d = asdict(p)
    d["fits"] = p.fits
    d["created"] = now_msk().strftime("%d.%m %H:%M")
    d["tier"] = c["tier"]
    st["plan"] = d
    st.setdefault("cfg", {})["start_day"] = int(c["start_day"])   # «сегодня» считаем от дня, с которого меню


MANIFEST = json.dumps({"name": "Парампару — меню под бюджет", "short_name": "Парампару", "start_url": "/",
                       "display": "standalone", "background_color": "#F6F3EC", "theme_color": "#1F6B4A",
                       "icons": [{"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
                                 {"src": "/favicon.svg", "sizes": "any", "type": "image/svg+xml"}]},
                      ensure_ascii=False).encode()
ICONS_STATIC = {
    "/favicon.svg": (favicon.SVG, "image/svg+xml"),
    "/favicon.ico": (favicon.ICO, "image/x-icon"),
    "/apple-touch-icon.png": (favicon.APPLE_PNG, "image/png"),
    "/icon-512.png": (favicon.PNG_512, "image/png"),
    "/site.webmanifest": (MANIFEST, "application/manifest+json"),
}
HEAD_ICONS = ('<link rel=icon href="/favicon.ico" sizes="48x48"><link rel=icon href="/favicon.svg" type="image/svg+xml">'
              '<link rel=apple-touch-icon href="/apple-touch-icon.png"><link rel=manifest href="/site.webmanifest">')


# ------------------------------------------------------------------ HTML: общее
CSS = """
:root{--bg:#F6F3EC;--card:#fff;--line:#E6E1D6;--ink:#1B1E1A;--muted:#5D635B;--acc:#1F6B4A;--tint:#E3EFE8;
--dark:#15513A;--warn:#B4501A;--wtint:#FBE9DC;--soft:#EFEBE1}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:560px;margin:0 auto;padding:16px 16px 24px}body.nav main{padding-bottom:100px}
h1,h2,h3,.h{font-family:Manrope,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;letter-spacing:-.01em}
h1{font-size:26px;line-height:1.15;margin:4px 0 14px;font-weight:800}h2{font-size:19px;margin:0 0 10px;font-weight:800}
h3{font-size:16px;margin:0;font-weight:700}a{color:var(--acc)}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:16px;margin-bottom:12px}
.card.flat{padding:0;overflow:hidden}.tint{background:var(--tint);border-color:var(--tint)}
.bad{background:var(--wtint);border-color:var(--wtint);color:#6E2D0B}
.guest{background:#FFF4E5;border-color:#F3DDB8}
.muted{color:var(--muted);font-size:14px}.small{font-size:13px}.row{display:flex;justify-content:space-between;gap:12px;align-items:center}
.btn,button{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;min-height:56px;border:0;border-radius:16px;
background:var(--acc);color:#fff;font:700 16px/1.2 Manrope,system-ui,sans-serif;margin-top:10px;cursor:pointer;text-decoration:none;padding:0 16px;text-align:center}
.btn.sec,button.sec{background:#fff;color:var(--ink);border:1px solid var(--line)}
.btn.sm,button.sm{min-height:44px;border-radius:12px;font-size:15px;margin-top:0;width:auto}
button.link{background:none;color:var(--acc);min-height:44px;width:auto;margin:0;padding:0 4px;font-weight:600}
.danger{color:var(--warn)!important}
label{display:block}
input[type=email],input[type=number],input[type=text],input:not([type]),select{width:100%;min-height:52px;border:1px solid var(--line);
border-radius:14px;padding:0 14px;font:16px Inter,system-ui,sans-serif;background:#fff;color:var(--ink)}
.lab{font-size:14px;color:var(--muted);margin:0 0 6px;font-weight:500}
.field{margin:14px 0 0}.field:first-child{margin-top:0}
/* верхняя строка, назад */
.top{display:flex;align-items:center;gap:8px;min-height:44px;margin:-4px 0 6px}
.back{display:inline-flex;align-items:center;gap:4px;min-height:44px;color:var(--acc);text-decoration:none;font-weight:600}
/* нижняя навигация */
.bnav{position:fixed;left:0;right:0;bottom:0;background:rgba(255,255,255,.97);border-top:1px solid var(--line);
padding-bottom:env(safe-area-inset-bottom);z-index:5}
.bnav div{max-width:560px;margin:0 auto;display:grid;grid-template-columns:repeat(4,1fr)}
.bnav a{display:flex;flex-direction:column;align-items:center;gap:3px;padding:9px 0 10px;color:var(--muted);text-decoration:none;font-size:12px;font-weight:600;min-height:64px}
.bnav a.on{color:var(--acc)}.bnav svg{width:24px;height:24px}
/* чипы и плитки (радио/чекбоксы) */
.chips{display:flex;flex-wrap:wrap;gap:8px}.chips.nowrap{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;margin:0 -16px;padding:0 16px}
.chip{position:relative;display:inline-block}.chip input,.tile input{position:absolute;opacity:0;width:1px;height:1px}
.chip span,a.chip{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 16px;border-radius:22px;border:1px solid var(--line);
background:#fff;color:var(--ink);font-weight:600;font-size:15px;text-decoration:none;white-space:nowrap;cursor:pointer}
.chip input:checked+span,a.chip.on{background:var(--acc);border-color:var(--acc);color:#fff}
.chip input:focus-visible+span,.tile input:focus-visible+span{outline:2px solid var(--acc);outline-offset:2px}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:10px}.tiles.one{grid-template-columns:1fr}
.tile{position:relative;display:block}.tile span{display:block;height:100%;padding:12px 14px;border:1px solid var(--line);border-radius:14px;background:#fff;cursor:pointer;min-height:56px}
.tile b{display:block;font-weight:700}.tile small{display:block;color:var(--muted);font-size:13px;line-height:1.3;margin-top:2px}
.tile input:checked+span{border:2px solid var(--acc);padding:11px 13px;background:var(--tint)}
/* счётчик */
.ctr{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-top:1px solid var(--soft)}
.ctr:first-child{border-top:0;padding-top:0}.ctr .n{display:flex;align-items:center;gap:6px}
.ctr button{width:44px;min-height:44px;height:44px;margin:0;padding:0;border-radius:50%;background:#fff;color:var(--acc);border:1px solid var(--line);font-size:22px}
.ctr input{width:56px;min-height:44px;text-align:center;font-weight:700;font-size:18px;border:0;padding:0;-moz-appearance:textfield}
.ctr input::-webkit-inner-spin-button{display:none}
/* мастер */
.prog{height:6px;background:var(--line);border-radius:3px;overflow:hidden;margin:4px 0 6px}.prog i{display:block;height:100%;background:var(--acc);border-radius:3px}
/* бюджет */
.bar{height:10px;background:var(--soft);border-radius:5px;overflow:hidden;margin:10px 0 8px}.bar i{display:block;height:100%;background:var(--acc)}
.bar.over i{background:var(--warn)}
.big{font:800 30px/1.1 Manrope,system-ui,sans-serif}.pill{display:inline-block;padding:3px 10px;border-radius:12px;font-size:13px;font-weight:700;background:var(--tint);color:var(--dark)}
.pill.w{background:var(--wtint);color:var(--warn)}
/* дни */
.days{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin:4px 0 12px}
.days a{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:56px;border-radius:14px;background:#fff;border:1px solid var(--line);
color:var(--ink);text-decoration:none;font-weight:700;font-size:15px}
.days a.on{background:var(--acc);border-color:var(--acc);color:#fff}.days a i{width:6px;height:6px;border-radius:50%;margin-top:4px;background:transparent}
.days a i.c{background:var(--warn)}.days a.on i.c{background:#fff}
/* блюда */
.meal{display:flex;gap:12px;align-items:center;padding:12px;text-decoration:none;color:var(--ink)}
.meal+.meal{border-top:1px solid var(--soft)}
.ph{flex:none;width:76px;height:76px;border-radius:14px;overflow:hidden;background:var(--soft)}.ph img,.hero img{width:100%;height:100%;object-fit:cover;display:block}
.meal .t{flex:1;min-width:0}.meal .k{font-size:13px;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:.03em}
.meal h3{margin:2px 0 3px;font-size:16px;line-height:1.25}.tag{display:inline-block;font-size:12px;font-weight:700;padding:2px 8px;border-radius:10px;background:var(--wtint);color:var(--warn)}
.tag.g{background:var(--tint);color:var(--dark)}
.dish{display:flex;gap:12px;align-items:flex-start;padding:12px}.dish+.dish{border-top:1px solid var(--soft)}
.dish>a{flex:none;display:block}.dish .ph{display:block;width:64px;height:64px}.opt>.ph,.meal>.ph{display:block}.dish .t{flex:1;min-width:0}.dish h3 a{color:var(--ink);text-decoration:none}
.dish .sw{flex:none;align-self:center}
.tabs{display:grid;grid-template-columns:1fr 1fr;background:var(--soft);border-radius:14px;padding:4px;margin-bottom:12px}
.tabs a{display:flex;align-items:center;justify-content:center;min-height:44px;border-radius:11px;color:var(--muted);text-decoration:none;font-weight:700;font-size:15px}
.tabs a.on{background:#fff;color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.08)}
/* замена */
.opt{display:flex;gap:12px;align-items:center;padding:12px}.opt+.opt{border-top:1px solid var(--soft)}
.opt form{margin:0}.opt .t{flex:1;min-width:0}.delta{font-weight:700;white-space:nowrap}.delta.minus{color:var(--acc)}.delta.plus{color:var(--warn)}
/* покупки */
.grp{display:flex;justify-content:space-between;align-items:baseline;margin:18px 4px 6px}.grp h2{margin:0;font-size:17px}
.item{display:flex;gap:10px;align-items:center;padding:6px 6px 6px 12px;min-height:60px}.item+.item{border-top:1px solid var(--soft)}
.item>input{width:24px;height:24px;flex:none;accent-color:var(--acc);margin:0}
.item .t{flex:1;min-width:0;color:var(--ink);text-decoration:none}.item .nm{font-weight:600}.item .sku{font-size:13px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.item.done .nm{text-decoration:line-through;color:var(--muted)}.price{white-space:nowrap;font-weight:700}
.chev{flex:none;display:flex;align-items:center;justify-content:center;width:40px;height:44px;color:var(--muted);text-decoration:none;font-size:22px}
details>summary{cursor:pointer;list-style:none;min-height:44px;display:flex;align-items:center;justify-content:space-between;font-weight:700}
details>summary::-webkit-details-marker{display:none}details>summary:after{content:"›";transform:rotate(90deg);font-size:22px;color:var(--muted)}
details[open]>summary:after{transform:rotate(-90deg)}
/* рецепт */
.hero{width:100%;aspect-ratio:4/3;border-radius:20px;overflow:hidden;margin-bottom:8px;background:var(--soft)}
.facts{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 12px}.facts span{background:#fff;border:1px solid var(--line);border-radius:12px;padding:4px 10px;font-size:14px;font-weight:600}
.seg{display:grid;grid-template-columns:1fr 1fr;background:var(--soft);border-radius:14px;padding:4px;margin:0 0 12px}
.seg a{display:flex;align-items:center;justify-content:center;min-height:44px;border-radius:11px;text-decoration:none;color:var(--muted);font-weight:700}
.seg a.on{background:#fff;color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.08)}
.ings{list-style:none;padding:0;margin:0}.ings li{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-top:1px solid var(--soft)}.ings li:first-child{border-top:0}
.stp{display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--soft);cursor:pointer}.stp:first-child{border-top:0}
.stp input{width:24px;height:24px;flex:none;accent-color:var(--acc);margin:1px 0 0}.stp input:checked+span{color:var(--muted);text-decoration:line-through}
.stp b{color:var(--acc);margin-right:4px}
.kbju{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:8px;text-align:center}
.kbju div{background:var(--bg);border-radius:12px;padding:8px 2px}.kbju b{display:block;font-size:17px}
.setrow{display:flex;align-items:center;justify-content:space-between;min-height:56px;color:var(--ink);text-decoration:none;font-weight:600}
.setrow+.setrow{border-top:1px solid var(--soft)}.setrow:after{content:"›";color:var(--muted);font-size:22px}
.chk{display:flex;gap:10px;align-items:center;font-size:15px;min-height:44px}.chk input{width:22px;height:22px;flex:none;accent-color:var(--acc);margin:0}
input[type=file]{padding:10px 0;border:0;min-height:0}
footer{margin:24px 0 8px;text-align:center;font-size:13px}
.pubhead{display:flex;justify-content:space-between;align-items:center;min-height:44px;margin:-4px 0 8px}
.pubhead a{font-weight:700;text-decoration:none}.pubhead .brand{font-weight:800;color:var(--acc)}
.ph.s{width:48px;height:48px;border-radius:10px;background:#fff;border:1px solid var(--soft)}.ph.s img{object-fit:contain}
.ph.auto{display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;color:var(--acc);background:var(--tint)}
.ext{flex:none;display:flex;align-items:center;justify-content:center;width:40px;height:44px;color:var(--acc);text-decoration:none;font-size:20px;font-weight:700}
.shops{display:grid;grid-template-columns:1fr 1fr;gap:8px}.shop{margin:0}
.shop button,div.shop{display:flex;flex-direction:column;align-items:flex-start;gap:1px;width:100%;min-height:72px;margin:0;padding:10px 12px;
border-radius:14px;background:#fff;color:var(--ink);border:1px solid var(--line);text-align:left;font:inherit}
.shop b{font:700 15px Manrope,system-ui,sans-serif}.shop span{font-weight:700}.shop small{font-size:12px;color:var(--muted)}
div.shop.on{border:2px solid var(--acc);background:var(--tint);padding:9px 11px}
.cand{display:flex;gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--soft);cursor:pointer}
.cand input{width:22px;height:22px;flex:none;accent-color:var(--acc);margin:0}.cand .t{flex:1;min-width:0;font-size:15px}
/* шапка с логотипом — только на широком экране */
.dtop,.desk{display:none}
.logo{display:inline-flex;align-items:center;gap:10px;text-decoration:none;color:var(--ink);font:800 21px Manrope,system-ui,sans-serif;letter-spacing:-.01em}
.logo svg{width:34px;height:34px;flex:none}
@media(min-width:1024px){
.mob{display:none!important}.desk{display:block}
.dtop{display:block;position:sticky;top:0;z-index:5;background:rgba(255,255,255,.97);border-bottom:1px solid var(--line)}
.dtop>div{max-width:1280px;margin:0 auto;padding:0 32px;min-height:72px;display:flex;align-items:center;gap:32px}
.dtop nav{display:flex;gap:4px}.dtop nav a{color:var(--muted);text-decoration:none;font-weight:600;font-size:15px;padding:8px 14px;border-radius:10px}
.dtop nav a:hover{background:var(--soft);color:var(--ink)}.dtop nav a.on{background:var(--tint);color:var(--dark)}
.dtop .r{margin-left:auto;display:flex;align-items:center;gap:12px}.dtop .r form{margin:0}
.dtop .btn,.dtop button{margin:0;min-height:44px;width:auto;font-size:15px;border-radius:12px;padding:0 18px}
.dtop .pill{text-decoration:none;padding:6px 12px;font-size:14px}
.bnav,.pubhead{display:none}body.nav main{padding-bottom:24px}
main{max-width:760px;padding:28px 32px 32px}body.wide main{max-width:1280px}
h1{font-size:32px}
.btn:hover,button:hover{filter:brightness(.94)}
/* неделя */
.dgrid{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:28px;align-items:start}
.dside{position:sticky;top:96px}.dside .btn,.dside button{margin-top:8px}
.wk7{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:8px;margin-bottom:16px;align-items:start;max-width:1000px}
.dside .pill{white-space:nowrap}
.wk7 .dh{display:flex;justify-content:space-between;align-items:center;min-height:36px;padding:0 10px;border-radius:10px;font:800 15px Manrope,system-ui,sans-serif;text-decoration:none;color:var(--ink)}
.wk7 .dh i{width:8px;height:8px;border-radius:50%;background:var(--warn)}
.wk7 .dh.on{background:var(--acc);color:#fff}.wk7 .dh.on i{background:#fff}
.wk7 .c{display:flex;flex-direction:column;gap:4px;height:196px;box-sizing:border-box;background:#fff;border:1px solid var(--line);border-radius:14px;padding:8px;text-decoration:none;color:var(--ink);overflow:hidden}
.wk7 a.c:hover{border-color:var(--acc)}.wk7 .c.on{border:2px solid var(--acc);padding:7px}
.wk7 .c.none{background:transparent;border-style:dashed;height:auto;min-height:60px;align-self:stretch;align-items:center;justify-content:center;text-align:center}.wk7 .c.none.on{border-width:1px;border-color:var(--acc);padding:8px}
.wk7 .c .ph{width:100%;height:72px;flex:none;border-radius:10px}
.wk7 .c .k{font-size:11px;font-weight:700;color:var(--muted);letter-spacing:.03em;text-transform:uppercase}
.wk7 .c b{font-size:13px;line-height:1.25;font-weight:600;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.wk7 .c .tag{align-self:flex-start;font-size:11px;margin-top:auto}
.cook div+div{border-top:1px solid var(--soft);margin-top:8px;padding-top:8px}
/* покупки */
.lgrid{display:grid;grid-template-columns:260px minmax(0,1fr) 300px;grid-template-rows:auto auto 1fr;gap:0 28px;
grid-template-areas:"shop items sum" "shop items send" "shop items .";align-items:start}
.lsum{grid-area:sum}.lshop{grid-area:shop}.litems{grid-area:items}.lsend{grid-area:send}
.lshop,.lsum{position:sticky;top:96px}.lshop .shops{grid-template-columns:1fr}.lshop h2{margin-top:0!important}
.litems .grp:first-child{margin-top:0}
/* рецепт */
.rgrid{display:grid;grid-template-columns:440px minmax(0,1fr);gap:0 32px;grid-template-areas:"hero head" "ings steps" "rest rest";align-items:start}
.rhero{grid-area:hero}.rhead{grid-area:head}.rings{grid-area:ings}.rsteps{grid-area:steps}.rrest{grid-area:rest}
.rhead h1{font-size:36px;margin-top:0}
/* главная */
.lhero{display:grid;grid-template-columns:1.1fr .9fr;gap:48px;align-items:center;margin:24px 0 32px}
.lhero h1{font-size:50px;line-height:1.05;letter-spacing:-.02em}.lhero p.lead{font-size:19px!important}
.lhero .btn,.lhero button{width:auto;padding:0 32px;min-height:58px;font-size:17px}.lhero form{display:inline-block}
.gains{grid-template-columns:repeat(4,1fr)!important;gap:16px!important}.gains div{padding:18px!important}
.popg{display:grid;grid-template-columns:1fr 1fr;padding:4px}.popg .meal{border-top:0!important}
.lmore{display:flex;gap:12px}.lmore .btn{width:auto;flex:1}
.lhero h1{font-size:50px!important}
.dside .guest .row{flex-direction:column;align-items:stretch}.dside .guest .btn{width:100%}
}
@media(min-width:1024px) and (max-width:1279px){
.dgrid{grid-template-columns:1fr}.dside{position:static;display:grid;grid-template-columns:1fr 1fr;gap:0 16px;align-items:start}
.dside>*{margin-top:0}.wk7 .c{height:180px}.wk7 .c .ph{height:56px}
.lgrid{grid-template-columns:240px minmax(0,1fr);grid-template-rows:auto auto auto;grid-template-areas:"shop sum" "shop items" "shop send"}
.lsum{position:static}.rgrid{grid-template-columns:360px minmax(0,1fr)}
}
"""

ICONS = {
    "week": '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    "dishes": '<circle cx="12" cy="13" r="7"/><circle cx="12" cy="13" r="3.5"/><path d="M3 4v5M5 4v5M4 9v11M20 4c-1.5 1-2 3-2 6h2v10"/>',
    "list": '<path d="M5 7h14l-1.5 11a2 2 0 0 1-2 1.7h-7a2 2 0 0 1-2-1.7z"/><path d="M9 7a3 3 0 0 1 6 0"/>',
    "account": '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>',
}
NAV = [("week", "/", "Неделя"), ("dishes", "/dishes", "Блюда"), ("list", "/list", "Покупки"), ("account", "/account", "Профиль")]

COUNTER_JS = """<script>
document.querySelectorAll('.ctr').forEach(c=>{const i=c.querySelector('input');
c.querySelectorAll('button[data-d]').forEach(b=>b.addEventListener('click',()=>{
const v=Math.max(+i.min,Math.min(+i.max,(+i.value||0)+(+b.dataset.d)));i.value=v;i.dispatchEvent(new Event('input'))}))});
</script>"""


SEO = {"site": "https://parampa.ru", "yandex": "", "google": ""}   # заполняется в main() из .env
PUBLIC_TABS = ("landing", "recipes", "privacy")


def abs_url(path: str) -> str:
    return SEO["site"] + path


LOGO_SVG = ('<svg viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" rx="15" fill="#1F6B4A"/>'
            '<path d="M18 50V16h28v34" fill="none" stroke="#fff" stroke-width="7" stroke-linejoin="round"/>'
            '<circle cx="50" cy="14" r="6" fill="#E8833A"/></svg>')


def desk_header(tab: str, uid, plan: dict | None) -> str:
    """Шапка для широкого экрана: логотип, разделы и сумма (или кнопка «Подобрать меню»)."""
    logo = f'<a class=logo href="/">{LOGO_SVG}Парампару</a>'
    if uid and plan:
        links = NAV
        right = (f'<a class=pill href="/list">{E(planner.STORE_NAMES.get(plan.get("store"), ""))} · '
                 f'{planner.rub(plan.get("pay_total", 0))}</a>')
    else:
        links = [("recipes", "/recipes", "Рецепты"), ("menus", "/menu", "Меню по бюджету")]
        right = ('<a class=btn href="/setup">Настроить меню</a>' if uid else
                 '<form method=post action=/start><button>Подобрать меню</button></form>')
    nav = "".join(f'<a href="{href}" class="{"on" if k == tab else ""}"{" aria-current=page" if k == tab else ""}>{name}</a>'
                  for k, href, name in links)
    return f'<header class=dtop><div>{logo}<nav aria-label="Разделы">{nav}</nav><div class=r>{right}</div></div></header>'


def page(title: str, body: str, tab: str, meta: dict | None = None, wide: bool = False) -> bytes:
    """meta: title (полный заголовок), description, canonical (путь), index (можно индексировать),
    image (путь картинки для соцсетей), jsonld (список объектов schema.org)."""
    meta = meta or {}
    uid = getattr(_req, "uid", None)
    has_plan = bool((getattr(_req, "st", None) or {}).get("plan"))
    nav = ""
    if uid and tab in dict((k, 1) for k, _, _ in NAV) and has_plan:
        nav = '<nav class=bnav aria-label="Разделы"><div>' + "".join(
            f'<a href="{href}" class="{"on" if k == tab else ""}"{" aria-current=page" if k == tab else ""}>'
            f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true">{ICONS[k]}</svg>{name}</a>' for k, href, name in NAV) + "</div></nav>"
    pubhead = ""
    if not nav and tab in PUBLIC_TABS and tab != "landing":
        pubhead = ('<div class=pubhead><a href="/" class=brand>Парампару</a>'
                   '<a href="/recipes">Рецепты</a></div>')
    foot = ('<footer class=muted><a href="/recipes">Рецепты</a> · <a href="/privacy">Политика конфиденциальности</a></footer>'
            if not nav else "")
    full = meta.get("title") or (title if title == "Парампару" else f"{title} · Парампару")
    head = [f"<title>{E(full)}</title>"]
    if meta.get("description"):
        head.append(f'<meta name=description content="{E(meta["description"], quote=True)}">')
    if meta.get("index"):
        if meta.get("canonical"):
            head.append(f'<link rel=canonical href="{E(abs_url(meta["canonical"]))}">')
        head.append(f'<meta property="og:type" content="website"><meta property="og:locale" content="ru_RU">'
                    f'<meta property="og:site_name" content="Парампару"><meta property="og:title" content="{E(full, quote=True)}">'
                    f'<meta property="og:url" content="{E(abs_url(meta.get("canonical") or "/"))}">'
                    f'<meta property="og:image" content="{E(abs_url(meta.get("image") or "/icon-512.png"))}">')
        if meta.get("description"):
            head.append(f'<meta property="og:description" content="{E(meta["description"], quote=True)}">')
        for code in filter(None, (c.strip() for c in SEO["yandex"].split(","))):
            head.append(f'<meta name=yandex-verification content="{E(code, quote=True)}">')
        for code in filter(None, (c.strip() for c in SEO["google"].split(","))):
            head.append(f'<meta name=google-site-verification content="{E(code, quote=True)}">')
        for obj in meta.get("jsonld") or ():
            head.append('<script type="application/ld+json">'
                        + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>")
    else:
        head.append("<meta name=robots content=noindex>")      # личные страницы приложения не нужны в поиске
    return (f"<!doctype html><html lang=ru><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1,viewport-fit=cover'>"
            f"<meta name=theme-color content='#F6F3EC'>{HEAD_ICONS}{''.join(head)}"
            f"<style>{CSS}</style></head><body class='{'nav' if nav else ''}{' wide' if wide else ''}'>"
            f"{desk_header(tab, uid, (getattr(_req, 'st', None) or {}).get('plan'))}"
            f"<main>{pubhead}{body}{foot}</main>{nav}</body></html>").encode()


def csrf_token(env: dict) -> str:
    return _req.csrf


def hidden_t() -> str:
    return f'<input type=hidden name=t value="{_req.csrf}">'


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    w = one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many
    return f"{n} {w}"


def dname(r: dict) -> str:
    """Название блюда с учётом замен продуктов в текущем меню пользователя."""
    plan = (getattr(_req, "st", None) or {}).get("plan") or {}
    return planner.dish_name(r, plan.get("alt_map"))


def fav(r: dict) -> str:
    return " ★" if "fav" in r["tags"] else ""


def err_card(error: str) -> str:
    return f'<div class="card bad" role=alert>{E(error)}</div>' if error else ""


def back_link(href: str, text: str = "Назад") -> str:
    return f'<div class=top><a class=back href="{E(href)}">‹ {E(text)}</a></div>'


def chip(name: str, value, label: str, checked: bool, kind: str = "radio") -> str:
    return (f'<label class=chip><input type={kind} name={name} value="{E(str(value))}"{" checked" if checked else ""}>'
            f'<span>{E(label)}</span></label>')


def tile(name: str, value, title: str, hint: str, checked: bool, kind: str = "radio") -> str:
    return (f'<label class=tile><input type={kind} name={name} value="{E(str(value))}"{" checked" if checked else ""}>'
            f'<span><b>{E(title)}</b>{f"<small>{E(hint)}</small>" if hint else ""}</span></label>')


def counter(name: str, label: str, hint: str, value: int, lo: int, hi: int) -> str:
    return (f'<div class=ctr><div><b>{E(label)}</b>{f"<div class=muted>{E(hint)}</div>" if hint else ""}</div>'
            f'<div class=n><button type=button data-d=-1 aria-label="Меньше: {E(label)}">−</button>'
            f'<input type=number name={name} value={int(value)} min={lo} max={hi} inputmode=numeric aria-label="{E(label)}">'
            f'<button type=button data-d=1 aria-label="Больше: {E(label)}">+</button></div></div>')


# ------------------------------------------------------------------ анкета (3 шага)
EXCL_GROUPS = {
    "fish": ("Рыба", ["pollock", "hake", "cod", "pink_salmon", "mackerel", "tuna_can"]),
    "pork": ("Свинина и говядина", ["beef_mince", "mixed_mince", "beef_stew", "pork_tenderloin"]),
    "liver": ("Печень", ["chicken_liver"]),
    "mush": ("Грибы", ["mushrooms"]),
    "cottage": ("Творог", ["cottage", "cottage_light"]),
    "milk": ("Молочное", ["milk", "kefir", "sourcream", "cottage", "cottage_light", "cheese", "butter", "yogurt", "feta"]),
}
STORE_HINT = {"magnit": "доставка Магнит", "vkusvill": "доставка ВкусВилл", "globus": "доставка Глобус",
              "metro": "крупные упаковки"}
BUDGET_CHIPS = (6000, 8500, 10000, 12000)


def week_budget(c: dict) -> tuple[int, int]:
    """Бюджет и сладости в пересчёте на неделю (в настройках хранятся на весь период)."""
    days = max(1, int(c["days"]))
    bw = c.get("budget_week") or round(int(c["budget"]) * 7 / days / 100) * 100
    rw = c.get("reserve_week")
    if rw is None:
        rw = round(int(c["reserve"]) * 7 / days / 100) * 100
    return int(bw), int(rw)


def setup_page(st: dict, env: dict, error: str = "", n: int = 1) -> bytes:
    c = cfg_of(st)
    n = max(1, min(3, n))
    has_plan = bool(st.get("plan"))
    titles = {1: "Кто ест и как часто", 2: "Бюджет и магазины", 3: "Пожелания к меню"}
    prev = f"/setup?step={n - 1}" if n > 1 else ("/account" if has_plan else "/")
    out = [back_link(prev, "Назад" if n > 1 else ("Профиль" if has_plan else "На главную")),
           f'<div class=muted style="font-weight:600">Шаг {n} из 3</div>'
           f'<div class=prog><i style="width:{n * 100 // 3}%"></i></div><h1>{titles[n]}</h1>', err_card(error),
           f'<form method=post action=/setup>{hidden_t()}<input type=hidden name=step value={n}>']
    if n == 1:
        days = int(c["days"])
        day_opts = sorted({3, 5, 7, days})
        out.append(f'<div class=card>{counter("adults", "Взрослые", "", c["adults"], 1, 6)}'
                   f'{counter("kids", "Дети", "Порция ребёнка ≈ 0,7 взрослой", c["kids"], 0, 6)}</div>')
        out.append('<div class=card><h2>На сколько дней меню</h2><div class=chips>'
                   + "".join(chip("days", d, {3: "3 дня", 5: "5 дней", 7: "Неделя"}.get(d, plural(d, "день", "дня", "дней")), d == days)
                             for d in day_opts)
                   + '</div><div class=lab style="margin:14px 0 6px">Начинаем с</div><div class="chips nowrap">'
                   + "".join(chip("start_day", i, planner.DAYS[i], i == int(c["start_day"])) for i in range(7))
                   + '</div></div>')
        out.append('<div class=card><h2>Обед дома</h2><div class=chips>'
                   + "".join(chip("lunch", k, v, c["lunch"] == k)
                             for k, v in (("weekend", "В выходные"), ("always", "Каждый день"), ("never", "Нет")))
                   + '</div><p class="muted" style="margin:10px 0 0">Завтрак и ужин — каждый день.</p></div>')
    elif n == 2:
        bw, rw = week_budget(c)
        chosen = set(c.get("stores") or planner.STORES)
        out.append(
            f'<div class=card><h2>Бюджет на неделю</h2>'
            f'<label class=field><input type=number name=budget_week id=bw inputmode=numeric min=1000 max=300000 step=100 '
            f'value="{bw}" aria-label="Бюджет на неделю, ₽"></label><div class=chips style="margin-top:10px">'
            + "".join(f'<button type=button class="chip-b sec sm" data-v={v} style="flex:1;min-width:0;padding:0 6px">'
                      f'{v:,}'.replace(",", " ") + '</button>' for v in BUDGET_CHIPS)
            + f'</div><label class=field><div class=lab>Из них на сладости, напитки и мелочи</div>'
            f'<input type=number name=reserve_week id=rw inputmode=numeric min=0 max=300000 step=100 value="{rw}"></label>'
            f'<p class=muted id=left style="margin:10px 0 0"></p></div>')
        out.append('<div class=card><h2>Где покупаем</h2><div class=tiles>'
                   + "".join(tile("store", sk, planner.STORE_NAMES[sk], STORE_HINT.get(sk, ""), sk in chosen, "checkbox")
                             for sk in planner.STORES)
                   + '</div><p class=muted style="margin:10px 0 0">Соберём список в самом дешёвом из отмеченных, '
                     'остальные покажем для сравнения.</p></div>')
        tiers = [("mix", "Разумно", "Эконом для круп и бакалеи, привычные марки для остального"),
                 ("econ", "Самое дешёвое", "Всегда самый дешёвый товар")]
        if c["tier"] == "std":
            tiers.append(("std", "Привычные марки", "Без эконом-линеек"))
        out.append('<div class=card><h2>Какие товары брать</h2><div class="tiles one">'
                   + "".join(tile("tier", k, t, h, c["tier"] == k) for k, t, h in tiers) + '</div></div>')
        out.append("""<script>
const bw=document.getElementById('bw'),rw=document.getElementById('rw'),left=document.getElementById('left');
function upd(){const v=(+bw.value||0)-(+rw.value||0);left.textContent=v>0?'На еду по меню останется '+v.toLocaleString('ru-RU')+' ₽ в неделю.':'Сладости должны быть меньше бюджета.'}
document.querySelectorAll('.chip-b').forEach(b=>b.addEventListener('click',()=>{bw.value=b.dataset.v;upd()}));
bw.addEventListener('input',upd);rw.addEventListener('input',upd);upd();</script>""")
    else:
        excl = set(c["excluded_ings"])
        cooks = int(c.get("cooks") or 0)
        out.append('<div class=card><h2>Как часто готовите обеды и ужины</h2><div class="tiles one">'
                   + tile("cooks", 2, "2 раза в неделю", "Большая готовка в начале недели и в середине: 2 блюда, "
                          "которые чередуем 3–4 дня", cooks == 2)
                   + tile("cooks", 3, "3 раза в неделю", "Готовим на 2–3 дня", cooks == 3)
                   + tile("cooks", 0, "Почти каждый день", "Одно блюдо на 1–2 дня, больше разнообразия", cooks == 0)
                   + '</div><p class="muted small" style="margin:10px 0 0">Готовое храним в холодильнике не дольше '
                     '4 дней, без морозилки. Завтраки — каждый день, они быстрые.</p></div>')
        out.append(f'<div class=card><h2>Сколько разных завтраков</h2>'
                   f'{counter("vb", "Завтраков за неделю", "", c["variety_breakfast"] or 3, 1, 7)}</div>')
        groups = "".join(chip("xg", g, name, all(i in excl for i in items), "checkbox")
                         for g, (name, items) in EXCL_GROUPS.items())
        ings = "".join(f'<label class=chk data-k="{E(i["key"])}"><input type=checkbox name=excl value="{E(i["key"])}"'
                       f'{" checked" if i["key"] in excl else ""}><span>{E(i["name"])}</span></label>'
                       for i in sorted(planner.INGREDIENTS, key=lambda i: i["name"]))
        out.append(f'<div class=card><h2>Что не едим</h2><div class=chips id=xg>{groups}</div>'
                   f'<details style="margin-top:8px"{" open" if excl and not groups.count("checked") else ""}>'
                   f'<summary>Найти продукт <span class=muted>отмечено: <span id=xn>{len(excl)}</span></span></summary>'
                   f'<input type=text id=q placeholder="Например, грибы" aria-label="Поиск продукта" style="margin:6px 0">'
                   f'<div id=il>{ings}</div></details></div>')
        out.append('<div class=card><h2>Цель по питанию</h2><div class=tiles>'
                   + "".join(tile("balance", k, name, hint if k != "none" else "Обычное меню", c["balance"] == k)
                             for k, (name, hint, _) in planner.BALANCE.items()) + '</div></div>')
        out.append(f"""<script>
const G={json.dumps({g: items for g, (_, items) in EXCL_GROUPS.items()})};
const box=k=>document.querySelector('#il input[value="'+k+'"]');
function cnt(){{document.getElementById('xn').textContent=document.querySelectorAll('#il input:checked').length}}
document.querySelectorAll('#xg input').forEach(g=>g.addEventListener('change',()=>{{G[g.value].forEach(k=>{{const b=box(k);if(b)b.checked=g.checked}});cnt()}}));
document.querySelectorAll('#il input').forEach(b=>b.addEventListener('change',cnt));
document.getElementById('q').addEventListener('input',e=>{{const q=e.target.value.trim().toLowerCase();
document.querySelectorAll('#il label').forEach(l=>l.style.display=!q||l.textContent.toLowerCase().includes(q)?'':'none')}});
</script>""")
    if n < 3:
        out.append('<button>Дальше</button>')
        if has_plan:
            out.append('<button class=sec name=go value=1>Сохранить и подобрать меню</button>')
    else:
        out.append('<button>Подобрать меню</button>'
                   '<button class=sec name=skip value=1>Пропустить — без пожеланий</button>')
    out.append('</form>' + COUNTER_JS)
    return page("Настройки", "".join(out), "setup")


# ------------------------------------------------------------------ фото
def user_photo_dir() -> Path:
    return PHOTOS / f"u{_req.uid}"


def photo_of(key: str):
    """Своё фото пользователя (видно только ему)."""
    if not getattr(_req, "uid", None):
        return None, None
    for ext, ctype in PHOTO_TYPES.items():
        f = user_photo_dir() / f"{key}.{ext}"
        if f.exists():
            return f, ctype
    return None, None


def auto_idx(key: str):
    """Какой из найденных снимков показывать: выбор пользователя или общий по умолчанию."""
    st = getattr(_req, "st", None) or {}
    idx = (st.get("photo_idx") or {}).get(key)
    if idx is not None and photos.file_of(key, idx).exists():
        return idx
    return photos.default_idx(key)


def img_url(key: str) -> str:
    f, _ = photo_of(key)
    if f:
        return f"/photo/{key}?v={int(f.stat().st_mtime)}"
    idx = auto_idx(key)
    if idx is not None:
        return f"/autophoto/{key}/{idx}"
    return f"/art/{key}.svg"


def kg(g: float) -> str:
    return (f"{g / 1000:.1f}".replace(".", ",") + " кг") if g >= 1000 else f"{g:.0f} г"


def thumb(key: str, cls: str = "ph") -> str:
    return f'<span class={cls}><img src="{img_url(key)}" alt="" loading=lazy></span>'


# ------------------------------------------------------------------ данные меню
def cook_slots(slots: list, cook_days: list | None = None) -> set:
    """Слоты, в которые готовим (остальные — доедаем приготовленное); логика как в planner.dishes_summary.
    При готовке впрок обеды и ужины готовятся в день готовки — отмечаем первый приём каждого блюда."""
    cooks = set()
    if cook_days:
        seen = set()
        for d, meal, k in sorted((x for x in slots if x[1] != "breakfast"),
                                 key=lambda x: (x[0], ["breakfast", "lunch", "dinner"].index(x[1]))):
            if k not in seen:
                seen.add(k)
                cooks.add((d, meal))
    for kind in ("breakfast",) if cook_days else ("breakfast", "main"):
        prev_k, prev_d, run = None, None, 0
        for d, meal, k in sorted((x for x in slots if (x[1] == "breakfast") == (kind == "breakfast")),
                                 key=lambda x: (x[0], ["breakfast", "lunch", "dinner"].index(x[1]))):
            if k == prev_k and prev_d is not None and d == prev_d + 1 and run < 2:
                run += 1
            else:
                cooks.add((d, meal))
                run = 1
            prev_k, prev_d = k, d
    return cooks


def collected_label() -> str:
    ts = planner.last_collected() or ""
    try:
        return datetime.fromisoformat(ts).strftime("%d.%m %H:%M")
    except ValueError:
        return ts or "—"


def safe_costs(c: dict) -> dict:
    try:
        return planner.dish_costs(c)
    except Exception:  # noqa: BLE001
        return {}


def period_label(p: dict, c: dict) -> str:
    days = len({d for d, _, _ in p["slots"]})
    return "Неделя" if days >= 7 else f'{plural(days, "день", "дня", "дней")} с {planner.day_label(c, 0).lower()}'


def family_label(c: dict) -> str:
    return f'{int(c["adults"])} взр.' + (f' + {int(c["kids"])} дет.' if int(c["kids"]) else "")


def guest_banner() -> str:
    if not getattr(_req, "guest", False):
        return ""
    return ('<div class="card guest"><div class=row><div><b>Меню хранится только в этом браузере</b>'
            '<div class=muted>Сохраните по почте — откроется и с телефона.</div></div>'
            '<a class="btn sm" href="/account">Сохранить</a></div></div>')


def budget_card(p: dict, c: dict) -> str:
    share = min(100, round(100 * p["food_total"] / max(1, p["food_budget"])))
    others = sorted(p.get("other", {}).items(), key=lambda x: x[1])
    save = f' · дешевле, чем в {E(planner.STORE_NAMES[others[0][0]])}, на {planner.rub(others[0][1] - p["food_total"])}' \
        if others and others[0][1] > p["food_total"] else ""
    left = p["food_budget"] - p["food_total"]
    pill = (f'<span class=pill>запас {planner.rub(left)}</span>' if p["fits"] else
            f'<span class="pill w">+{planner.rub(-left)} к бюджету</span>')
    return (f'<div class=card><div class=row><span class=muted style="font-weight:600">{E(period_label(p, c))} · '
            f'{E(family_label(c))}</span>{pill}</div>'
            f'<div style="margin-top:8px"><span class=big>{planner.rub(p["food_total"])}</span>'
            f'<span class=muted> из {planner.rub(p["food_budget"])} на еду</span></div>'
            f'<div class="bar{"" if p["fits"] else " over"}"><i style="width:{share}%"></i></div>'
            f'<div class=muted>{E(planner.STORE_NAMES[p["store"]])} · на кассе {planner.rub(p["pay_total"])}{save}</div>'
            + ('<div class="muted small" style="margin-top:4px">Соль, масло и мука в меню учтены по расходу — '
               'их обычно не покупают каждую неделю.</div>' if p["pay_total"] < p["food_total"] else "")
            + "".join(f'<div class=muted style="margin-top:6px">{E(x)}</div>' for x in p.get("notes", [])) + '</div>')


def kbju_block(p: dict, c: dict) -> str:
    nu = planner.nutrition_per_adult_day([tuple(x) for x in p["slots"]], c, p.get("alt_map"))
    bal = planner.BALANCE.get(c["balance"], planner.BALANCE["none"])[0]
    return (f'<details class=card><summary>КБЖУ на взрослого в день</summary>'
            f'<div class=kbju><div><b>{nu["kcal"]:.0f}</b><span class=muted>ккал</span></div>'
            f'<div><b>{nu["p"]:.0f}</b><span class=muted>белки</span></div>'
            f'<div><b>{nu["f"]:.0f}</b><span class=muted>жиры</span></div>'
            f'<div><b>{nu["c"]:.0f}</b><span class=muted>углев.</span></div></div>'
            f'<p class="muted small" style="margin:8px 0 0">Без перекусов и сладкого, граммы'
            f'{"" if c["balance"] == "none" else ". Цель: " + E(bal)}.</p></details>')


# ------------------------------------------------------------------ Неделя
def menu_page(st: dict, env: dict, error: str = "", day: int | None = None) -> bytes:
    p = st.get("plan")
    c = cfg_of(st)
    if not p:
        return page("Неделя", '<h1>Меню ещё нет</h1>' + err_card(error) +
                    '<a class=btn href="/setup">Подобрать меню</a>', "week")
    slots = [tuple(x) for x in p["slots"]]
    days = sorted({d for d, _, _ in slots})
    cdays = p.get("cook_days") or []
    cooks = cook_slots(slots, cdays)
    today = (now_msk().weekday() - int(c["start_day"])) % 7
    if day is None or day not in days:
        day = today if today in days else days[0]
    out = [f'<h1>Меню</h1>', err_card(error), budget_card(p, c), guest_banner()]
    is_cook = (lambda d: d in cdays) if cdays else \
        (lambda d: any((d, m) in cooks for dd, m, _ in slots if dd == d and m != "breakfast"))
    out.append('<div class=days role=tablist>' + "".join(
        f'<a href="/?d={d}" class="{"on" if d == day else ""}" role=tab aria-selected={"true" if d == day else "false"}>'
        f'{planner.day_label(c, d)}<i class="{"c" if is_cook(d) else ""}"></i></a>' for d in days) + '</div>')
    wd = WEEKDAYS_FULL[(int(c["start_day"]) + day) % 7]
    out.append(f'<h2 style="margin:4px 4px 8px">{"Сегодня, " + wd if day == today else wd.capitalize()}</h2>')
    if cdays and day in cdays:
        bi = planner.block_of(day, cdays)
        bdays = [d for d in days if planner.block_of(d, cdays) == bi]
        batch = []
        for _, m, k in sorted((x for x in slots if x[1] != "breakfast" and x[0] in bdays),
                              key=lambda x: (x[0], ["breakfast", "lunch", "dinner"].index(x[1]))):
            if k not in batch:
                batch.append(k)
        eat = {k: sum(1 for d, m, kk in slots if kk == k and m != "breakfast") for k in batch}
        mins = sum(planner.REC[k]["minutes"] for k in batch)
        till = planner.day_label(c, bdays[-1])
        rows = "".join(f'<a class=meal href="/recipe/{E(k)}?x={eat[k]}">{thumb(k)}<span class=t>'
                       f'<h3>{E(dname(planner.REC[k]))}{fav(planner.REC[k])}</h3>'
                       f'<span class="muted small">на {plural(eat[k], "приём", "приёма", "приёмов")} · {planner.REC[k]["minutes"]} мин</span>'
                       f'</span></a>' for k in batch)
        out.append(f'<div class="card tint" style="padding:12px 12px 4px"><b style="padding:0 4px">Сегодня готовим обеды и ужины '
                   f'до {E(till.lower())} включительно</b><div class="muted small" style="padding:2px 4px 6px">'
                   f'{plural(len(batch), "блюдо", "блюда", "блюд")}, около {mins // 60} ч {mins % 60:02d} мин, '
                   f'если готовить по очереди. Готовое — в холодильник.</div></div>'
                   f'<div class="card flat" style="margin-top:-8px">{rows}</div>')
    order = {"breakfast": 0, "lunch": 1, "dinner": 2}
    rows = []
    for d, m, k in sorted((x for x in slots if x[0] == day), key=lambda x: order[x[1]]):
        r = planner.REC[k]
        if m == "breakfast" or not cdays:
            tag = ('<span class=tag>Готовим</span>' if (d, m) in cooks else '<span class="tag g">Приготовлено вчера</span>')
        else:
            cd = cdays[planner.block_of(d, cdays)]
            tag = ('<span class="tag g">Приготовлено сегодня</span>' if cd == d else
                   f'<span class="tag g">Приготовлено: {E(planner.day_label(c, cd).lower())}</span>')
        rows.append(f'<a class=meal href="/recipe/{E(k)}">{thumb(k)}<span class=t>'
                    f'<span class=k>{planner.MEAL_NAMES[m]}</span><h3>{E(dname(r))}{fav(r)}</h3>'
                    f'{tag} <span class="muted small">{r["minutes"]} мин</span></span></a>')
    out.append(f'<h2 style="margin:12px 4px 8px">Что едим</h2>' if cdays and day in cdays else "")
    out.append(f'<div class="card flat">{"".join(rows)}</div>')
    hint = ("Оранжевая точка — день готовки обедов и ужинов. Завтраки — каждый день, они быстрые."
            if cdays else "Оранжевая точка — в этот день готовим, в остальные доедаем приготовленное накануне.")
    out.append(f'<p class="muted small" style="margin:-4px 4px 12px">{hint}</p>')
    out.append(f'<a class="btn" href="/list">Список покупок · {planner.rub(p["pay_total"])}</a>'
               f'<a class="btn sec" href="/dishes">Все блюда и замены</a>'
               f'<form method=post action=/share>{hidden_t()}<button class=sec>Поделиться меню</button></form>')
    out.append(kbju_block(p, c))
    foot = (f'<p class="muted small" style="text-align:center">★ — любят дети · цены от '
            f'{E(collected_label())} · меню от {E(p["created"])}</p>')
    mob = "".join(out)
    # широкий экран: вся неделя сеткой и боковая колонка
    order = {"breakfast": 0, "lunch": 1, "dinner": 2}
    # сетка строками: завтраки, обеды, ужины — чтобы карточки стояли ровно и были одной высоты
    by = {(d, m): k for d, m, k in slots}
    meals = [m for m in ("breakfast", "lunch", "dinner") if any(mm == m for _, mm, _ in slots)]
    cols = []
    for d in days:
        lab = planner.day_label(c, d)
        cols.append(f'<a class="dh{" on" if d == today else ""}" href="/?d={d}"{" aria-current=date" if d == today else ""}>'
                    f'{E(lab)}{"<i title=&quot;День готовки&quot;></i>" if is_cook(d) else ""}</a>')
    for m in meals:
        for d in days:
            k = by.get((d, m))
            on = " on" if d == today else ""
            if not k:
                cols.append(f'<span class="c none{on}"><span class=k>{planner.MEAL_NAMES[m]}</span>'
                            f'<span class="muted small">не дома</span></span>')
                continue
            r = planner.REC[k]
            tag = '<span class=tag>Готовим</span>' if (d, m) in cooks else ""
            cols.append(f'<a class="c{on}" href="/recipe/{E(k)}" title="{E(dname(r))}">{thumb(k)}'
                        f'<span class=k>{planner.MEAL_NAMES[m]}</span><b>{E(dname(r))}{fav(r)}</b>{tag}</a>')
    cook_card = ""
    if cdays:
        parts = []
        for bi, cd in enumerate(cdays):
            bdays = [d for d in days if planner.block_of(d, cdays) == bi]
            ks = []
            for _, m, k in sorted((x for x in slots if x[1] != "breakfast" and x[0] in bdays),
                                  key=lambda x: (x[0], order[x[1]])):
                if k not in ks:
                    ks.append(k)
            mins = sum(planner.REC[k]["minutes"] for k in ks)
            parts.append(f'<div><b>{E(planner.day_label(c, cd))}</b> — на {plural(len(bdays), "день", "дня", "дней")}, '
                         f'около {mins // 60} ч {mins % 60:02d} мин<div class="muted small">'
                         f'{E(", ".join(dname(planner.REC[k]) for k in ks))}</div></div>')
        cook_card = (f'<div class="card cook"><h2>Дни готовки</h2>{"".join(parts)}'
                     f'<div class="muted small" style="margin-top:8px">Завтраки — каждый день, они быстрые. '
                     f'Готовое храните в холодильнике.</div></div>')
    desk = (f'<div class="desk"><div class=dgrid><div><div class=row style="align-items:baseline">'
            f'<h1>Меню на неделю</h1><span class="muted small">Нажмите на блюдо — откроется рецепт</span></div>'
            f'{err_card(error)}<div class=wk7 style="grid-template-columns:repeat({len(days)},minmax(0,1fr))">{"".join(cols)}</div>'
            f'{foot}</div><aside class=dside>{budget_card(p, c)}{guest_banner()}{cook_card}'
            f'<a class="btn" href="/list">Список покупок · {planner.rub(p["pay_total"])}</a>'
            f'<a class="btn sec" href="/dishes">Все блюда и замены</a>'
            f'<form method=post action=/share>{hidden_t()}<button class=sec>Поделиться меню</button></form>'
            f'{kbju_block(p, c)}</aside></div></div>')
    return page("Неделя", f'<div class=mob>{mob}{foot}</div>{desk}', "week", wide=True)


# ------------------------------------------------------------------ Блюда
def dishes_page(st: dict, env: dict, kind: str = "main", error: str = "") -> bytes:
    p = st.get("plan")
    c = cfg_of(st)
    if not p:
        return menu_page(st, env, error)
    kind = "breakfast" if kind == "breakfast" else "main"
    slots = [tuple(x) for x in p["slots"]]
    costs = safe_costs(c)
    cdays = p.get("cook_days") or []
    summary = [(k, e, ck) for k, e, ck in planner.dishes_summary(slots, cdays) if planner.REC[k]["meal"] == kind]
    out = ['<h1>Блюда</h1>', err_card(error),
           '<div class=tabs>' + "".join(f'<a href="/dishes?kind={k}" class="{"on" if k == kind else ""}">{t}</a>'
                                        for k, t in (("main", "Обеды и ужины"), ("breakfast", "Завтраки"))) + '</div>']
    cooks = sum(ck for _, _, ck in summary)
    if cdays and kind == "main":
        when_cook = ", ".join(planner.day_label(c, d).lower() for d in cdays)
        out.append(f'<p class=muted style="margin:0 4px 10px">{plural(len(summary), "блюдо", "блюда", "блюд")}, '
                   f'готовим {plural(len(cdays), "раз", "раза", "раз")}: {E(when_cook)}. Не нравится блюдо — замените его.</p>')
    else:
        out.append(f'<p class=muted style="margin:0 4px 10px">{plural(len(summary), "блюдо", "блюда", "блюд")}, '
                   f'готовить {plural(cooks, "раз", "раза", "раз")}. Не нравится блюдо — замените его.</p>')
    rows = []
    for k, eat, ck in summary:
        r = planner.REC[k]
        mpc = planner.meals_per_cooking(eat, ck)
        href = f"/recipe/{E(k)}" + (f"?x={mpc}" if mpc > 1 else "")
        when = ", ".join(planner.day_label(c, d) for d in sorted({d for d, _, kk in slots if kk == k}))
        lab = (f'готовим в {planner.day_label(c, cdays[planner.block_of(min(d for d, m, kk in slots if kk == k), cdays)]).lower()} '
               f'на {plural(eat, "приём", "приёма", "приёмов")}' if cdays and kind == "main" else planner.eat_cook_label(eat, ck))
        info = " · ".join(x for x in (f'{r["minutes"]} мин', lab,
                                      "≈ " + planner.rub(costs[k] * eat) if costs.get(k) else "") if x)
        rows.append(f'<div class=dish><a href="{href}" tabindex=-1 aria-hidden=true>{thumb(k)}</a><div class=t>'
                    f'<h3><a href="{href}">{E(dname(r))}</a>{fav(r)}</h3><div class="muted small">{E(info)}</div>'
                    f'<div class="muted small">{E(when)}</div></div>'
                    f'<a class="btn sec sm sw" href="/swap/{E(k)}" aria-label="Заменить {E(dname(r))}">Заменить</a></div>')
    out.append(f'<div class="card flat">{"".join(rows)}</div>')
    out.append(f'<form method=post action=/new>{hidden_t()}<input type=hidden name=kind value={kind}>'
               f'<button class=sec>Подобрать другие блюда</button></form>'
               f'<p class="muted small" style="margin:8px 4px">Новый набор блюд с теми же настройками — '
               f'для завтраков и для обедов с ужинами сразу.</p>')
    return page("Блюда", "".join(out), "dishes")


SWAP_FILTERS = (("similar", "Похожие"), ("cheaper", "Дешевле"), ("faster", "Быстрее"), ("kids", "Любят дети"))


def swap_page(st: dict, env: dict, key: str, f: str = "similar") -> bytes:
    p = st.get("plan")
    c = cfg_of(st)
    r = planner.REC[key]
    slots = [tuple(x) for x in p["slots"]]
    eat = sum(1 for _, _, k in slots if k == key)
    costs = safe_costs(c)
    cur = costs.get(key) or 0
    opts = planner.replacement_options(p, key, c, costs)
    main_ings = set(sorted(r["ing"], key=lambda i: -r["ing"][i])[:2])
    if f == "cheaper":
        opts = [o for o in opts if (o["cost"] or 0) < cur]
    elif f == "faster":
        opts = sorted((o for o in opts if o["minutes"] < r["minutes"]), key=lambda o: o["minutes"])
    elif f == "kids":
        opts = [o for o in opts if o["fav"]]
    else:
        f = "similar"
        sim = lambda o: (planner.REC[o["key"]].get("group") == r.get("group")) * 2 + len(main_ings & set(planner.REC[o["key"]]["ing"]))
        opts = sorted(opts, key=lambda o: (-sim(o), o["cost"] or 0))
    kind = "breakfast" if r["meal"] == "breakfast" else "main"
    out = [back_link(f"/dishes?kind={kind}", "Блюда"), '<h1>Чем заменить</h1>',
           f'<div class="card flat"><div class=dish>{thumb(key)}<div class=t><div class="muted small">Сейчас в меню</div>'
           f'<h3>{E(dname(r))}</h3><div class="muted small">{r["minutes"]} мин'
           f'{" · ≈ " + planner.rub(cur * eat) + " за неделю" if cur else ""}</div></div></div></div>',
           '<div class="chips nowrap" style="margin-bottom:12px">' + "".join(
               f'<a class="chip{" on" if k == f else ""}" href="/swap/{E(key)}?f={k}">{t}</a>' for k, t in SWAP_FILTERS) + '</div>']
    rows = []
    for o in opts[:20]:
        d = round(((o["cost"] or 0) - cur) * eat) if o["cost"] and cur else None
        delta = ("" if d is None else
                 f'<span class="delta minus">−{planner.rub(-d)}</span>' if d < -5 else
                 f'<span class="delta plus">+{planner.rub(d)}</span>' if d > 5 else '<span class="delta muted">≈ так же</span>')
        rows.append(f'<div class=opt>{thumb(o["key"])}<div class=t><h3>{E(dname(planner.REC[o["key"]]))}{" ★" if o["fav"] else ""}</h3>'
                    f'<div class="muted small">{o["minutes"]} мин · <a href="/recipe/{E(o["key"])}">рецепт</a></div>{delta}</div>'
                    f'<form method=post action=/swap>{hidden_t()}<input type=hidden name=old value="{E(key)}">'
                    f'<input type=hidden name=new value="{E(o["key"])}"><button class="sm" aria-label="Выбрать {E(dname(planner.REC[o["key"]]))}">Выбрать</button></form></div>')
    out.append(f'<div class="card flat">{"".join(rows)}</div>' if rows else
               '<div class=card><p class=muted style="margin:0">Подходящих блюд нет — попробуйте другой фильтр.</p></div>')
    if rows:
        out.append('<p class="muted small" style="margin:0 4px">Разница — для всей недели: блюдо стоит в меню '
                   f'{plural(eat, "раз", "раза", "раз")}.</p>')
    return page("Замена блюда", "".join(out), "dishes")


# ------------------------------------------------------------------ Покупки
DEPARTMENTS = [
    ("Овощи и фрукты", {"apple", "banana", "beet", "bell_pepper", "cabbage", "carrot", "cherry", "cucumber",
                        "garlic", "iceberg", "onion", "potato", "tomato", "zucchini", "mushrooms", "tangerine"}),
    ("Мясо и птица", {"beef_mince", "chicken_fillet", "chicken_mince", "chicken_thigh", "chicken_wings", "mixed_mince", "turkey",
                      "turkey_mince", "chicken_drumstick", "chicken_liver", "beef_stew", "pork_tenderloin"}),
    ("Рыба", {"cod", "hake", "mackerel", "pink_salmon", "pollock", "tuna_can"}),
    ("Молочное и яйца", {"butter", "cheese", "cottage", "cottage_light", "eggs", "feta", "kefir", "milk", "sourcream", "yogurt"}),
    ("Заморозка", {"frozen_veg", "green_peas", "broccoli", "cauliflower", "green_beans", "berries_frozen"}),
    ("Хлеб", {"bread", "lavash"}),
]


def department(key: str) -> str:
    for name, keys in DEPARTMENTS:
        if key in keys:
            return name
    return "Крупы и бакалея"


def collector_magnit_url(url: str) -> str:
    import collector
    return collector.magnit_url(url)


def pimg(store: str, sku: str) -> str:
    return f'/pimg/{quote(store, safe="")}/{quote(str(sku), safe="")}'


def ext_link(url: str, label: str) -> str:
    if not url:
        return ""
    url = collector_magnit_url(url)
    return (f'<a class=ext href="{E(url, quote=True)}" target=_blank rel="noopener noreferrer" '
            f'aria-label="{E(label)}" title="Открыть в магазине">↗</a>')


def store_picker(p: dict) -> str:
    """Выбор магазина: стоимость того же меню в каждом из отмеченных магазинов, текущий — выделен."""
    if not p.get("other"):
        return ""
    cur = p["store"]
    totals = sorted([(cur, p["food_total"])] + list(p["other"].items()), key=lambda x: x[1])
    cheapest = totals[0][1]
    tiles = []
    for s, v in totals:
        d = v - cheapest
        hint = "дешевле всех" if d < 1 else f"+{planner.rub(d)}"
        if s == cur:
            tiles.append(f'<div class="shop on" aria-current=true><b>{E(planner.STORE_NAMES[s])}</b>'
                         f'<span>{planner.rub(v)}</span><small>{hint} · выбран</small></div>')
        else:
            tiles.append(f'<form method=post action=/store class=shop>{hidden_t()}<input type=hidden name=store value="{E(s)}">'
                         f'<button aria-label="Собрать список в {E(planner.STORE_NAMES[s])}"><b>{E(planner.STORE_NAMES[s])}</b>'
                         f'<span>{planner.rub(v)}</span><small>{hint}</small></button></form>')
    return (f'<h2 style="margin:16px 4px 8px">Где покупаем</h2><div class=shops>{"".join(tiles)}</div>'
            f'<p class="muted small" style="margin:6px 4px 0">Сумма — во что обойдётся меню. Нажмите на магазин, '
            f'чтобы собрать список в нём. Какие магазины показывать — в <a href="/setup?step=2">настройках</a>.</p>')


def list_page(st: dict, env: dict, error: str = "") -> bytes:
    p = st.get("plan")
    if not p:
        return menu_page(st, env, error)
    store = planner.STORE_NAMES[p["store"]]
    buy = [l for l in p["lines"] if not l["pantry"]]
    pantry = [l for l in p["lines"] if l["pantry"]]
    order = [n for n, _ in DEPARTMENTS] + ["Крупы и бакалея"]
    groups: dict[str, list] = {}
    for l in buy:
        g = f'Купить в {planner.STORE_NAMES[l["store"]]}' if l["store"] != p["store"] else department(l["key"])
        groups.setdefault(g, []).append(l)
    key = f'bought-{p["created"]}-{p["store"]}'

    def row(l):
        sku = l.get("sku") or ""
        img = (f'<span class="ph s"><img src="{pimg(l["store"], sku)}" alt="" loading=lazy></span>' if sku else "")
        note = f'<div class=sku>{E(l["note"])}</div>' if l["note"] else ""
        return (f'<div class=item id="i-{E(l["key"])}" data-k="{E(l["key"])}" data-t="{E(l["name"])} — {l["packs"]} уп.">'
                f'<input type=checkbox aria-label="Купил: {E(l["name"])}">{img}'
                f'<a class=t href="/item/{E(l["key"])}" aria-label="Выбрать другой товар: {E(l["name"])}">'
                f'<div class=nm>{E(l["name"])} <span class="muted small">× {l["packs"]}</span></div>'
                f'<div class=sku>{E(l["sku_name"])}</div>{note}</a>'
                f'<span class=price>{planner.rub(l["pay"])}</span>'
                f'{ext_link(l["url"], "Открыть в магазине: " + l["sku_name"])}</div>')

    out = ['<h1>Покупки</h1>', err_card(error),
           f'<div class=lgrid><div class=lsum><div class=card><div class=row><span class=muted style="font-weight:600">{E(store)} · {plural(len(buy), "товар", "товара", "товаров")}</span>'
           f'<span class="muted small" id=prog></span></div><div style="margin-top:6px"><span class=big>{planner.rub(p["pay_total"])}</span>'
           f'<span class=muted> к оплате</span></div><div class=bar><i id=pbar style="width:0"></i></div>'
           f'<div class=muted>В меню уйдёт {planner.rub(p["food_total"])} — остальное останется в запасе.</div></div></div>',
           f'<div class=lshop>{store_picker(p)}</div><div class=litems>']
    for g in sorted(groups, key=lambda g: (not g.startswith("Купить в"), order.index(g) if g in order else 0)):
        items = groups[g]
        out.append(f'<div class=grp><h2>{E(g)}</h2><span class="muted small">{planner.rub(sum(l["pay"] for l in items))}</span></div>'
                   f'<div class="card flat">{"".join(row(l) for l in items)}</div>')
    if pantry:
        out.append(f'<details class=card><summary>Если закончилось · {len(pantry)}</summary>'
                   f'<p class="muted small" style="margin:0 0 6px">Обычно есть дома: соль, масло, мука. В сумму не входит.</p>'
                   f'<div>{"".join(row(l) for l in pantry)}</div></details>')
    out.append('</div><div class=lsend><div class=row style="gap:8px;margin-top:10px">'
               '<a id=tg class="btn" style="flex:1;margin:0;background:#2AABEE" href="https://t.me/share/url" '
               'target=_blank rel="noopener noreferrer">Telegram</a>'
               '<a id=wa class="btn" style="flex:1;margin:0;background:#25D366" href="https://wa.me/" '
               'target=_blank rel="noopener noreferrer">WhatsApp</a></div>'
               '<button id=share class=sec type=button>Скопировать список</button>'
               '<p class="muted small" style="margin:8px 4px">Нажмите на товар, чтобы выбрать другой, ↗ — открыть его '
               'на сайте магазина. Галочки сохраняются на этом устройстве. Фото товаров — с сайтов магазинов.</p></div></div>')
    out.append(f"""<script>
const K={json.dumps(key)};let s={{}};try{{s=JSON.parse(localStorage.getItem(K)||'{{}}')}}catch(e){{}}
const all=[...document.querySelectorAll('.item')],buy=all.filter(el=>!el.closest('details.card'));
function prog(){{const n=buy.filter(el=>el.classList.contains('done')).length;
document.getElementById('prog').textContent=n?'куплено '+n+' из '+buy.length:'';
document.getElementById('pbar').style.width=(buy.length?100*n/buy.length:0)+'%'}}
all.forEach(el=>{{const cb=el.querySelector(':scope>input'),k=el.dataset.k;cb.checked=!!s[k];el.classList.toggle('done',cb.checked);
cb.addEventListener('change',()=>{{s[k]=cb.checked;el.classList.toggle('done',cb.checked);prog();
try{{localStorage.setItem(K,JSON.stringify(s))}}catch(e){{}}}})}});prog();
const listText=()=>{json.dumps("Покупки · " + store)}+'\\n'+buy.filter(el=>!el.classList.contains('done')).map(el=>'— '+el.dataset.t).join('\\n')+'\\n\\nСписок собран в parampa.ru — меню на неделю под бюджет';
document.getElementById('tg').addEventListener('click',e=>{{e.currentTarget.href='https://t.me/share/url?url='+
encodeURIComponent(location.origin)+'&text='+encodeURIComponent(listText())}});
document.getElementById('wa').addEventListener('click',e=>{{e.currentTarget.href='https://wa.me/?text='+encodeURIComponent(listText())}});
document.getElementById('share').addEventListener('click',async()=>{{
try{{await navigator.clipboard.writeText(listText());document.getElementById('share').textContent='Список скопирован'}}
catch(e){{if(navigator.share)try{{await navigator.share({{text:listText()}})}}catch(e){{}}}}}});
</script>""")
    return page("Покупки", "".join(out), "list", wide=True)


def item_page(st: dict, env: dict, key: str) -> bytes:
    p = st.get("plan")
    c = cfg_of(st)
    line = next((l for l in p["lines"] if l["key"] == key), None)
    if not line:
        return list_page(st, env)
    unit = planner.ING[key]["unit"]
    k, lab = planner.per_unit_label(unit, key)
    pinned = c["pins"].get(line["store"], {}).get(key)
    con = planner.sqlite3.connect(planner.DB_PATH)
    cands = planner.candidates(con, line["store"], key)[:15]
    shop = planner.STORE_NAMES[line["store"]]
    rows = [f'<label class=cand><input type=radio name=sku value=auto{"" if pinned else " checked"}>'
            f'<span class="ph s auto">авто</span><span class=t><b>Автоматически</b><br><span class="muted small">'
            f'Самый выгодный по цене за {E(lab.split("/")[-1])} с учётом режима цен</span></span></label>']
    for o in cands:
        rows.append(f'<label class=cand><input type=radio name=sku value="{E(str(o["sku"]))}"'
                    f'{" checked" if o["sku"] == pinned else ""}>'
                    f'<span class="ph s"><img src="{pimg(line["store"], o["sku"])}" alt="" loading=lazy></span>'
                    f'<span class=t>{E(o["sku_name"])}<br><span class="muted small">{planner.rub(o["price"])} · '
                    f'{o["unit_price"] * k:.0f} {E(lab)}</span></span>{ext_link(o["url"], "Открыть в магазине: " + o["sku_name"])}</label>')
    sku = line.get("sku") or ""
    out = [back_link(f"/list#i-{key}", "Покупки"), f'<h1>{E(line["name"])}</h1>',
           f'<div class=card><div class=row style="align-items:flex-start">'
           f'<div style="flex:1"><div class=row><span class=muted>Нужно на неделю</span><b>{planner.qty_label(line["qty"], unit)}</b></div>'
           f'<div class=row style="margin-top:6px"><span class=muted>Сейчас</span><b>{line["packs"]} уп. · {planner.rub(line["pay"])}</b></div>'
           f'<div class="muted small" style="margin-top:6px">{E(line["sku_name"])}</div></div></div>'
           + (f'<a class="btn sec" href="{E(line["url"], quote=True)}" target=_blank rel="noopener noreferrer">Открыть в {E(shop)} ↗</a>'
              if line["url"] else "") + '</div>',
           f'<form method=post action=/pin class=card>{hidden_t()}<input type=hidden name=store value="{E(line["store"])}">'
           f'<input type=hidden name=key value="{E(key)}"><h2>Другой товар в {E(shop)}</h2>'
           f'{"".join(rows)}<button>Сохранить</button></form>']
    if sku:
        out.insert(2, f'<div style="display:flex;justify-content:center;margin:-4px 0 12px"><span class=ph '
                      f'style="width:140px;height:140px;border-radius:18px;background:#fff;border:1px solid var(--line)">'
                      f'<img src="{pimg(line["store"], sku)}" alt="{E(line["sku_name"])}" style="object-fit:contain"></span></div>')
    return page(line["name"], "".join(out), "list")


# ------------------------------------------------------------------ рецепт
def recipe_page(key: str, st: dict, env: dict, error: str = "", meals: int = 1) -> bytes:
    r = planner.REC[key]
    c = cfg_of(st)
    plan = st.get("plan") or {}
    if not meals:          # без ?x= — для блюда, которое готовим впрок, сразу показываем всю партию
        meals = (sum(1 for _, m, k in plan.get("slots", []) if k == key and m != "breakfast")
                 if plan.get("cook_days") and r["meal"] != "breakfast" else 1) or 1
    meals = max(1, min(8, meals))
    alts = (st.get("plan") or {}).get("alt_map") or {}
    t = planner.recipe_text(r, c, meals, alts)
    cost = safe_costs(c).get(key)
    kc, pr, fa, ca = (v * planner.factor(c) / planner.eaters(c) for v in planner.recipe_nutrition(r, alts))

    def ing_row(k, n, q, instead):
        if instead:
            hint = f"вместо: {instead.lower()}"
        else:
            opts = [planner.ING[a]["name"].lower() for a in planner.alt_options(k)
                    if planner.alt_allowed(r, k, a) and a not in c["excluded_ings"]]
            hint = ("можно: " + ", ".join(opts)) if opts else ""
        sub = f'<br><span class="muted small">{E(hint)}</span>' if hint else ""
        return f"<li><span>{E(n)}{sub}</span><span class=muted>{E(q)}</span></li>"
    ings = "".join(ing_row(*x) for x in t["ings"])
    subs = planner.recipe_subs(r, alts)
    subs_note = ('<p class="muted small" style="margin:10px 0 0">В шагах: ' + "; ".join(
        f'«{E(planner.ING[o]["name"].lower())}» — это {E(planner.ING[a]["name"].lower())}' for o, a in subs.items())
        + '. Готовьте так же.</p>') if subs else ""
    if t["water"]:
        ings += f"<li><span>Вода</span><span class=muted>{t['water'] / 1000:.1f} л</span></li>".replace(".", ",")
    steps = "".join(f'<label class=stp id="step-{i}"><input type=checkbox><span><b>{i}.</b>{E(x)}</span></label>'
                    for i, x in enumerate(t["steps"], 1)) or "<p class=muted>Шаги для этого блюда ещё не написаны.</p>"
    own, _ = photo_of(key)
    ai = auto_idx(key)
    cr = photos.credit(key, ai) if not own and ai is not None else None
    credit = (f'<div class="muted small" style="margin:0 4px 10px">Иллюстрация сгенерирована нейросетью</div>'
              if cr and cr.get("local") else
              f'<div class="muted small" style="margin:0 4px 10px">Фото похожего блюда: {E(cr["author"])}, {E(cr["license"])}, '
              f'<a href="{E(cr["page"])}" target=_blank rel="noopener noreferrer">Wikimedia Commons</a></div>' if cr else "")
    anon = not getattr(_req, "uid", None)
    in_plan = st.get("plan") and any(k == key for _, _, k in st["plan"]["slots"])
    backto = (f'/dishes?kind={"breakfast" if r["meal"] == "breakfast" else "main"}' if in_plan
              else "/recipes" if anon or not st.get("plan") else "/")
    batch_n = meals
    if batch_n == 1 and in_plan and r["meal"] != "breakfast" and st["plan"].get("cook_days"):
        batch_n = sum(1 for _, m, k in st["plan"]["slots"] if k == key and m != "breakfast")   # вся партия
    batch_n = max(2, batch_n)
    seg = "".join(f'<a href="/recipe/{E(key)}?x={n}" class="{"on" if n == meals else ""}">'
                  f'{"На 1 приём" if n == 1 else "На " + plural(n, "приём", "приёма", "приёмов")}</a>' for n in (1, batch_n))
    meal_name = "Завтрак" if r["meal"] == "breakfast" else "Обед или ужин"
    out = [back_link(backto, "Все рецепты" if backto == "/recipes" else "Назад"), err_card(error),
           f'<div class=rgrid><div class=rhero><div class=hero><img src="{img_url(key)}" alt="{E(dname(r))}"></div>{credit}</div>',
           f'<div class=rhead><h1>{E(dname(r))}{fav(r)}</h1>',
           f'<div class=facts><span>{r["minutes"]} мин</span><span>{meal_name}</span><span>{E(family_label(c))}</span>'
           f'{f"<span>≈ {planner.rub(cost * meals)}</span>" if cost else ""}</div>',
           f'<div class=seg>{seg}</div>',
           f'<div class="card tint"><div class=row><span>Выход готового блюда</span><b style="font-size:20px">{kg(t["yield"])}</b></div>'
           f'<div class="muted small" style="margin-top:4px">Примерно, зависит от продуктов и плиты. Порция взрослого ≈ '
           f'{kc:.0f} ккал · Б {pr:.0f} · Ж {fa:.0f} · У {ca:.0f} г.</div></div></div>',
           f'<div class=rings><div class=card><h2>Продукты</h2><ul class=ings>{ings}</ul>'
           f'<div class="muted small" style="margin-top:6px">Соль, перец и зелень — по вкусу.</div></div></div>',
           f'<div class=rsteps><div class=card><h2>Как готовить</h2>{steps}{subs_note}</div></div><div class=rrest>']
    seo = recipe_meta(r, t, kc, pr, fa, ca, key)
    if anon:
        out.append('<div class="card tint"><h2>Меню на неделю с этим блюдом</h2><p style="margin:0">Подберём завтраки, '
                   'обеды и ужины под ваш бюджет, рассчитаем продукты на семью и найдём магазин, где список '
                   'покупок дешевле.</p><form method=post action=/start><button>Подобрать меню</button></form></div>')
        out.append(similar_block(r))
        return page(dname(r), "".join(out) + "</div></div>", "recipes", seo, wide=True)
    photo = ("" if own else
             f'<form method=post action="/photo/{E(key)}/next">{hidden_t()}'
             f'<button class=sec>{"Другое фото" if cr else "Найти фото в интернете"}</button></form>')
    if getattr(_req, "guest", False):
        photo += '<p class="muted small">Своё фото можно загрузить после <a href="/account">входа по почте</a>.</p>'
    else:
        photo += (f'<form method=post action="/photo/{E(key)}" enctype="multipart/form-data">{hidden_t()}'
                  f'<p class="muted small">Своё фото (JPG, PNG или WEBP до 8 МБ) заменит найденное.</p>'
                  f'<input type=file name=photo accept="image/jpeg,image/png,image/webp" aria-label="Файл с фото">'
                  f'<button class=sec>Загрузить своё фото</button></form>')
        if own:
            photo += (f'<form method=post action="/photo/{E(key)}/delete">{hidden_t()}'
                      f'<button class="sec danger">Убрать своё фото</button></form>')
    out.append(f'<details class=card><summary>Фото блюда</summary>{photo}</details>')
    return page(dname(r), "".join(out) + "</div></div>", "dishes", seo, wide=True)


# ------------------------------------------------------------------ публичные страницы для поиска
RECIPE_SECTIONS = [
    ("zavtraki", "Завтраки", lambda r: r["meal"] == "breakfast"),
    ("supy", "Супы", lambda r: "soup" in r["tags"]),
    ("ryba", "Рыба", lambda r: "fish" in r["tags"]),
    ("farsh", "Котлеты, тефтели и блюда из фарша", lambda r: r.get("group") == "mince"),
    ("kurica", "Курица и индейка", lambda r: r.get("group") in ("breast", "thigh", "wings", "turkey")),
    ("myaso", "Говядина, свинина и печень", lambda r: r.get("group") in ("beef", "pork", "liver")),
    ("drugoe", "Творог, яйца и другое", lambda r: True),
]


def short_ing(k: str) -> str:
    """«Рис круглозёрный/длиннозёрный» → «рис круглозёрный», «Сметана 15–20%» → «сметана», «Яйца С1/С0» → «яйца»."""
    name = planner.ING[k]["name"].split("/")[0].split("(")[0]
    return " ".join(w for w in name.split() if not re.search(r"\d", w)).lower().strip(" ,")


def main_ings(r: dict, n: int = 3) -> list[str]:
    """Главные продукты блюда — по количеству, без лука, чеснока, яиц и бакалеи."""
    skip = planner.PANTRY | {"onion", "garlic", "eggs", "butter", "sourcream", "milk"}
    ks = sorted((k for k in r["ing"] if k not in skip), key=lambda k: -r["ing"][k] * (50 if planner.ING[k]["unit"] == "pcs" else 1))
    return [short_ing(k) for k in ks[:n]]


def recipe_section(r: dict) -> tuple[str, str]:
    for slug, name, test in RECIPE_SECTIONS:
        if test(r):
            return slug, name
    return "drugoe", "Другое"


def step_name(i: int, text: str) -> str:
    """Короткое имя шага для разметки: «Шаг 2. Обжарить лук с морковью»."""
    head = re.split(r"[.,;:]| — ", text, maxsplit=1)[0].strip()
    words = head.split()
    if len(words) > 7:
        head = " ".join(words[:7]) + "…"
    return f"Шаг {i}. {head}"


def recipe_meta(r: dict, t: dict, kc, pr, fa, ca, key: str) -> dict:
    """Заголовок, описание и разметка schema.org/Recipe для поисковиков (рецепт на семью 2 + 2 по умолчанию)."""
    name = r["name"]
    main = main_ings(r, 4)
    desc = (f"{name}: пошаговый рецепт на семью из 4 человек. Продукты: {', '.join(main)}. "
            f"{r['minutes']} минут, выход около {kg(t['yield'])}, {kc:.0f} ккал на порцию взрослого.")
    section = recipe_section(r)[1]
    ld = {"@context": "https://schema.org", "@type": "Recipe", "name": name, "description": desc,
          "image": [abs_url(img_url(key))], "recipeCategory": section,
          "recipeYield": "4 порции", "totalTime": f"PT{r['minutes']}M",
          "recipeIngredient": [f"{n} — {q}" for _, n, q, _ in t["ings"]],
          "recipeCuisine": "Домашняя кухня",
          "keywords": ", ".join(dict.fromkeys([name.lower(), section.lower(), *main, "рецепт на семью",
                                              "бюджетное меню", "меню на неделю"])),
          "recipeInstructions": [{"@type": "HowToStep", "name": step_name(i, x), "text": x,
                                  "url": abs_url(f"/recipe/{key}#step-{i}")}
                                 for i, x in enumerate(t["steps"], 1)],
          "nutrition": {"@type": "NutritionInformation", "calories": f"{kc:.0f} ккал",
                        "proteinContent": f"{pr:.0f} г", "fatContent": f"{fa:.0f} г", "carbohydrateContent": f"{ca:.0f} г"},
          "author": {"@type": "Organization", "name": "Парампару"}}
    crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Рецепты", "item": abs_url("/recipes")},
        {"@type": "ListItem", "position": 2, "name": section,
         "item": abs_url(f"/recipes#{recipe_section(r)[0]}")},
        {"@type": "ListItem", "position": 3, "name": name, "item": abs_url(f"/recipe/{key}")}]}
    return {"title": f"{name} — рецепт на семью с граммовками | Парампару", "description": desc,
            "canonical": f"/recipe/{key}", "index": True, "image": img_url(key), "jsonld": [ld, crumbs]}


def similar_block(r: dict) -> str:
    slug, name = recipe_section(r)
    same = [x for x in planner.RECIPES if x["key"] != r["key"] and recipe_section(x)[0] == slug]
    same = sorted(same, key=lambda x: ("fav" not in x["tags"], x["minutes"]))[:6]
    if not same:
        return ""
    links = "".join(f'<a class=meal href="/recipe/{E(x["key"])}">{thumb(x["key"])}<span class=t><h3>{E(x["name"])}</h3>'
                    f'<span class="muted small">{x["minutes"]} мин</span></span></a>' for x in same)
    return (f'<h2 style="margin:18px 4px 8px">Ещё: {E(name.lower())}</h2><div class="card flat">{links}</div>'
            f'<a class="btn sec" href="/recipes">Все рецепты</a>')


def recipes_page() -> bytes:
    groups: dict[str, list] = {}
    for r in planner.RECIPES:
        groups.setdefault(recipe_section(r)[0], []).append(r)
    toc = "".join(f'<a class=chip href="#{slug}">{E(name)}</a>'
                  for slug, name, _ in RECIPE_SECTIONS if groups.get(slug))
    parts = []
    for slug, name, _ in RECIPE_SECTIONS:
        rs = sorted(groups.get(slug, []), key=lambda x: ("fav" not in x["tags"], x["name"]))
        if not rs:
            continue
        rows = "".join(f'<a class=meal href="/recipe/{E(x["key"])}">{thumb(x["key"])}<span class=t><h3>{E(x["name"])}'
                       f'{fav(x)}</h3><span class="muted small">{x["minutes"]} мин</span></span></a>' for x in rs)
        parts.append(f'<h2 id={slug} style="margin:20px 4px 8px">{E(name)} <span class="muted small">{len(rs)}</span></h2>'
                     f'<div class="card flat">{rows}</div>')
    n = len(planner.RECIPES)
    cta = ('<a class=btn href="/setup">Подобрать меню на неделю</a>' if getattr(_req, "uid", None) else
           '<form method=post action=/start><button>Подобрать меню на неделю</button></form>')
    body = (f'<h1>Рецепты на каждый день для семьи</h1>'
            f'<p class=muted style="margin:-4px 0 12px">{n} простых домашних блюд: завтраки, супы, курица, рыба, котлеты. '
            f'У каждого — продукты в граммах на семью из 4 человек, пошаговые шаги, время и КБЖУ. '
            f'★ — блюда, которые любят дети.</p>{cta}'
            f'<div class=chips style="margin:14px 0 4px">{toc}</div>' + collections_block()
            + '<a class="btn sec" href="/menu">Готовые меню на неделю под бюджет</a>' + "".join(parts) + cta)
    items = [{"@type": "ListItem", "position": i, "url": abs_url(f"/recipe/{r['key']}")}
             for i, r in enumerate(planner.RECIPES, 1)]
    return page("Рецепты", body, "recipes", {
        "title": f"Рецепты на каждый день для семьи — {n} блюд с граммовками | Парампару",
        "description": f"{n} простых домашних рецептов на семью из 4 человек: завтраки, супы, курица, рыба, "
                       "котлеты и запеканки. Граммовки, пошаговые шаги, время готовки и КБЖУ.",
        "canonical": "/recipes", "index": True,
        "jsonld": [{"@context": "https://schema.org", "@type": "ItemList", "itemListElement": items}]})


ROBOTS = """User-agent: *
Disallow: /setup
Disallow: /dishes
Disallow: /list
Disallow: /swap/
Disallow: /item/
Disallow: /account
Disallow: /admin/
Disallow: /pimg/
Disallow: /photo/
Disallow: /m/
Allow: /

User-agent: Yandex
Clean-param: x /recipe/
Disallow: /setup
Disallow: /dishes
Disallow: /list
Disallow: /swap/
Disallow: /item/
Disallow: /account
Disallow: /admin/
Disallow: /pimg/
Disallow: /photo/
Disallow: /m/
Allow: /

Sitemap: {site}/sitemap.xml
"""


def sitemap() -> bytes:
    day = now_msk().strftime("%Y-%m-%d")
    menus = seo_menus.load()["menus"]
    urls = ([("/", "1.0"), ("/menu", "0.9"), ("/recipes", "0.9")]
            + [(f"/menu/{x['slug']}", "0.8") for x in seo_menus.pages() if x["slug"] in menus]
            + [(f"/recipes/{c[0]}", "0.8") for c in COLLECTIONS if len(collection_recipes(c[0])) >= 3]
            + [(f"/recipe/{r['key']}", "0.7") for r in planner.RECIPES] + [("/privacy", "0.2")])
    body = "".join(f"<url><loc>{abs_url(u)}</loc><lastmod>{day}</lastmod><priority>{pr}</priority></url>" for u, pr in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + body + "</urlset>").encode()



# ------------------------------------------------------------------ готовые меню под бюджет (/menu)
def week_table(slots: list, start_day: int, alts: dict | None, cook_days: list | None) -> str:
    """Меню по дням: завтрак, обед, ужин со ссылками на рецепты."""
    order = {"breakfast": 0, "lunch": 1, "dinner": 2}
    days = sorted({d for d, _, _ in slots})
    out = []
    for d in days:
        wd = WEEKDAYS_FULL[(start_day + d) % 7].capitalize()
        cook = " · <span class=tag>готовим</span>" if cook_days and d in cook_days else ""
        rows = "".join(
            f'<li><span class="muted small">{planner.MEAL_NAMES[m]}</span><br>'
            f'<a href="/recipe/{E(k)}">{E(planner.dish_name(planner.REC[k], alts))}</a></li>'
            for _, m, k in sorted((x for x in slots if x[0] == d), key=lambda x: order[x[1]]))
        out.append(f'<div class=wday><h3>{wd}{cook}</h3><ul>{rows}</ul></div>')
    return f'<div class=week>{"".join(out)}</div>'


def plan_shopping(plan: dict) -> str:
    """Список покупок по отделам — для публичных страниц (без ссылок на выбор товара)."""
    order = [n for n, _ in DEPARTMENTS] + ["Крупы и бакалея"]
    groups: dict[str, list] = {}
    for l in plan["lines"]:
        if not l["pantry"]:
            groups.setdefault(department(l["key"]), []).append(l)
    out = []
    for g in sorted(groups, key=lambda g: order.index(g) if g in order else 99):
        rows = "".join(f'<li><span>{E(l["name"])} <span class="muted small">— {planner.qty_label(l["qty"], planner.ING[l["key"]]["unit"])}'
                       f'</span></span><span class=muted>{planner.rub(l["pay"])}</span></li>' for l in groups[g])
        out.append(f'<h3 style="margin:14px 0 4px">{E(g)}</h3><ul class=ings>{rows}</ul>')
    return "".join(out)


SEO_CSS = ("<style>.week{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:12px}"
           ".wday{background:#fff;border:1px solid var(--line);border-radius:14px;padding:10px 12px}"
           ".wday h3{font-size:15px;margin:0 0 4px}.wday ul{list-style:none;margin:0;padding:0}"
           ".wday li{padding:4px 0;font-size:14px;line-height:1.3}.wday a{color:var(--ink)}"
           "@media(max-width:420px){.week{grid-template-columns:1fr}}</style>")


def prices_date() -> str:
    ts = planner.last_collected() or ""
    try:
        return datetime.fromisoformat(ts).strftime("%d.%m.%Y")
    except ValueError:
        return "сегодня"


def budget_menu_page(slug: str) -> bytes | None:
    data = seo_menus.load()
    m = data["menus"].get(slug)
    if not m:
        return None
    plan, b = m["plan"], m["budget"]
    store = planner.STORE_NAMES[plan["store"]]
    others = sorted(plan.get("other", {}).items(), key=lambda x: x[1])
    cmp_rows = "".join(f'<div class=row style="min-height:32px"><span>{E(planner.STORE_NAMES[s_])}</span>'
                       f'<span>{planner.rub(v)}</span></div>' for s_, v in others)
    dishes = planner.dishes_summary([tuple(x) for x in plan["slots"]], plan.get("cook_days"))
    mains = [k for k, _, _ in dishes if planner.REC[k]["meal"] != "breakfast"]
    bfs = [k for k, _, _ in dishes if planner.REC[k]["meal"] == "breakfast"]
    alts = plan.get("alt_map")
    names = lambda ks: ", ".join(planner.dish_name(planner.REC[k], alts).lower() for k in ks)
    h1 = f"Меню на неделю на {b:,} рублей {m['family']}".replace(",", " ")
    cook_days = plan.get("cook_days") or []
    cook_txt = " и ".join(WEEKDAYS_FULL[d % 7] for d in cook_days)
    siblings = [x for x in seo_menus.pages() if x["slug"] in data["menus"] and x["slug"] != slug]
    same_fam = [x for x in siblings if (x["adults"], x["kids"]) == (m["adults"], m["kids"])]
    other_fam = [x for x in siblings if (x["adults"], x["kids"]) != (m["adults"], m["kids"]) and x["budget"] == b]
    links = "".join(f'<a class=chip href="/menu/{x["slug"]}">на {x["budget"]:,} ₽</a>'.replace(",", " ") for x in same_fam)
    links2 = "".join(f'<a class=chip href="/menu/{x["slug"]}">{E(x["family"])}</a>' for x in other_fam)
    body = (SEO_CSS + f'<h1>{E(h1)}</h1>'
            f'<p class=muted style="margin:-4px 0 12px">Готовое меню {E(m["family_long"])}: завтраки, обеды и ужины '
            f'на 7 дней, рецепты и список продуктов с ценами. Обеды и ужины готовим 2 раза в неделю — {E(cook_txt)}.</p>'
            f'<div class=card><div class=row><span class=muted style="font-weight:600">Продукты на неделю</span>'
            f'<span class=pill>в бюджете</span></div><div style="margin-top:6px"><span class=big>{planner.rub(plan["food_total"])}</span>'
            f'<span class=muted> из {planner.rub(b)}</span></div>'
            f'<div class=muted style="margin-top:6px">{E(store)} — дешевле всего, на кассе {planner.rub(plan["pay_total"])}. '
            f'{E(m["tier_note"])}</div>'
            + (f'<details style="margin-top:6px"><summary>То же меню в других магазинах</summary>{cmp_rows}</details>' if cmp_rows else "")
            + f'<p class="muted small" style="margin:8px 0 0">Цены доставки в Москве и области на {prices_date()}, '
              f'пересчитываются каждое утро.</p></div>'
            f'<form method=post action=/start><input type=hidden name=from value="{E(slug)}">'
            f'<button>Взять это меню и поменять под себя</button></form>'
            + ('<p class="muted small" style="margin:6px 4px 0;text-align:center">Ваше текущее меню заменится этим.</p>'
               if (getattr(_req, "st", None) or {}).get("plan") else "") +
            f'<h2 style="margin:20px 4px 8px">Меню по дням</h2>'
            + week_table([tuple(x) for x in plan["slots"]], 0, alts, cook_days)
            + f'<div class=card><h2>Что готовим</h2><p style="margin:0 0 6px"><b>Обеды и ужины:</b> {E(names(mains))}.</p>'
              f'<p style="margin:0"><b>Завтраки:</b> {E(names(bfs))}.</p></div>'
            f'<div class=card><h2>Список продуктов на неделю</h2><p class="muted small" style="margin:0">'
            f'Цены {E(store)}. Соль, масло и муку обычно не покупают каждую неделю — в списке их нет.</p>'
            + plan_shopping(plan) + '</div>'
            + (f'<h2 style="margin:20px 4px 8px">Другой бюджет</h2><div class=chips>{links}</div>' if links else "")
            + (f'<h2 style="margin:20px 4px 8px">Другой состав семьи</h2><div class=chips>{links2}</div>' if links2 else "")
            + '<div class="card tint" style="margin-top:16px"><h2>Своё меню за минуту</h2><p style="margin:0">Укажите свою '
              'семью, бюджет и магазины — подберём меню, которое подходит именно вам, и соберём список покупок.</p>'
              '<form method=post action=/start><button>Подобрать своё меню</button></form></div>')
    desc = (f"{h1}: готовое меню на 7 дней с рецептами и списком продуктов. По ценам на {prices_date()} — "
            f"{planner.rub(plan['food_total'])} в {store}. Обеды: {names(mains[:3])}.")
    crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Меню на неделю", "item": abs_url("/menu")},
        {"@type": "ListItem", "position": 2, "name": h1, "item": abs_url(f"/menu/{slug}")}]}
    return page(h1, body, "recipes", {"title": f"{h1} — рецепты и список продуктов | Парампару",
                                      "description": desc, "canonical": f"/menu/{slug}", "index": True,
                                      "jsonld": [crumbs]})


def menus_index_page() -> bytes:
    data = seo_menus.load()
    groups: dict[tuple, list] = {}
    for x in seo_menus.pages():
        if x["slug"] in data["menus"]:
            groups.setdefault((x["adults"], x["kids"]), []).append(x)
    parts = []
    for fam, xs in groups.items():
        rows = "".join(f'<a class=setrow href="/menu/{x["slug"]}"><span>На {x["budget"]:,} рублей'.replace(",", " ")
                       + f'<br><span class="muted small">сегодня {planner.rub(data["menus"][x["slug"]]["plan"]["food_total"])}'
                       f' в {E(planner.STORE_NAMES[data["menus"][x["slug"]]["plan"]["store"]])}</span></span></a>' for x in xs)
        parts.append(f'<h2 style="margin:18px 4px 8px">{E(seo_menus.FAMILIES[fam][1].capitalize())}</h2>'
                     f'<div class=card style="padding:4px 16px">{rows}</div>')
    body = ('<h1>Меню на неделю под бюджет</h1><p class=muted style="margin:-4px 0 12px">Готовые меню на 7 дней для '
            'одного, двоих и семьи с детьми: завтраки, обеды и ужины с рецептами и список продуктов. Суммы — по '
            f'сегодняшним ценам доставки Магнита, ВкусВилла, Глобуса и METRO ({prices_date()}).</p>'
            + "".join(parts) +
            '<form method=post action=/start><button>Подобрать меню под свою семью</button></form>')
    return page("Меню на неделю под бюджет", body, "recipes", {
        "title": "Меню на неделю под бюджет: на 3000, 5000, 7000 и 10 000 рублей | Парампару",
        "description": "Готовые меню на неделю для одного, двоих и семьи из 3–5 человек под разный бюджет: "
                       "рецепты и список продуктов по сегодняшним ценам доставки в Москве.",
        "canonical": "/menu", "index": True})


SEO_STATE = {"busy": False}


def seo_refresher() -> None:
    """Фоновый поток: пересчитывает страницы /menu, когда сборщик обновил цены."""
    import time as _t
    while True:
        try:
            data = seo_menus.load()
            if planner.last_collected() and planner.last_collected() != data.get("prices_at"):
                SEO_STATE["busy"] = True
                seo_menus.refresh(lock=PLAN_SEM, log=log.info)
        except Exception as e:  # noqa: BLE001
            log.warning("SEO-меню не пересчитались: %s", e)
        finally:
            SEO_STATE["busy"] = False
        _t.sleep(1800)


# ------------------------------------------------------------------ подборки рецептов (/recipes/<подборка>)
def _has(*keys):
    return lambda r: any(k in r["ing"] for k in keys)


COLLECTIONS = [
    ("iz-kurinogo-farsha", "Что приготовить из куриного фарша", _has("chicken_mince"),
     "Тефтели, котлеты, голубцы и суп с фрикадельками из куриного фарша — простые блюда, которые любят дети."),
    ("iz-farsha-indeyki", "Что приготовить из фарша индейки", _has("turkey_mince"),
     "Нежирные блюда из фарша индейки: тефтели, котлеты, макароны с соусом и фаршированные кабачки."),
    ("iz-farsha", "Блюда из фарша на каждый день", _has("chicken_mince", "turkey_mince", "beef_mince", "mixed_mince"),
     "Котлеты, тефтели, запеканки и макароны по-флотски — всё, что можно приготовить из фарша."),
    ("iz-kuricy", "Блюда из курицы на ужин", _has("chicken_fillet", "chicken_thigh", "chicken_drumstick", "chicken_wings"),
     "Курица с гречкой, рисом и овощами, тушёная и запечённая — простые ужины для всей семьи."),
    ("iz-indeyki", "Блюда из индейки", _has("turkey", "turkey_mince"),
     "Индейка с гречкой, рисом и овощами, гуляш и котлеты — лёгкие блюда с большим количеством белка."),
    ("iz-pecheni", "Блюда из куриной печени", _has("chicken_liver"),
     "Печень в сметане, с пюре и печёночные оладьи — недорогие блюда, богатые железом."),
    ("iz-ryby", "Рыбные блюда на ужин", lambda r: "fish" in r["tags"],
     "Минтай, хек, треска и горбуша: запечённая рыба, рыбные котлеты, уха и паста с тунцом."),
    ("iz-tvoroga", "Что приготовить из творога", _has("cottage", "cottage_light"),
     "Сырники, ленивые вареники, творожная запеканка и творог с ягодами — завтраки и ужины для детей."),
    ("iz-kabachkov", "Блюда с кабачками", _has("zucchini"),
     "Кабачки в рагу, запеканках, с курицей, рыбой и фаршем."),
    ("s-grechkoy", "Блюда с гречкой", _has("buckwheat"),
     "Гречка по-купечески, с курицей, грибами, тефтелями и печенью."),
    ("s-bulgurom", "Блюда с булгуром", _has("bulgur"),
     "Булгур с курицей, рыбой и тефтелями — быстрый и сытный гарнир."),
    ("supy", "Супы на каждый день", lambda r: "soup" in r["tags"],
     "Борщ, щи, куриный суп, суп с фрикадельками, уха и супы-пюре — на семью из 4 человек."),
    ("bystrye-uzhiny", "Быстрые ужины за 30–35 минут", lambda r: r["meal"] == "main" and r["minutes"] <= 35,
     "Ужины, которые готовятся за полчаса: паста, курица с гарниром, рыба и салаты."),
    ("lyubimye-detmi", "Блюда, которые любят дети", lambda r: r["meal"] == "main" and "fav" in r["tags"],
     "Тефтели, котлеты, макароны, сырники и супы, которые обычно едят без уговоров."),
    ("zavtraki-dlya-detey", "Завтраки для детей", lambda r: r["meal"] == "breakfast" and "fav" in r["tags"],
     "Сырники, блины, оладьи, гренки, маффины и каши, которые дети едят с удовольствием."),
    ("legkie-uzhiny", "Лёгкие ужины", lambda r: r["meal"] == "main" and "light" in r["tags"] and "soup" not in r["tags"],
     "Нежирные ужины с курицей, индейкой, рыбой и овощами."),
    ("na-neskolko-dney", "Блюда, которые можно приготовить на 2–3 дня",
     lambda r: r["meal"] == "main" and "nobatch" not in r["tags"] and ("soup" in r["tags"] or r.get("group") in ("mince", "thigh", "beef")),
     "Супы, котлеты, тефтели и тушёное мясо: готовим один раз — едим несколько дней, в холодильнике хранятся до 4 дней."),
]
COLLECTION_BY_SLUG = {c[0]: c for c in COLLECTIONS}


def collection_recipes(slug: str) -> list:
    _, _, test, _ = COLLECTION_BY_SLUG[slug]
    return sorted((r for r in planner.RECIPES if test(r)), key=lambda r: ("fav" not in r["tags"], r["minutes"]))


def collection_page(slug: str) -> bytes | None:
    if slug not in COLLECTION_BY_SLUG:
        return None
    _, title, _, intro = COLLECTION_BY_SLUG[slug]
    rs = collection_recipes(slug)
    if len(rs) < 3:
        return None
    rows = "".join(f'<a class=meal href="/recipe/{E(r["key"])}">{thumb(r["key"])}<span class=t><h3>{E(r["name"])}{fav(r)}</h3>'
                   f'<span class="muted small">{r["minutes"]} мин · {E(", ".join(main_ings(r)))}'
                   f'</span></span></a>' for r in rs)
    other = "".join(f'<a class=chip href="/recipes/{c[0]}">{E(c[1])}</a>' for c in COLLECTIONS
                    if c[0] != slug and len(collection_recipes(c[0])) >= 3)
    h1 = f"{title}: {plural(len(rs), 'рецепт', 'рецепта', 'рецептов')}"
    body = (f'<h1>{E(h1)}</h1><p class=muted style="margin:-4px 0 12px">{E(intro)} У каждого рецепта — продукты '
            f'в граммах на семью из 4 человек, шаги и время готовки.</p><div class="card flat">{rows}</div>'
            '<div class="card tint"><h2>Меню на неделю с такими блюдами</h2><p style="margin:0">Подберём завтраки, обеды '
            'и ужины под ваш бюджет и соберём список покупок там, где дешевле.</p>'
            '<form method=post action=/start><button>Подобрать меню</button></form></div>'
            f'<h2 style="margin:20px 4px 8px">Другие подборки</h2><div class=chips>{other}</div>')
    items = [{"@type": "ListItem", "position": i, "url": abs_url(f"/recipe/{r['key']}")} for i, r in enumerate(rs, 1)]
    return page(title, body, "recipes", {
        "title": f"{title} — {plural(len(rs), 'рецепт', 'рецепта', 'рецептов')} с граммовками | Парампару",
        "description": f"{intro} {len(rs)} рецептов с продуктами в граммах, шагами и временем готовки.",
        "canonical": f"/recipes/{slug}", "index": True,
        "jsonld": [{"@context": "https://schema.org", "@type": "ItemList", "itemListElement": items}]})


def collections_block() -> str:
    return ('<h2 style="margin:16px 4px 8px">Подборки</h2><div class=chips>'
            + "".join(f'<a class=chip href="/recipes/{c[0]}">{E(c[1])}</a>' for c in COLLECTIONS
                      if len(collection_recipes(c[0])) >= 3) + '</div>')


# ------------------------------------------------------------------ «Поделиться меню» (/m/<token>)
def share_snapshot(st: dict) -> dict:
    p, c = st["plan"], cfg_of(st)
    keep = ("slots", "store", "food_total", "pay_total", "food_budget", "cook_days", "alt_map", "created", "other")
    return {"plan": {k: p.get(k) for k in keep}, "adults": int(c["adults"]), "kids": int(c["kids"]),
            "start_day": int(c["start_day"]), "days": len({d for d, _, _ in p["slots"]})}


def shared_menu_page(token: str, data: dict, just_shared: bool = False) -> bytes:
    p = data["plan"]
    fam = f'{data["adults"]} взр.' + (f' + {data["kids"]} дет.' if data["kids"] else "")
    store = planner.STORE_NAMES[p["store"]]
    title = f'Меню на {"неделю" if data["days"] >= 7 else plural(data["days"], "день", "дня", "дней")} · {planner.rub(p["food_total"])}'
    dishes = planner.dishes_summary([tuple(x) for x in p["slots"]], p.get("cook_days"))
    mains = [planner.dish_name(planner.REC[k], p.get("alt_map")) for k, _, _ in dishes if planner.REC[k]["meal"] != "breakfast"]
    url = abs_url(f"/m/{token}")
    share = ""
    if just_shared:
        txt = f"{title} на {fam}: {', '.join(mains[:4]).lower()}…"
        share = (f'<div class="card tint"><b>Ссылка на меню готова</b><p class="muted small" style="margin:4px 0 8px">'
                 f'Кто откроет ссылку, увидит меню и рецепты, но не сможет его поменять.</p>'
                 f'<div class=row style="gap:8px"><a class=btn style="flex:1;margin:0;background:#2AABEE" target=_blank '
                 f'rel="noopener noreferrer" href="https://t.me/share/url?url={quote(url)}&text={quote(txt)}">Telegram</a>'
                 f'<a class=btn style="flex:1;margin:0;background:#25D366" target=_blank rel="noopener noreferrer" '
                 f'href="https://wa.me/?text={quote(txt + " " + url)}">WhatsApp</a></div>'
                 f'<button class=sec type=button id=cp data-u="{E(url)}">Скопировать ссылку</button></div>'
                 '<script>document.getElementById("cp").addEventListener("click",async e=>{try{await navigator.clipboard'
                 '.writeText(e.target.dataset.u);e.target.textContent="Ссылка скопирована"}catch(_){}});</script>')
    body = (SEO_CSS + share + f'<h1>{E(title)}</h1><p class=muted style="margin:-4px 0 12px">{E(fam)} · продукты в '
            f'{E(store)} · меню от {E(p.get("created") or "")}</p>'
            + week_table([tuple(x) for x in p["slots"]], data["start_day"], p.get("alt_map"), p.get("cook_days"))
            + '<div class="card tint"><h2>Хотите такое же меню под свою семью?</h2><p style="margin:0">Парампару подбирает '
              'завтраки, обеды и ужины под ваш бюджет, даёт рецепты и список покупок там, где дешевле.</p>'
              '<form method=post action=/start><button>Подобрать своё меню</button></form></div>')
    meta = {"title": f"{title} — {fam} | Парампару", "description": "Обеды и ужины: " + ", ".join(mains).lower() + ".",
            "index": False}
    out = page(title, body, "recipes", meta).decode()
    # превью в мессенджерах — даже для страницы без индексации
    og = (f'<meta property="og:title" content="{E(title + " — " + fam, quote=True)}">'
          f'<meta property="og:description" content="{E(meta["description"], quote=True)}">'
          f'<meta property="og:image" content="{E(abs_url("/icon-512.png"))}"><meta property="og:url" content="{E(url)}">')
    return out.replace("<meta name=robots content=noindex>", "<meta name=robots content=noindex>" + og, 1).encode()

# ------------------------------------------------------------------ вход, профиль, политика
def login_form(email: str = "", title: str = "Вход по почте", button: str = "Получить код", secondary: bool = False) -> str:
    return f"""<div class=card><h2>{title}</h2>
<form method=post action=/login>
<label><div class=lab>Электронная почта</div><input type=email name=email required maxlength=254 autocomplete=email value="{E(email)}"></label>
<label class=chk style="margin-top:10px"><input type=checkbox name=agree value=1 required>
<span class=small>Соглашаюсь с <a href="/privacy" target=_blank>политикой обработки персональных данных</a></span></label>
<button{" class=sec" if secondary else ""}>{button}</button></form>
<p class="muted small" style="margin:10px 0 0">Пароль не нужен: пришлём код из 6 цифр.</p></div>"""


LANDING_FAQ = [('Сколько стоит пользоваться сервисом?', 'Бесплатно. Регистрация не нужна: меню сохраняется в браузере, а по почте его можно сохранить, чтобы открыть с другого устройства.'), ('Как сервис подбирает меню под бюджет?', 'Вы указываете бюджет на неделю, состав семьи и магазины. Сервис подбирает завтраки, обеды и ужины так, чтобы продукты на неделю уложились в сумму, а если не укладываются — берёт продукты подешевле или меняет блюда.'), ('Какие магазины вы сравниваете?', 'Магнит, ВкусВилл, Глобус и METRO с доставкой по Москве и области. Цены обновляются каждое утро.'), ('Учитываются ли дети?', 'Да. Порция ребёнка считается как 0,7 взрослой, а блюда, которые обычно любят дети, отмечены звёздочкой.'), ('Можно ли исключить продукты, которые мы не едим?', 'Да: рыбу, свинину и говядину, грибы, молочное, творог или любой отдельный продукт. Если в блюде есть исключённый продукт, сервис заменит его похожим или подберёт другое блюдо.'), ('Как часто придётся готовить?', 'По умолчанию обеды и ужины готовятся 2 раза в неделю на несколько дней вперёд — готовое хранится в холодильнике не дольше 4 дней. Можно выбрать 3 раза в неделю или почти каждый день.')]


def landing_page(env: dict, error: str = "", email: str = "", session: bool = False) -> bytes:
    """Главная для тех, у кого ещё нет меню: что даёт сервис, как работает и кнопка входа в настройки.
    Никаких «готовых» цифр — их легко принять за свой результат."""
    site = E(env.get("SITE_NAME", "Парампару"))
    cta = ('<a class=btn href="/setup">Подобрать меню</a>' if session else
           '<form method=post action=/start><button>Подобрать меню</button></form>')
    steps = (("Расскажите о семье и бюджете", "Сколько взрослых и детей, сколько готовы тратить в неделю и где удобно покупать."),
             ("Получите меню на неделю", "Завтраки, обеды и ужины с пошаговыми рецептами. Обеды и ужины готовите "
                                        "2 раза в неделю — на несколько дней вперёд."),
             ("Купите по готовому списку", "Список по отделам магазина, с ценами и ссылками. Сравним Магнит, ВкусВилл, "
                                          "Глобус и METRO и покажем, где дешевле."))
    how = "".join(f'<div class=step><span class=num>{i}</span><div><b>{E(t)}</b><div class="muted small">{E(d)}</div></div></div>'
                  for i, (t, d) in enumerate(steps, 1))
    popular = [r for r in planner.RECIPES if "fav" in r["tags"]][:6]
    pop = "".join(f'<a class=meal href="/recipe/{E(r["key"])}">{thumb(r["key"])}<span class=t><h3>{E(r["name"])}</h3>'
                  f'<span class="muted small">{r["minutes"]} мин</span></span></a>' for r in popular)
    faq = "".join(f'<details class=faq><summary>{E(q)}</summary><p class=muted style="margin:0 0 12px">{E(a)}</p></details>'
                  for q, a in LANDING_FAQ)
    login = ("" if session else
             f'<details class=card{" open" if email or error else ""}><summary>Уже есть аккаунт? Войти</summary>'
             + login_form(email, "", "Получить код", True).replace("<div class=card><h2></h2>", "<div>", 1) + '</details>')
    return page(env.get("SITE_NAME", "Парампару"), f"""
<style>.lp .intro,.lp .steps,.lp .tiles,.lp .compare{{display:grid;gap:16px}}
.lp .intro{{align-items:center;padding:18px 0 26px}}
.lp .intro h1{{font-size:clamp(33px,4.3vw,58px);letter-spacing:-.04em;line-height:1.07;margin:0 0 18px}}
.lp em{{font-style:normal;color:var(--acc)}}
.lp .copy{{font-size:18px;max-width:44ch;margin:0 0 22px}}
.lp .sample{{background:#fff;border-radius:24px;padding:10px;box-shadow:0 12px 34px #493c2410}}
.lp .sample img{{width:100%;aspect-ratio:1.85;object-fit:cover;display:block;border-radius:17px}}
.lp .sample h2{{margin:15px 10px 8px;font-size:20px}}
.lp .sample a{{display:grid;grid-template-columns:84px 1fr;padding:9px 10px;border-top:1px solid var(--soft);text-decoration:none;color:var(--ink);font-weight:650}}
.lp .sample span{{font-weight:500;color:var(--muted)}}
.lp a:hover{{text-decoration:underline}}
.lp section{{margin:0 0 clamp(32px,5vw,64px)}}
.lp h2{{font-size:clamp(23px,2.3vw,32px);letter-spacing:-.025em;margin:0 0 18px}}
.lp .step{{display:flex;gap:14px;padding:20px;background:white;border-radius:18px}}
.lp .num{{flex:none;background:var(--tint);color:var(--acc);border-radius:50%;width:32px;height:32px;display:grid;place-items:center;font-weight:800}}
.lp .step .small{{margin-top:6px;font-size:15px}}
.lp .compare{{padding:clamp(20px,3vw,40px);background:var(--tint);border-radius:22px;align-items:center}}
.lp .compare h2{{margin-bottom:10px}}
.lp .stores{{display:grid;grid-template-columns:1fr 1fr;gap:8px}}
.lp .stores b{{padding:16px 2px;text-align:center;background:white;border-radius:14px;font-size:15px}}
.lp .tiles{{margin-bottom:18px}}
.lp .meal{{background:white;border:0;border-radius:18px}}
.lp .faq{{border-top:1px solid var(--line)}}
.lp summary{{font-weight:650;cursor:pointer;padding:16px 0}}
.lp .end{{text-align:center;padding:28px 12px;background:white;border-radius:22px}}
.lp+footer{{border-top:1px solid var(--line);padding:22px 0}}
@media(min-width:1024px){{
.lp .intro,.lp .compare{{grid-template-columns:1.05fr 1fr;gap:5vw}}
.lp .steps,.lp .tiles{{grid-template-columns:repeat(3,1fr)}}
.lp .meal{{display:block;padding:10px}}
.lp .meal .ph{{display:block;width:100%;height:auto;aspect-ratio:1.8}}
.lp .meal .t{{display:block;padding:10px}}
.lp .end form,.lp .end .btn{{max-width:340px;margin:auto}}
body:has(.lp) .dtop{{border-bottom:1px solid var(--line)}}
}}</style>
<div class=lp>
<div class=mob><span class=logo>{LOGO_SVG}{site}</span>
<nav style="display:flex;gap:18px;margin:14px 0"><a href="/recipes">Рецепты</a><a href="/menu">Меню по бюджету</a></nav></div>
<div class=intro><div>
<h1>Меню на неделю для семьи <em>под ваш бюджет</em></h1>
<p class="muted copy">Укажите, на сколько человек готовите и сколько хотите потратить. Мы подберём блюда, рассчитаем порции и соберём список покупок с ценами.</p>
{cta}
<p class="muted small">Бесплатно и без регистрации · около минуты</p>
{err_card(error)}</div>
<div class=sample>
<img src="{img_url('oven_wings')}" alt="Запечённые крылышки с картофелем" fetchpriority="high">
<h2>Пример меню на один день</h2>
<a href="/recipe/syrniki"><span>Завтрак</span>Сырники со сметаной</a>
<a href="/recipe/meatballs_tomato_rice"><span>Обед</span>Куриные тефтели с рисом</a>
<a href="/recipe/oven_wings"><span>Ужин</span>Крылышки с картофелем</a>
</div></div>
<section><h2>Как это работает</h2><div class=steps>{how}</div></section>
<section class=compare><div><h2>Где дешевле купить продукты на неделю?</h2>
Каждое утро обновляем цены в четырёх магазинах Москвы и области. Сравним стоимость всего списка в выбранных магазинах и покажем, где он обойдётся дешевле.
<p><a href="/menu">Посмотреть готовые меню по бюджету →</a></p></div>
<div class=stores><b>Магнит</b><b>ВкусВилл</b><b>Глобус</b><b>METRO</b></div></section>
<section><h2>Что будем готовить</h2><div class=tiles>{pop}</div>
<a class="btn sec" href="/recipes">Все {len(planner.RECIPES)} рецептов</a></section>
<section><h2>Частые вопросы</h2>{faq}</section>
<div class=end><h2>Что приготовить на этой неделе?</h2>{cta}</div>
{login}
</div>
""", "landing", wide=True, meta={
        "title": "Меню на неделю для семьи под бюджет — рецепты и список покупок | Парампару",
        "description": "Бесплатно составим меню на неделю для семьи под ваш бюджет: завтраки, обеды и ужины с рецептами, "
                       "список продуктов и магазин, где он дешевле — Магнит, ВкусВилл, Глобус или METRO.",
        "canonical": "/", "index": not session,
        "jsonld": [{"@context": "https://schema.org", "@type": "WebSite", "name": "Парампару", "url": abs_url("/")},
                   {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
                       {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                       for q, a in LANDING_FAQ]}]})


def code_page(email: str, error: str = "") -> bytes:
    return page("Код из письма", f"""
{back_link("/account", "Назад")}<h1>Введите код</h1>{err_card(error)}
<div class=card><p style="margin-top:0">Отправили код на <b>{E(email)}</b>. Если письма нет — проверьте «Спам».</p>
<form method=post action=/verify><input type=hidden name=email value="{E(email)}">
<input name=code inputmode=numeric autocomplete=one-time-code maxlength=6 required autofocus aria-label="Код из письма"
style="font-size:24px;letter-spacing:.3em;text-align:center;font-weight:700">
<button>Войти</button></form>
<form method=post action=/login><input type=hidden name=email value="{E(email)}"><input type=hidden name=agree value=1>
<button class="link" style="width:100%;margin-top:8px">Отправить код ещё раз</button></form></div>""", "landing")


def privacy_page(env: dict) -> bytes:
    op = E(env.get("OPERATOR_NAME", "Администратор сервиса"))
    contact = E(env.get("OPERATOR_CONTACT", "(адрес не указан)"))
    site = E(env.get("SITE_NAME", "Парампару"))
    return page("Политика конфиденциальности", f"""
{back_link("/", "На главную")}<h1>Политика обработки персональных данных</h1>
<div class=card>
<p style="margin-top:0"><b>Оператор:</b> {op}. Связь по вопросам персональных данных: {contact}.</p>
<p><b>Какие данные обрабатываются.</b> Адрес электронной почты (только если вы входите по почте); настройки, которые вы вводите сами (число
взрослых и детей, бюджет, исключённые продукты, предпочтения по КБЖУ); составленные меню и списки покупок;
загруженные вами фотографии блюд; технические данные — IP-адрес и время запросов (для защиты от злоупотреблений).</p>
<p><b>Зачем.</b> Чтобы вы могли войти в сервис «{site}», подобрать меню и список покупок и сохранить их между визитами.
Почта используется только для отправки кодов входа — без рассылок и без передачи третьим лицам.</p>
<p><b>Где и сколько хранятся.</b> На сервере в России, пока у вас есть аккаунт. Коды входа живут 10 минут,
технические записи — до 2 суток. Удалить аккаунт со всеми данными можно в разделе «Профиль» в любой момент.</p>
<p><b>Без регистрации.</b> Пользоваться сервисом можно без почты: тогда настройки и меню хранятся на сервере
под случайным номером из служебной cookie и удаляются через 30 дней после последнего визита.</p>
<p><b>Cookie.</b> Используются только служебные cookie: для входа и для меню без регистрации. Аналитики и рекламы нет.</p>
<p><b>Изображения блюд</b> — фотографии из Wikimedia Commons по свободным лицензиям (автор и лицензия указаны на странице
рецепта) или иллюстрации, сгенерированные нейросетью (помечены).</p>
<p style="margin-bottom:0">Ставя отметку при входе, вы даёте согласие на обработку этих данных для перечисленных целей. Согласие можно
отозвать, удалив аккаунт или написав оператору.</p></div>""", "privacy",
                {"canonical": "/privacy", "index": True,
                 "description": "Какие данные обрабатывает сервис Парампару, зачем и как их удалить."})


def settings_card(st: dict) -> str:
    c = cfg_of(st)
    bw, _ = week_budget(c)
    shops = ", ".join(planner.STORE_NAMES[s] for s in (c.get("stores") or planner.STORES))
    return ('<div class="card" style="padding:4px 16px"><h2 style="margin:12px 0 0">Настройки меню</h2>'
            f'<a class=setrow href="/setup?step=1"><span>Семья и дни<br><span class="muted small">{E(family_label(c))} · '
            f'{plural(int(c["days"]), "день", "дня", "дней")}</span></span></a>'
            f'<a class=setrow href="/setup?step=2"><span>Бюджет и магазины<br><span class="muted small">{planner.rub(bw)} в неделю · '
            f'{E(shops)}</span></span></a>'
            f'<a class=setrow href="/setup?step=3"><span>Пожелания<br><span class="muted small">'
            f'{ {2: "готовим 2 раза в неделю", 3: "готовим 3 раза в неделю"}.get(int(c.get("cooks") or 0), "готовим почти каждый день")} · '
            f'{plural(len(c["excluded_ings"]), "продукт исключён", "продукта исключено", "продуктов исключено")}</span></span></a></div>')


def delete_card(guest: bool) -> str:
    return (f'<details class=card><summary class=danger>{"Удалить мои данные" if guest else "Удалить аккаунт"}</summary>'
            f'<p class="muted small">{"Удалятся настройки и меню из этого браузера." if guest else "Удалятся почта, настройки, меню и ваши фото. Отменить нельзя."}</p>'
            f'<form method=post action=/account/delete>{hidden_t()}'
            f'<label class=chk><input type=checkbox name=sure value=1 required><span>Да, удалить {"" if guest else "всё"}</span></label>'
            f'<button class="sec danger">Удалить</button></form></details>')


def guest_page(env: dict) -> bytes:
    st = _req.st or {}
    return page("Профиль", f"""
<h1>Профиль</h1>
<div class="card guest"><b>Вы без входа</b><p class="muted small" style="margin:4px 0 0">Меню хранится в этом браузере
30 дней. Сохраните его по почте — оно откроется на любом устройстве, а всё подобранное перейдёт в аккаунт.</p></div>
{login_form(title="Сохранить меню по почте", button="Получить код")}
{settings_card(st)}
<div class="card" style="padding:4px 16px"><a class=setrow href="/privacy">Политика конфиденциальности</a></div>
{delete_card(True)}""", "account")


def account_page(env: dict, user: dict) -> bytes:
    st = _req.st or {}
    adm = ""
    if is_admin(env, user):
        s = users.stats()
        adm = (f'<div class=card><h2>Сервис</h2><div class="muted small">Пользователей: {s["users"]} · заходили за неделю: '
               f'{s["active_7d"]} · новых за неделю: {s["new_7d"]} · гостей за неделю: {s["guests_7d"]} · цены собраны: '
               f'{E(collected_label())}</div><a class="btn sec" href="/admin/photos">Выбрать фото блюд</a></div>')
    return page("Профиль", f"""
<h1>Профиль</h1>
<div class=card><div class=row><div><div class="muted small">Вы вошли как</div><b>{E(user["email"])}</b></div>
<form method=post action=/logout>{hidden_t()}<button class="sec sm">Выйти</button></form></div></div>
{settings_card(st)}{adm}
<div class="card" style="padding:4px 16px"><a class=setrow href="/privacy">Политика конфиденциальности</a></div>
{delete_card(False)}""", "account")


def is_admin(env: dict, user: dict | None) -> bool:
    admins = {e.strip().lower() for e in env.get("ADMIN_EMAILS", "").split(",") if e.strip()}
    return bool(user) and user.get("email") in admins


def small_thumb(url: str) -> str:
    """Миниатюра Wikimedia шириной 200px вместо 800px — для сетки у администратора."""
    return re.sub(r"/(\d+)px-", "/200px-", url or "")


def admin_photos_page(env: dict, page_no: int = 0, only_missing: bool = False) -> bytes:
    tok = csrf_token(env)
    credits = photos.load_credits()
    recs = [r for r in planner.RECIPES if not only_missing or photos.default_idx(r["key"]) is None]
    per = 8
    pages = max(1, -(-len(recs) // per))
    page_no = max(0, min(page_no, pages - 1))
    rows = []
    for r in recs[page_no * per:(page_no + 1) * per]:
        k = r["key"]
        cur = photos.default_idx(k)
        cands = (credits.get(k) or {}).get("cands", [])
        cells = []
        for i, c in enumerate(cands):
            on = " style='outline:3px solid var(--acc)'" if i == cur else ""
            cells.append(f'<form method=post action=/admin/photos/set class=pick>'
                         f'<input type=hidden name=t value="{tok}"><input type=hidden name=key value="{E(k)}">'
                         f'<input type=hidden name=idx value="{i}"><input type=hidden name=p value="{page_no}">'
                         f'<input type=hidden name=m value="{int(only_missing)}">'
                         f'<button title="{E(c["title"])}"{on}><img src="{E(f"/autophoto/{k}/{i}" if c.get("local") else small_thumb(c["thumb"]))}" alt="" loading=lazy>'
                         f'</button></form>')
        rows.append(f'<div class=card id="d-{E(k)}"><div class=row><h3>{E(r["name"])}</h3>'
                    f'<span class="muted small">{"выбран №" + str(cur + 1) if cur is not None else "нет фото"}</span></div>'
                    f'<div class=picks>{"".join(cells) or "<span class=muted>Кандидатов нет</span>"}</div>'
                    f'<form method=post action=/admin/photos/refresh><input type=hidden name=t value="{tok}">'
                    f'<input type=hidden name=key value="{E(k)}"><input type=hidden name=p value="{page_no}">'
                    f'<input type=hidden name=m value="{int(only_missing)}">'
                    f'<button class="sec sm">Искать заново</button></form></div>')
    nav = "".join(f'<a href="/admin/photos?p={i}{"&m=1" if only_missing else ""}" '
                  f'style="display:inline-block;padding:10px 12px;{"font-weight:800" if i == page_no else ""}">{i + 1}</a>'
                  for i in range(pages))
    head = (f'{back_link("/account", "Профиль")}<h1>Фото блюд</h1>'
            f'<p class=muted>Нажмите на снимок, чтобы он стал фото блюда для всех пользователей. '
            f'{"<a href=/admin/photos>Все блюда</a>" if only_missing else "<a href=/admin/photos?m=1>Только без фото</a>"}</p>'
            f'<div style="margin-bottom:10px">{nav}</div>')
    css = ("<style>.picks{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}.pick{margin:0}"
           ".pick button{width:120px;height:80px;min-height:0;padding:0;margin:0;border-radius:10px;overflow:hidden;background:#eee;line-height:0}"
           ".pick img{width:100%;height:100%;object-fit:cover}</style>")
    return page("Фото блюд", css + head + "".join(rows) + f'<div>{nav}</div>', "admin")


# ------------------------------------------------------------------ фото товаров (кэш с сайтов магазинов)
PIMG_DIR = BASE / "cache" / "pimg"
PIMG_SEM = threading.BoundedSemaphore(4)
PIMG_MAX = 2 * 1024 * 1024
PIMG_STUB = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"><rect width="48" height="48" rx="10" fill="#EFEBE1"/>'
             '<path d="M15 19h18l-2 15a2 2 0 0 1-2 1.7H19a2 2 0 0 1-2-1.7z M20 19a4 4 0 0 1 8 0" fill="none" '
             'stroke="#A9AEA6" stroke-width="2" stroke-linejoin="round"/></svg>').encode()


def product_image(store: str, sku: str) -> tuple[bytes, str] | None:
    """Картинка товара из последнего сбора: качаем один раз с сайта магазина и храним у себя.
    Адрес берётся только из базы цен (его нашёл сборщик), не из запроса — чужие адреса не открываем."""
    if store not in planner.STORES or not sku or len(sku) > 200:
        return None
    name = hashlib.sha1(f"{store}/{sku}".encode()).hexdigest()
    f, miss = PIMG_DIR / f"{name}.img", PIMG_DIR / f"{name}.miss"
    if f.exists():
        data = f.read_bytes()
        return data, photos.sniff(data) or "image/jpeg"
    if miss.exists() and miss.stat().st_mtime > datetime.now().timestamp() - 86400:
        return None
    con = planner.sqlite3.connect(planner.DB_PATH)
    try:
        row = con.execute("SELECT img FROM offers WHERE store=? AND sku=? AND img LIKE 'https://%' "
                          "ORDER BY run_id DESC LIMIT 1", (store, sku)).fetchone()
    except planner.sqlite3.OperationalError:          # база ещё без колонки img
        row = None
    finally:
        con.close()
    PIMG_DIR.mkdir(parents=True, exist_ok=True)
    if not row:
        miss.touch()
        return None
    if not PIMG_SEM.acquire(timeout=10):
        return None
    try:
        import httpx
        import collector
        with httpx.Client(headers={"User-Agent": collector.UA}, follow_redirects=True, timeout=8) as cl:
            with cl.stream("GET", row[0]) as r:
                r.raise_for_status()
                data = b""
                for chunk in r.iter_bytes():
                    data += chunk
                    if len(data) > PIMG_MAX:
                        raise ValueError("слишком большой файл")
        ctype = photos.sniff(data)
        if not ctype:
            raise ValueError("не картинка")
        f.write_bytes(data)
        return data, ctype
    except Exception as e:  # noqa: BLE001
        log.info("pimg %s/%s: %s", store, sku, e)
        miss.touch()
        return None
    finally:
        PIMG_SEM.release()


# ------------------------------------------------------------------ HTTP
PUBLIC_GET = ("/", "/privacy")
PAGE_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")


class Handler(BaseHTTPRequestHandler):
    env: dict = {}
    server_version = "menu"
    sys_version = ""

    def log_message(self, fmt, *args):
        log.info("%s %s", self.ip(), fmt % args)

    # --- запрос
    def ip(self) -> str:
        peer = self.client_address[0]
        fwd = self.headers.get("X-Forwarded-For", "")
        if peer in ("127.0.0.1", "::1") and fwd:
            return fwd.split(",")[-1].strip()[:45]          # последний адрес добавил наш nginx
        return peer

    def cookie(self, name: str) -> str | None:
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:  # noqa: BLE001
            return None
        return c[name].value if name in c else None

    def https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "") == "https" or self.env.get("WEB_SECURE") == "1"

    def begin(self) -> dict | None:
        """Найти пользователя по cookie и подготовить контекст запроса."""
        _req.uid = _req.st = None
        _req.csrf = ""
        _req.guest = False
        tok = self.cookie("sid")
        user = users.session_user(self.env, tok)
        if not user:
            gtok = self.cookie("gid")
            gid = users.guest_id(self.env, gtok)
            if gid:
                user = {"id": gid, "email": None, "guest": True}
                tok = "g" + gtok
        if user:
            _req.uid = user["id"]
            _req.guest = bool(user.get("guest"))
            _req.csrf = users.csrf(self.env, tok)
            _req.st = users.load_state(user["id"])
        self.token = tok
        return user

    def same_origin(self) -> bool:
        origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
        hosts = {self.headers.get("X-Forwarded-Host") or "", self.headers.get("Host") or "",
                 self.env.get("SITE_HOST", "")} - {""}
        return not origin or origin.split("://", 1)[-1].split("/", 1)[0] in hosts

    # --- ответы
    def head_common(self):
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if self.https():
            self.send_header("Strict-Transport-Security", "max-age=31536000")

    def send(self, body: bytes, code: int = 200, cookie: str | None = None, csp: str = PAGE_CSP):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.head_common()
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, body: bytes, ctype: str, cache: bool = False):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "private, max-age=86400" if cache else "no-store")
        if ctype == "image/svg+xml":
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
        self.head_common()
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, to: str, cookie: str | list | None = None):
        self.send_response(303)
        self.send_header("Location", to)
        for c in ([cookie] if isinstance(cookie, str) else cookie or []):
            self.send_header("Set-Cookie", c)
        self.head_common()
        self.end_headers()

    def session_cookie(self, token: str, max_age: int, name: str = "sid") -> str:
        return (f"{name}={token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax"
                + ("; Secure" if self.https() else ""))

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    # --- GET
    def www_redirect(self) -> bool:
        """www.parampa.ru → parampa.ru навсегда (301): один адрес сайта для поисковиков, без дублей."""
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip().lower()
        if not host.startswith("www."):
            return False
        self.send_response(301)
        self.send_header("Location", SEO["site"] + self.path)
        self.send_header("Content-Length", "0")
        self.head_common()
        self.end_headers()
        return True

    def do_GET(self):
        if self.www_redirect():
            return
        path = self.path.split("?")[0]
        if path.startswith("/art/") and path.endswith(".svg"):
            key = path[5:-4]
            if key in planner.REC:
                return self.send_bytes(dish_art.dish_svg(planner.REC[key]).encode(), "image/svg+xml", cache=True)
        if path.startswith("/autophoto/"):
            key, _, idx = path[11:].partition("/")
            if key in planner.REC and idx.isdigit():
                f = photos.file_of(key, int(idx))
                if f.exists():
                    data = f.read_bytes()
                    return self.send_bytes(data, photos.sniff(data) or "image/jpeg", cache=True)
            return self.send(b"not found", 404)
        if path in ICONS_STATIC:
            body, ctype = ICONS_STATIC[path]
            return self.send_bytes(body, ctype, cache=True)
        if path == "/privacy":
            self.begin()
            return self.send(privacy_page(self.env))
        if path == "/robots.txt":
            return self.send_bytes(ROBOTS.format(site=SEO["site"]).encode(), "text/plain; charset=utf-8", cache=True)
        if path == "/sitemap.xml":
            return self.send_bytes(sitemap(), "application/xml; charset=utf-8", cache=True)
        user = self.begin()
        if path == "/recipes":
            return self.send(recipes_page())
        if path.startswith("/recipes/"):
            body = collection_page(path[9:])
            return self.send(body) if body else self.send(b"not found", 404)
        if path == "/menu":
            return self.send(menus_index_page())
        if path.startswith("/menu/"):
            body = budget_menu_page(path[6:])
            return self.send(body) if body else self.send(b"not found", 404)
        if path.startswith("/m/"):
            data = users.get_share(path[3:])
            if not data:
                return self.send(b"not found", 404)
            return self.send(shared_menu_page(path[3:], data, "new=1" in self.path.partition("?")[2]))
        if not user:
            if path == "/":
                return self.send(landing_page(self.env))
            if path.startswith("/recipe/") and path[8:] in planner.REC:
                return self.send(recipe_page(path[8:], {}, self.env))
            if path.startswith("/recipe/"):
                return self.send(b"not found", 404)
            return self.redirect("/")
        uid, st = user["id"], _req.st
        q = parse_qs(self.path.partition("?")[2])
        qint = lambda k, d: int(q[k][0]) if q.get(k, [""])[0].isdigit() else d
        if path == "/setup":
            return self.send(setup_page(st, self.env, n=qint("step", 1)))
        if path == "/account":
            return self.send(guest_page(self.env) if user.get("guest") else account_page(self.env, user))
        if path == "/admin/photos" and is_admin(self.env, user):
            return self.send(admin_photos_page(self.env, qint("p", 0), q.get("m", [""])[0] == "1"),
                             csp=PAGE_CSP.replace("img-src 'self' data:", "img-src 'self' data: https://upload.wikimedia.org"))
        if path.startswith("/recipe/"):
            key = path[len("/recipe/"):]
            if key in planner.REC:
                return self.send(recipe_page(key, st, self.env, meals=qint("x", 0)))
        if path.startswith("/pimg/"):
            store, _, sku = path[6:].partition("/")
            got = product_image(unquote(store), unquote(sku))
            if got:
                return self.send_bytes(got[0], got[1], cache=True)
            return self.send_bytes(PIMG_STUB, "image/svg+xml", cache=True)
        if path.startswith("/photo/"):
            key = path[7:]
            f, ctype = photo_of(key) if key in planner.REC else (None, None)
            if f:
                return self.send_bytes(f.read_bytes(), ctype, cache=True)
        if path in ("/", "/dishes", "/list") or path.startswith(("/swap/", "/item/")):
            if not st.get("plan"):
                if path == "/":        # меню ещё нет — главная с объяснением и кнопкой, а не сразу анкета
                    return self.send(landing_page(self.env, session=True))
                return self.redirect("/setup")
            if path == "/":
                return self.send(menu_page(st, self.env, day=qint("d", None)))
            if path == "/dishes":
                return self.send(dishes_page(st, self.env, q.get("kind", ["main"])[0]))
            if path == "/list":
                return self.send(list_page(st, self.env))
            key = path[6:]
            if path.startswith("/swap/") and key in planner.REC:
                return self.send(swap_page(st, self.env, key, q.get("f", ["similar"])[0]))
            if path.startswith("/item/") and key in planner.ING:
                return self.send(item_page(st, self.env, key))
        self.send(b"not found", 404)

    # --- POST
    def do_POST(self):
        if self.www_redirect():
            return
        if not self.same_origin():
            return self.send(b"bad origin", 403)
        n = int(self.headers.get("Content-Length", 0) or 0)
        path = self.path.split("?")[0]
        if path == "/start":
            form = parse_qs(self.rfile.read(min(n, 2_000)).decode(errors="ignore"))
            src = seo_menus.load()["menus"].get(form.get("from", [""])[0])
            user = self.begin()
            cookie = None
            if not user:
                try:
                    gid, gtok = users.create_guest(self.env, self.ip())
                except users.AuthError as e:
                    return self.send(landing_page(self.env, str(e)))
                cookie = self.session_cookie(gtok, users.GUEST_TTL, "gid")
                user = {"id": gid}
            if not src:
                return self.redirect("/setup", cookie=cookie)
            with user_lock(user["id"]):            # «Взять это меню»: готовое меню становится своим
                st = users.load_state(user["id"])
                c = src["cfg"]
                st["cfg"] = {**st.get("cfg", {}), **{k: c[k] for k in ("adults", "kids", "days", "start_day", "lunch",
                                                                         "budget", "reserve", "tier", "cooks")},
                             "budget_week": c["budget"], "reserve_week": 0}
                st["plan"] = {**src["plan"], "created": now_msk().strftime("%d.%m %H:%M"), "tier": c["tier"]}
                users.save_state(user["id"], st)
            return self.redirect("/", cookie=cookie)
        if path in ("/login", "/verify"):
            form = parse_qs(self.rfile.read(min(n, 10_000)).decode(errors="ignore"))
            get = lambda k: form.get(k, [""])[0]
            email = get("email").strip()[:254]
            try:
                if path == "/login":
                    if get("agree") != "1":
                        raise users.AuthError("Нужно согласие на обработку персональных данных.")
                    email = users.request_code(self.env, email, self.ip())
                    return self.send(code_page(email))
                uid, token = users.verify_code(self.env, email, get("code"), self.ip())
                migrate_old_state(self.env, uid, users.normalize_email(email))
                cookies = [self.session_cookie(token, users.SESSION_TTL)]
                gid = users.guest_id(self.env, self.cookie("gid"))
                if gid:
                    users.adopt_guest(gid, uid)                    # меню гостя переходит в аккаунт
                    cookies.append(self.session_cookie("", 0, "gid"))
                return self.redirect("/", cookie=cookies)
            except users.AuthError as e:
                if path == "/verify" and not isinstance(e, users.RateLimited) and "Неверный" in str(e):
                    return self.send(code_page(email, str(e)))
                return self.send(landing_page(self.env, str(e), email))
        user = self.begin()
        if not user:
            return self.redirect("/")
        uid = user["id"]
        if path.startswith("/photo/") and not path.endswith(("/delete", "/next")):
            if user.get("guest"):
                self.rfile.read(min(n, 9 * 1024 * 1024))
                return self.send(recipe_page(path[7:], _req.st, self.env, "Чтобы загружать свои фото, войдите по почте "
                                             "(раздел «Профиль»).") if path[7:] in planner.REC else b"not found")
            return self.upload_photo(path[7:], n)
        form = parse_qs(self.rfile.read(min(n, 100_000)).decode(errors="ignore"), keep_blank_values=True)
        if not hmac.compare_digest(form.get("t", [""])[0], _req.csrf):
            return self.send(b"bad token", 403)
        get = lambda k, d="": form.get(k, [d])[0]
        if path == "/logout":
            users.logout(self.env, self.token)
            return self.redirect("/", cookie=self.session_cookie("", 0))
        if path == "/account/delete" and user.get("guest"):
            if get("sure") == "1":
                users.delete_guest(uid)
                return self.redirect("/", cookie=self.session_cookie("", 0, "gid"))
            return self.redirect("/account")
        if path == "/account/delete":
            if get("sure") == "1":
                users.logout(self.env, self.token)
                users.delete_user(uid)
                d = PHOTOS / f"u{uid}"
                if d.exists():
                    for f in d.iterdir():
                        f.unlink()
                    d.rmdir()
                return self.redirect("/", cookie=self.session_cookie("", 0))
            return self.redirect("/account")
        if path in ("/admin/photos/set", "/admin/photos/refresh"):
            if not is_admin(self.env, user):
                return self.send(b"forbidden", 403)
            key = get("key")
            back = f"/admin/photos?p={get('p', '0')}" + ("&m=1" if get("m") == "1" else "") + f"#d-{key}"
            if key in planner.REC:
                try:
                    if path.endswith("/set") and get("idx").isdigit():
                        photos.set_default(key, int(get("idx")))
                    elif path.endswith("/refresh"):
                        photos.refresh_candidates(key)
                except Exception as e:  # noqa: BLE001
                    log.warning("admin photo %s: %s", key, e)
            return self.redirect(back)
        with user_lock(uid):
            st = users.load_state(uid)
            _req.st = st
            c = st.setdefault("cfg", {})
            error, back = "", "/"
            try:
                if path == "/setup":
                    n = int(get("step", "1")) if get("step", "1") in ("1", "2", "3") else 1
                    back = f"/setup?step={n}"
                    num = lambda k, lo, hi, d: max(lo, min(hi, int(get(k).strip()) if get(k).strip().isdigit() else d))
                    cur = cfg_of(st)
                    if n == 1:
                        bw, rw = week_budget(cur)
                        c.update(adults=num("adults", 1, 6, 2), kids=num("kids", 0, 6, 2), days=num("days", 1, 7, 7),
                                 start_day=num("start_day", 0, 6, 0), budget_week=bw, reserve_week=rw)
                        c["lunch"] = get("lunch") if get("lunch") in ("weekend", "always", "never") else "weekend"
                        c.update(budget=round(bw * c["days"] / 7), reserve=round(rw * c["days"] / 7))
                    elif n == 2:
                        bw, rw = num("budget_week", 0, 300000, 0), num("reserve_week", 0, 300000, 0)
                        if not (1000 <= bw and rw < bw):
                            raise planner.PlanError("Бюджет — от 1 000 ₽ в неделю, сладости и напитки — меньше бюджета.")
                        shops = [sk for sk in planner.STORES if sk in form.get("store", [])]
                        if not shops:
                            raise planner.PlanError("Отметьте хотя бы один магазин.")
                        c.update(budget_week=bw, reserve_week=rw)
                        days = int(cur["days"])
                        c.update(budget=round(bw * days / 7), reserve=round(rw * days / 7))
                        c["stores"] = [] if len(shops) == len(planner.STORES) else shops
                        c["tier"] = get("tier") if get("tier") in ("mix", "std", "econ") else "mix"
                    elif not get("skip"):
                        c.update(variety_breakfast=num("vb", 1, 7, 3))
                        c["cooks"] = int(get("cooks")) if get("cooks") in ("0", "2", "3") else 2
                        if c["cooks"] == 0:
                            c["variety_main"] = cur.get("variety_main") or 4
                        c["balance"] = get("balance") if get("balance") in planner.BALANCE else "none"
                        excl = {k for k in form.get("excl", []) if k in planner.ING}
                        for g in form.get("xg", []):
                            excl |= set(EXCL_GROUPS.get(g, ("", []))[1])
                        c["excluded_ings"] = sorted(excl)
                    c["must"], c["only_selected"] = [], False
                    if n == 3 or get("go"):
                        generate(st)
                        back = "/"
                    else:
                        back = f"/setup?step={n + 1}"
                elif path == "/new":
                    back = "/dishes" + ("?kind=breakfast" if get("kind") == "breakfast" else "")
                    cur = sorted({k for _, _, k in (st.get("plan") or {}).get("slots", [])})
                    generate(st, avoid=cur)
                elif path == "/swap":
                    old, new = get("old"), get("new")
                    if old in planner.REC:
                        back = "/dishes" + ("?kind=breakfast" if planner.REC[old]["meal"] == "breakfast" else "")
                    if st.get("plan") and new in planner.REC and old in planner.REC:
                        st["plan"] = planner.swap_dish(st["plan"], old, new, cfg_of(st))
                elif path.startswith("/photo/") and path.endswith("/next"):
                    key = path[7:-5]
                    back = f"/recipe/{key}"
                    if key in planner.REC:
                        users.limit("photo_user", str(uid))
                        cur = auto_idx(key)
                        try:
                            idx = photos.fetch(key, start=0 if cur is None else cur + 1)
                        except Exception as e:  # noqa: BLE001
                            log.warning("photo fetch %s: %s", key, e)
                            idx = None
                        if idx is None:
                            raise planner.PlanError("Не удалось найти или скачать фото "
                                                    "(нет связи с Wikimedia Commons или подходящих снимков).")
                        st.setdefault("photo_idx", {})[key] = idx
                elif path.startswith("/photo/") and path.endswith("/delete"):
                    key = path[7:-7]
                    back = f"/recipe/{key}"
                    if key in planner.REC:
                        for e in PHOTO_TYPES:
                            (user_photo_dir() / f"{key}.{e}").unlink(missing_ok=True)
                elif path == "/share":
                    if not st.get("plan"):
                        raise planner.PlanError("Сначала подберите меню.")
                    sh = st.get("share") or {}
                    if sh.get("created") != st["plan"].get("created") or not users.get_share(sh.get("token", "")):
                        sh = {"created": st["plan"].get("created"), "token": users.create_share(uid, share_snapshot(st))}
                        st["share"] = sh
                    back = f'/m/{sh["token"]}?new=1'
                elif path == "/store":
                    back = "/list"
                    if st.get("plan"):
                        st["plan"] = planner.switch_store(st["plan"], get("store"), cfg_of(st))
                elif path == "/pin":
                    store, key, sku = get("store"), get("key"), get("sku")[:200]
                    back = f"/list#i-{key}"
                    if store in planner.STORES and key in planner.ING:
                        pins = c.setdefault("pins", {}).setdefault(store, {})
                        if sku == "auto":
                            pins.pop(key, None)
                        else:
                            pins[key] = sku
                        if st.get("plan"):
                            st["plan"] = planner.rebasket(st["plan"], cfg_of(st))
                else:
                    return self.send(b"not found", 404)
            except (planner.PlanError, users.AuthError) as e:
                error = str(e)
            except Exception as e:  # noqa: BLE001
                log.exception("request failed")
                error = "Что-то пошло не так. Попробуйте ещё раз."
            users.save_state(uid, st)
        if error:
            if back.startswith("/setup"):
                return self.send(setup_page(st, self.env, error, n=int(back[-1])))
            if back.startswith("/recipe/"):
                return self.send(recipe_page(back[8:], st, self.env, error))
            if back.startswith("/dishes"):
                return self.send(dishes_page(st, self.env, "breakfast" if "breakfast" in back else "main", error))
            if back.startswith("/list"):
                return self.send(list_page(st, self.env, error))
            return self.send(menu_page(st, self.env, error))
        self.redirect(back)

    def upload_photo(self, key: str, n: int):
        ctype = self.headers.get("Content-Type", "")
        if key not in planner.REC:
            return self.send(b"not found", 404)
        st = _req.st
        if n > 8 * 1024 * 1024 + 4096:
            return self.send(recipe_page(key, st, self.env, "Файл больше 8 МБ."))
        raw = self.rfile.read(n)
        msg = BytesParser(policy=email_default).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
        fields = {}
        if msg.is_multipart():
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if name:
                    fields[name] = part.get_payload(decode=True) or b""
        if not hmac.compare_digest(fields.get("t", b"").decode(errors="ignore"), _req.csrf):
            return self.send(b"bad token", 403)
        try:
            users.limit("photo_user", str(_req.uid))
        except users.RateLimited as e:
            return self.send(recipe_page(key, st, self.env, str(e)))
        data = fields.get("photo", b"")
        ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(photos.sniff(data))
        if not ext:
            return self.send(recipe_page(key, st, self.env, "Нужен файл JPG, PNG или WEBP."))
        d = user_photo_dir()
        d.mkdir(parents=True, exist_ok=True)
        for e in PHOTO_TYPES:
            (d / f"{key}.{e}").unlink(missing_ok=True)
        (d / f"{key}.{ext}").write_bytes(data)
        self.redirect(f"/recipe/{key}")


def main():
    env = ensure_secret(read_env())
    Handler.env = env
    SEO.update(site="https://" + (env.get("SITE_HOST") or "parampa.ru"),
               yandex=env.get("YANDEX_VERIFICATION", ""), google=env.get("GOOGLE_VERIFICATION", ""))
    port = int(env.get("WEB_PORT", 8080))
    host = env.get("WEB_HOST", "127.0.0.1")
    users.db()
    threading.Thread(target=seo_refresher, daemon=True, name="seo-menus").start()
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    log.info("Сервис запущен на %s:%s", host, port)
    if not env.get("SMTP_HOST"):
        log.warning("SMTP не настроен — коды входа не будут отправляться (см. README)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
