#!/usr/bin/env python3
"""
Telegram-бот «Меню под бюджет».

Команды:
  /menu            — меню на неделю + кнопки «Другой вариант» и «Список покупок»
  /list            — список покупок к последнему меню
  /budget 8500     — бюджет на неделю, ₽ (вместе со сладостями и напитками)
  /reserve 1500    — сколько из бюджета отложить на сладости и напитки
  /tier эконом | стандарт
  /lunch выходные | всегда | никогда — когда обедаете дома
  /ban <слово>     — не предлагать блюда с этим словом в названии; /unban <слово>; /bans — список
  /settings        — текущие настройки
  /prices          — когда последний раз собирались цены

Токен и id владельца — в файле .env рядом со скриптом:
  BOT_TOKEN=123:ABC
  OWNER_ID=   (можно оставить пустым: первый, кто напишет /start, станет владельцем)
Бот отвечает только владельцу и тем, кого он добавит через ALLOWED_IDS=1,2,3 в .env.
"""
import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

import planner

BASE = Path(__file__).resolve().parent
ENV = BASE / ".env"
STATE = BASE / "bot_state.json"
logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")


# ------------------------------------------------------------- настройки
def read_env() -> dict:
    env = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"owner": None, "cfg": {}, "last": None}


def save_state(st: dict) -> None:
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


ENVV = read_env()
state = load_state()
if ENVV.get("OWNER_ID"):
    state["owner"] = int(ENVV["OWNER_ID"])
ALLOWED = {int(x) for x in ENVV.get("ALLOWED_IDS", "").split(",") if x.strip().isdigit()}


def cfg() -> dict:
    return {**planner.DEFAULTS, **state.get("cfg", {})}


def allowed(update: Update) -> bool:
    uid = update.effective_user.id if update.effective_user else None
    return uid is not None and (uid == state.get("owner") or uid in ALLOWED)


# ------------------------------------------------------------- вывод
KB = InlineKeyboardMarkup([[InlineKeyboardButton("Другой вариант", callback_data="again"),
                            InlineKeyboardButton("Список покупок", callback_data="list")]])


async def send_long(update: Update, text: str, markup=None) -> None:
    """Telegram ограничивает сообщение 4096 символами — режем по строкам."""
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 3900:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    msg = update.effective_message
    for i, ch in enumerate(chunks):
        await msg.reply_text(ch, parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                             reply_markup=markup if i == len(chunks) - 1 else None)


def prices_age_warning() -> str:
    ts = planner.last_collected()
    if not ts:
        return "Цен ещё нет — запустите collector.py на сервере."
    age = (datetime.now() - datetime.fromisoformat(ts)).days
    return f"\n⚠️ Цены собраны {age} дн. назад — проверьте cron сборщика." if age >= 2 else ""


async def build_and_send(update: Update, seed_shift: int = 0) -> None:
    c = cfg()
    c["seed"] = (state.get("seed", 0) + seed_shift)
    state["seed"] = c["seed"]
    await update.effective_message.reply_text("Подбираю меню по свежим ценам…")
    try:
        plan = await asyncio.to_thread(planner.make_plan, c)
    except Exception as e:  # noqa: BLE001
        log.exception("plan failed")
        await update.effective_message.reply_text(f"Не получилось составить меню: {e}")
        return
    state["last"] = {"menu": planner.format_menu(plan, c, html=True),
                     "list": planner.format_list(plan, html=True),
                     "at": datetime.now().isoformat(timespec="minutes")}
    save_state(state)
    await send_long(update, state["last"]["menu"] + prices_age_warning(), KB)


# ------------------------------------------------------------- команды
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id
    if state.get("owner") is None:
        state["owner"] = uid
        save_state(state)
        log.info("owner set to %s", uid)
    if not allowed(update):
        await update.message.reply_text("Это личный бот.")
        return
    await update.message.reply_text(
        "Привет! Я собираю меню на неделю под ваш бюджет по ценам Магнита и ВкусВилла рядом с домом.\n\n"
        "/menu — составить меню\n/list — список покупок\n/settings — настройки\n"
        "/budget 8500 · /reserve 1500 · /tier стандарт|эконом · /lunch выходные|всегда|никогда\n"
        "/ban слово · /unban слово · /prices")


async def menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if allowed(update):
        await build_and_send(update, seed_shift=1)


