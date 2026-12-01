#!/usr/bin/env python3
"""
Проверка доступности сайтов продуктовых сетей с текущего сервера.

Два уровня проверки для каждой сети:
  1. HTTP  — обычный запрос к главной странице: код ответа и признаки антибот-блокировки.
  2. Браузер — headless Chromium открывает страницу поиска «молоко», ждёт отрисовки
     и считает, сколько цен видно на странице.

Результат: таблица в консоли + report.json + скриншоты в папке screens/.
Скрипт делает по 2 запроса на сеть — это обычная нагрузка одного посетителя.
"""
import asyncio
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

try:
    from playwright.async_api import async_playwright
except ImportError:  # браузерная проверка необязательна
    async_playwright = None

SITES = [
    # (название, главная страница, страница поиска)
    ("Магнит", "https://magnit.ru/", "https://magnit.ru/search?term=молоко"),
    ("ВкусВилл", "https://vkusvill.ru/", "https://vkusvill.ru/search/?type=products&q=молоко"),
    ("Яндекс Лавка", "https://lavka.yandex.ru/", "https://lavka.yandex.ru/search?text=молоко"),
    ("Пятёрочка", "https://5ka.ru/", "https://5ka.ru/catalog/"),
    ("Перекрёсток", "https://www.perekrestok.ru/", "https://www.perekrestok.ru/cat/search?search=молоко"),
    ("Самокат", "https://samokat.ru/", "https://samokat.ru/"),
    ("Купер", "https://kuper.ru/", "https://kuper.ru/"),
]

# Тексты, по которым видно, что сайт отдал страницу блокировки или капчи
BLOCK_MARKERS = [
    "проблемы со связью",
    "проверьте настройки интернета и vpn",
    "имеем дело именно с вами",
    "пройдите проверку",
    "вы не робот",
    "доступ ограничен",
    "access denied",
    "captcha",
    "smartcaptcha",
    "too many requests",
]

PRICE_RE = re.compile(r"\d[\d\s\u00a0\u202f]{0,6}(?:[.,]\d{1,2})?\s?(?:₽|руб)", re.IGNORECASE)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
}


def find_block(text: str) -> str | None:
    low = text.lower()
    for m in BLOCK_MARKERS:
        if m in low:
            return m
    return None


def server_ip_info() -> dict:
    try:
        r = httpx.get("https://ipinfo.io/json", timeout=10)
        d = r.json()
        return {k: d.get(k) for k in ("ip", "city", "region", "country", "org")}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def http_check(url: str) -> dict:
    t0 = time.time()
    try:
        with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=20, http2=False) as c:
            r = c.get(url)
        text = r.text[:200_000]
        return {
            "status": r.status_code,
            "final_url": str(r.url),
            "block": find_block(text) or ("http_403" if r.status_code in (401, 403, 429) else None),
            "ms": int((time.time() - t0) * 1000),
        }
    except Exception as e:  # noqa: BLE001
        return {"status": None, "error": type(e).__name__ + ": " + str(e)[:150], "block": "network_error"}


async def browser_check(pw, name: str, url: str, shots: Path) -> dict:
    browser = await pw.chromium.launch(headless=True)
    try:
        ctx = await browser.new_context(
            locale="ru-RU", timezone_id="Europe/Moscow", user_agent=UA,
            viewport={"width": 1366, "height": 900},
        )
        page = await ctx.new_page()
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        await page.wait_for_timeout(7_000)  # даём SPA подгрузить каталог
        text = await page.inner_text("body")
        title = await page.title()
        slug = re.sub(r"[^a-z0-9]+", "_", url.split("//")[1].split("/")[0])
        await page.screenshot(path=str(shots / f"{slug}.png"))
        prices = PRICE_RE.findall(text)
        return {
            "status": resp.status if resp else None,
            "final_url": page.url,
            "title": title[:80],
            "block": find_block(text) or ("http_403" if resp and resp.status in (401, 403, 429) else None),
            "prices_found": len(prices),
            "sample": [p.replace("\u00a0", " ").strip() for p in prices[:3]],
            "demo_catalog": "демо-каталог" in text.lower(),
        }
    except Exception as e:  # noqa: BLE001
        return {"error": type(e).__name__ + ": " + str(e)[:150], "block": "browser_error"}
    finally:
        await browser.close()


def verdict(h: dict, b: dict | None) -> str:
    if h.get("block") == "network_error" and (b is None or b.get("error")):
        return "НЕТ СОЕДИНЕНИЯ (сеть/фаервол сервера, не блок сайта)"
    if b is None:
        return "БЛОК (" + h["block"] + ")" if h.get("block") else "HTTP ок, браузер не проверен"
    if b.get("error"):
        return "ошибка браузера — см. report.json"
    if b.get("block"):
        return "БЛОК (" + b["block"] + ")"
    if b.get("prices_found", 0) >= 5:
        return "ОК, цены видны" + (" (демо, нужен адрес)" if b.get("demo_catalog") else "")
    return "открывается, цен не видно — смотреть скриншот"


async def main() -> None:
    shots = Path("screens")
    shots.mkdir(exist_ok=True)
    report = {"checked_at": datetime.now().isoformat(timespec="seconds"),
              "server": server_ip_info(), "sites": []}
    print("Сервер:", report["server"], "\n")

    pw_cm = async_playwright() if async_playwright else None
    pw = await pw_cm.__aenter__() if pw_cm else None
    if not pw:
        print("! Playwright не установлен — проверяю только HTTP.\n")
    try:
        for name, home, search in SITES:
            print(f"→ {name} …", flush=True)
            h = http_check(home)
            b = await browser_check(pw, name, search, shots) if pw else None
            v = verdict(h, b)
            report["sites"].append({"name": name, "http": h, "browser": b, "verdict": v})
            await asyncio.sleep(2)
    finally:
        if pw_cm:
            await pw_cm.__aexit__(None, None, None)

    print("\n{:<14} {:>5} {:>8}  {:<8}  {}".format("Сеть", "HTTP", "Браузер", "Цен", "Итог"))
    print("-" * 78)
    for s in report["sites"]:
        b = s["browser"] or {}
        print("{:<14} {:>5} {:>8}  {:<8}  {}".format(
            s["name"], str(s["http"].get("status")), str(b.get("status", "—")),
            str(b.get("prices_found", "—")), s["verdict"]))

    Path("report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nПодробности: report.json, скриншоты: папка screens/")


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("Нужен Python 3.10+")
    asyncio.run(main())