async def shopping_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    if not state.get("last"):
        await update.effective_message.reply_text("Сначала составьте меню: /menu")
        return
    await send_long(update, state["last"]["list"])


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not allowed(update):
        return
    if q.data == "again":
        await build_and_send(update, seed_shift=1)
    elif q.data == "list":
        await shopping_list(update, ctx)


def set_cfg(key, value) -> None:
    state.setdefault("cfg", {})[key] = value
    save_state(state)


async def budget(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    try:
        v = int(ctx.args[0])
        assert 1000 <= v <= 100000
    except (IndexError, ValueError, AssertionError):
        await update.message.reply_text("Например: /budget 8500")
        return
    set_cfg("budget", v)
    await update.message.reply_text(f"Бюджет: {planner.rub(v)} в неделю. /menu — пересчитать.")


async def reserve(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    try:
        v = int(ctx.args[0])
        assert 0 <= v < cfg()["budget"]
    except (IndexError, ValueError, AssertionError):
        await update.message.reply_text("Например: /reserve 1500 (меньше общего бюджета)")
        return
    set_cfg("reserve", v)
    await update.message.reply_text(f"На сладости и напитки: {planner.rub(v)}. /menu — пересчитать.")


async def tier(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    arg = (ctx.args[0].lower() if ctx.args else "")
    v = {"эконом": "econ", "econ": "econ", "стандарт": "std", "std": "std", "умный": "mix", "mix": "mix"}.get(arg)
    if not v:
        await update.message.reply_text("/tier эконом — самые дешёвые товары (собственные марки)\n"
                                        "/tier стандарт — обычные марки")
        return
    set_cfg("tier", v)
    await update.message.reply_text(f"Цены: {arg}. /menu — пересчитать.")


async def lunch(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    opts = {"выходные": [5, 6], "всегда": list(range(7)), "никогда": []}
    arg = ctx.args[0].lower() if ctx.args else ""
    if arg not in opts:
        await update.message.reply_text("/lunch выходные | всегда | никогда")
        return
    set_cfg("lunch_days", opts[arg])
    await update.message.reply_text(f"Обед дома: {arg}. /menu — пересчитать.")


async def ban(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    word = " ".join(ctx.args).lower().strip()
    hits = [r["key"] for r in planner.RECIPES if word and word in r["name"].lower()]
    if not hits:
        await update.message.reply_text("Не нашёл блюд с таким словом. Пример: /ban минтай")
        return
    banned = sorted(set(cfg()["banned"]) | set(hits))
    set_cfg("banned", banned)
    names = ", ".join(planner.REC[k]["name"] for k in hits)
    await update.message.reply_text(f"Больше не предлагаю: {names}")


async def unban(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    word = " ".join(ctx.args).lower().strip()
    banned = [k for k in cfg()["banned"] if not (word and word in planner.REC[k]["name"].lower())]
    set_cfg("banned", banned)
    await update.message.reply_text("Готово. /bans — список исключённых.")


async def bans(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    b = cfg()["banned"]
    await update.message.reply_text("Исключены: " + (", ".join(planner.REC[k]["name"] for k in b) if b else "ничего"))


async def settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    c = cfg()
    lunch_txt = {(5, 6): "выходные", tuple(range(7)): "всегда", (): "никогда"}.get(tuple(c["lunch_days"]), "особый")
    await update.message.reply_text(
        f"Бюджет: {planner.rub(c['budget'])} в неделю\n"
        f"Из них на сладости и напитки: {planner.rub(c['reserve'])}\n"
        f"Цены: {planner.TIER_NAMES[c['tier']]}\n"
        f"Завтрак и ужин — каждый день, обед дома: {lunch_txt}\n"
        f"Жирное — не чаще {c['max_fatty']} раза в неделю, супов {c['soups'][0]}–{c['soups'][1]}\n"
        f"Исключено блюд: {len(c['banned'])}")


async def prices(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    ts = planner.last_collected()
    await update.message.reply_text(f"Последний сбор цен: {ts or 'ещё не было'}{prices_age_warning() if ts else ''}")


def main() -> None:
    token = ENVV.get("BOT_TOKEN")
    if not token:
        raise SystemExit("Нет BOT_TOKEN в .env")
    app = Application.builder().token(token).build()
    for name, fn in [("start", start), ("help", start), ("menu", menu), ("list", shopping_list),
                     ("budget", budget), ("reserve", reserve), ("tier", tier), ("lunch", lunch),
                     ("ban", ban), ("unban", unban), ("bans", bans), ("settings", settings), ("prices", prices)]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_button))
    log.info("bot started, owner=%s", state.get("owner"))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
