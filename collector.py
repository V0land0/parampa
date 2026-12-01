#!/usr/bin/env python3
"""
Сборщик цен: Магнит (магазин у дома), ВкусВилл, Глобус и METRO (онлайн-заказ).

  python collector.py                 — собрать всё и показать лучшие цены
  python collector.py --only milk     — один ингредиент (для отладки фильтров)
  python collector.py --store magnit  — только одна сеть
  python collector.py --report        — только отчёт по последнему сбору, без запросов

Данные пишутся в prices.db (SQLite), сводка — в best_prices.csv.
Запросов немного: по одному на ингредиент в каждой сети, с паузами 2–4 с.
"""
import argparse
import csv
import html as htmllib
import json
import random
import re
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from ingredients import INGREDIENTS

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "prices.db"
CSV_PATH = BASE / "best_prices.csv"

# --- настройки точки сбора ---------------------------------------------------
MAGNIT_STORE = {"storeCode": "509292", "storeType": "express"}  # Реутов, ул. Октября, 56
MAGNIT_APP_VERSION = "2026.11.27-12.47"  # из запросов сайта; если API начнёт отвечать ошибкой — обновить
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
PAUSE = (2.0, 4.0)
DEVICE_ID = str(uuid.uuid4())  # один «посетитель» на запуск
STORES = ["magnit", "vkusvill", "globus", "metro"]
STORE_NAMES = {"magnit": "Магнит", "vkusvill": "ВкусВилл", "globus": "Глобус", "metro": "METRO"}


@dataclass
class Offer:
    store: str
    sku: str
    name: str
    price: float            # цена за упаковку (или за кг у весового), ₽
    old_price: float | None
    promo_until: str | None
    pack_qty: float | None  # в базовых единицах ингредиента (г / мл / шт)
    unit: str | None        # g / ml / pcs
    in_stock: bool
    url: str
    raw: str = ""
    img: str = ""           # картинка товара на сайте магазина (для миниатюры в списке покупок)

    @property
    def unit_price(self) -> float | None:
        return self.price / self.pack_qty if self.pack_qty else None


def magnit_url(url: str) -> str:
    """Товар Магнита открывается только в «своём» магазине: без shopCode сайт ищет его в магазине,
    выбранном в браузере, и отвечает 404."""
    if "magnit.ru/product/" in url and "shopCode=" not in url:
        url += f'{"&" if "?" in url else "?"}shopCode={MAGNIT_STORE["storeCode"]}&shopType=6'
    return url


# --- картинки товаров ----------------------------------------------------------
_IMG_RE = re.compile(r"^https://[^\s\"'<>]+\.(?:jpe?g|png|webp)(?:\?[^\s\"'<>]*)?$", re.I)


def find_img(obj, depth: int = 0) -> str:
    """Первая ссылка на картинку в JSON товара (поля gallery / images / image / photo …)."""
    if depth > 4:
        return ""
    if isinstance(obj, str):
        return obj if _IMG_RE.match(obj) else ""
    items = obj.items() if isinstance(obj, dict) else enumerate(obj) if isinstance(obj, list) else []
    for _, v in sorted(items, key=lambda kv: 0 if any(w in str(kv[0]).lower() for w in ("img", "image", "photo", "gallery", "picture")) else 1):
        u = find_img(v, depth + 1)
        if u:
            return u
    return ""


def card_img(card, base: str) -> str:
    """Картинка из HTML-карточки: srcset/data-src/src, без заглушек data:."""
    from urllib.parse import parse_qs, urljoin, urlparse
    for im in card.find_all("img"):
        for attr in ("data-src", "src", "data-lazy", "srcset"):
            v = (im.get(attr) or "").split(",")[0].strip().split(" ")[0]
            if not v or v.startswith("data:"):
                continue
            if "/_next/image" in v:                                  # Глобус: /_next/image?url=<оригинал>
                v = parse_qs(urlparse(v).query).get("url", [""])[0]
            v = urljoin(base, v)
            if v.startswith("https://"):
                return v
    return ""


# --- разбор фасовки -----------------------------------------------------------
_PACK_RE = re.compile(
    r"(?:(\d+)\s*(?:пак|шт|x|х|×)?\s*[*xх×]\s*)?"       # множитель: «5пак*», «4х», «10 x»
    r"(\d+(?:[.,]\d+)?)\s*(кг|гр|г|мл|л|шт)(?![а-яa-z])",
    re.IGNORECASE)
_UNIT = {"кг": ("g", 1000), "г": ("g", 1), "гр": ("g", 1), "л": ("ml", 1000), "мл": ("ml", 1), "шт": ("pcs", 1)}


def parse_pack(text: str) -> tuple[float, str] | None:
    """«Гречка 900г» → (900, 'g'); «5пак*80г» → (400, 'g'); «0,9 л» → (900, 'ml'); «10шт» → (10, 'pcs')."""
    matches = list(_PACK_RE.finditer(text.replace(" ", " ")))
    if not matches:
        return None
    m = matches[-1]
    mult = int(m.group(1)) if m.group(1) else 1
    qty = float(m.group(2).replace(",", "."))
    unit, k = _UNIT[m.group(3).lower()]
    return qty * k * mult, unit


# --- Магнит ------------------------------------------------------------------
def magnit_search(client: httpx.Client, term: str, limit: int = 36) -> list[Offer]:
    r = client.post(
        "https://magnit.ru/webgate/v2/goods/search",
        headers={"accept": "application/json", "content-type": "application/json",
                 "x-client-name": "magnit", "x-device-platform": "Web", "x-magnit-bff": "1",
                 "x-device-id": DEVICE_ID,
                 "x-app-version": MAGNIT_APP_VERSION},
        json={"includeAdultGoods": False, "pagination": {"offset": 0, "limit": limit},
              "sort": {"order": "desc", "type": "popularity"}, "term": term,
              "catalogType": "3", **MAGNIT_STORE},
        timeout=25)
    r.raise_for_status()
    return [magnit_item(it) for it in r.json().get("items", [])]


def magnit_item(it: dict) -> Offer:
    promo = it.get("promotion") or {}
    w = it.get("weighted") or {}
    price = it["price"] / 100
    if w.get("isWeighted") and w.get("shelfWeight"):
        pack = (float(w["shelfWeight"]), "g")       # фасовка в граммах, price — за неё
    else:
        pack = parse_pack(it.get("name", ""))
    end = promo.get("endDate")
    return Offer(
        store="magnit", sku=str(it.get("productId") or it.get("id")), name=it.get("name", ""),
        price=price, old_price=promo["oldPrice"] / 100 if promo.get("oldPrice") else None,
        promo_until=end[:10] if end and not end.startswith("1970") else None,
        pack_qty=pack[0] if pack else None, unit=pack[1] if pack else None,
        in_stock=(it.get("quantity") or 0) > 0,
        url=magnit_url(f'https://magnit.ru/product/{it.get("productId")}-{it.get("seoCode", "")}'),
        raw=json.dumps({k: it.get(k) for k in ("price", "promotion", "weighted", "quantity")}, ensure_ascii=False),
        img=next((g["url"] for g in it.get("gallery") or [] if isinstance(g, dict)
                  and str(g.get("url", "")).startswith("https://")), "") or find_img(it))


# --- ВкусВилл -----------------------------------------------------------------
def vkusvill_search(client: httpx.Client, term: str) -> list[Offer]:
    r = client.get("https://vkusvill.ru/search/", params={"type": "products", "q": term}, timeout=25)
    r.raise_for_status()
    return vkusvill_parse(r.text)


def _num(s: str | None) -> float | None:
    if not s:
        return None
    s = re.sub(r"[^\d.,]", "", s).replace(",", ".")
    return float(s) if s else None


def vkusvill_parse(page: str) -> list[Offer]:
    soup = BeautifulSoup(page, "html.parser")
    out = []
    for c in soup.select(".ProductCard"):
        title_el = c.select_one(".js-product-v-tizer__title-text")
        price_el = c.select_one(".js-datalayer-catalog-list-price")
        old_el = c.select_one(".js-datalayer-catalog-list-price-old")
        price = _num(price_el.get_text()) if price_el else None
        if not title_el or price is None:
            continue
        title = htmllib.unescape(title_el.get_text(" ", strip=True)).replace(" ", " ")
        weight = c.select_one(".ProductCard__linkWeight")
        weight = weight.get_text(" ", strip=True) if weight else ""
        price_label = c.select_one(".ProductCard__price .Price")
        per_kg = bool(price_label and "/кг" in price_label.get_text(" ", strip=True))
        old = _num(old_el.get_text()) if old_el else None
        pack = (1000.0, "g") if per_kg else (parse_pack(weight) or parse_pack(title))
        link = c.select_one("a.js-product-detail-link")
        out.append(Offer(
            store="vkusvill", sku=c.get("data-id", ""), name=title + (f", {weight}" if weight and weight not in title else ""),
            price=price, old_price=old if old and old > price else None, promo_until=None,
            pack_qty=pack[0] if pack else None, unit=pack[1] if pack else None,
            in_stock="CartButton--notAvailable" not in str(c),
            url="https://vkusvill.ru" + link["href"] if link and link.get("href") else "",
            raw=json.dumps({"per_kg": per_kg, "weight": weight}, ensure_ascii=False),
            img=card_img(c, "https://vkusvill.ru/")))
    return out


# --- Глобус -------------------------------------------------------------------
def globus_search(client: httpx.Client, term: str) -> list[Offer]:
    r = client.get("https://www.globus.ru/search", params={"q": term}, timeout=25)
    r.raise_for_status()
    return globus_parse(r.text)


def globus_parse(page: str) -> list[Offer]:
    """Карточки data-testid=product_card: цена за 1 шт/кг в product_current_price (рубли + копейки);
    цена «от 3x шт» — оптовая, её не берём."""
    soup = BeautifulSoup(page, "html.parser")
    out = []
    for c in soup.select('[data-testid="product_card"]'):
        title_el = c.select_one('[data-testid="product_title"]')
        price_el = c.select_one('[data-testid="product_current_price"]')
        if not title_el or not price_el:
            continue
        parts = [re.sub(r"\s", "", p) for p in price_el.stripped_strings]
        parts = [p for p in parts if p.isdigit()]
        if not parts:
            continue
        price = float(parts[0]) + (float(parts[1]) / 100 if len(parts) > 1 else 0)
        title = title_el.get_text(" ", strip=True).replace("\xa0", " ")
        unit_txt = " ".join(c.stripped_strings)
        per_kg = "за 1 кг" in unit_txt
        if per_kg:
            pack = (1000.0, "g")
        elif "за 100 г" in unit_txt:
            pack = (100.0, "g")
        elif re.search(r"\d\s*-\s*\d+[.,]?\d*\s*(г|кг)\b", title):
            pack = None             # «уп, 500-900г»: точный вес неизвестен, цену за кг не посчитать
        else:
            pack = parse_pack(title)
        link = c if c.name == "a" and c.get("href") else c.find("a", href=True)   # карточка сама — ссылка
        href = link["href"] if link else ""
        out.append(Offer(
            store="globus", sku=href.rsplit("-", 1)[-1] if href else title, name=title, price=price,
            old_price=None, promo_until=None, pack_qty=pack[0] if pack else None, unit=pack[1] if pack else None,
            in_stock=bool(c.select_one('[data-testid="product_btn_add_to_cart"]')),
            url=("https://www.globus.ru" + href) if href.startswith("/") else href,
            raw=json.dumps({"per_kg": per_kg}, ensure_ascii=False),
            img=card_img(c, "https://www.globus.ru/")))
    return out


# --- METRO --------------------------------------------------------------------
def metro_search(client: httpx.Client, term: str) -> list[Offer]:
    r = client.get("https://online.metro-cc.ru/search", params={"q": term}, timeout=25)
    r.raise_for_status()
    return metro_parse(r.text)


def _metro_price(el) -> tuple[float | None, str]:
    if not el:
        return None, ""
    rub = el.select_one(".product-price__sum-rubles")
    pen = el.select_one(".product-price__sum-penny")
    unit = el.select_one(".product-price__unit")
    if not rub:
        return None, ""
    v = _num(rub.get_text())
    if v is not None and pen:
        v += _num(pen.get_text()) or 0
    return v, unit.get_text(strip=True) if unit else ""


def metro_parse(page: str) -> list[Offer]:
    """Карточки div.product-card[data-sku]: актуальная цена — .product-unit-prices__actual («/шт» или «/кг»),
    старая — .product-unit-prices__old. Оптовые цены «от N шт» не берём. Цены — для онлайн-заказа."""
    soup = BeautifulSoup(page, "html.parser")
    out = []
    for c in soup.select("div.product-card[data-sku]"):
        a = c.select_one("a.product-card-name")
        price, unit = _metro_price(c.select_one(".product-unit-prices__actual"))
        if not a or price is None:
            continue
        old, _ = _metro_price(c.select_one(".product-unit-prices__old"))
        title = (a.get("title") or a.get_text(" ", strip=True)).replace("\xa0", " ")
        per_kg = "кг" in unit
        pack = (1000.0, "g") if per_kg else parse_pack(title)
        whole = re.search(r"~\s*(\d+(?:[.,]\d+)?)\s*кг", title) if per_kg else None
        if whole and float(whole.group(1).replace(",", ".")) > 1.5:
            # «~7кг»: цена за кг, но продаётся целым куском — покупать придётся весь кусок
            kg_ = float(whole.group(1).replace(",", "."))
            pack, price = (kg_ * 1000, "g"), round(price * kg_, 2)
            old = round(old * kg_, 2) if old else old
        href = a.get("href", "")
        out.append(Offer(
            store="metro", sku=c.get("data-sku", ""), name=title, price=price,
            old_price=old if old and old > price else None, promo_until=None,
            pack_qty=pack[0] if pack else None, unit=pack[1] if pack else None,
            in_stock=a.get("data-gtm-in-stock") == "1",
            url=("https://online.metro-cc.ru" + href) if href.startswith("/") else href,
            raw=json.dumps({"unit": unit}, ensure_ascii=False),
            img=card_img(c, "https://online.metro-cc.ru/")))
    return out


SEARCH = {"magnit": magnit_search, "vkusvill": vkusvill_search, "globus": globus_search, "metro": metro_search}


# --- выбор лучшего предложения -----------------------------------------------
def normalize(ing: dict, o: Offer) -> Offer:
    """Приводит фасовку товара к базовой единице ингредиента."""
    if ing.get("g_as_ml") and o.unit == "g" and ing["unit"] == "ml":
        o.unit = "ml"
    if ing["unit"] == "pcs" and o.unit == "g" and ing.get("pcs_weight"):
        o.pack_qty, o.unit = o.pack_qty / ing["pcs_weight"], "pcs"
    if o.pack_qty is None and ing.get("default_pack"):
        o.pack_qty, o.unit = float(ing["default_pack"]), ing["unit"]
    return o


def matches(ing: dict, o: Offer) -> tuple[bool, str]:
    n = o.name.lower().replace("ё", "е")
    inc = [w.replace("ё", "е") for w in ing.get("inc", [])]
    if inc and not any(w in n for w in inc):
        return False, "нет ключевого слова"
    for alts in ing.get("need", []):         # каждое условие обязательно; внутри списка — любое из слов
        alts = [alts] if isinstance(alts, str) else alts
        if not any(w.replace("ё", "е") in n for w in alts):
            return False, f"нет слова: {'/'.join(alts)}"
    for w in ing.get("exc", []):
        if w.replace("ё", "е") in n:
            return False, f"исключено: {w}"
    if o.pack_qty is None:
        return False, "не разобрана фасовка"
    unit = o.unit
    if ing.get("g_as_ml") and unit == "g" and ing["unit"] == "ml":
        unit = "ml"
    if unit != ing["unit"]:
        return False, f"единица {o.unit} ≠ {ing['unit']}"
    if not (ing.get("min", 0) <= o.pack_qty <= ing.get("max", 10**9)):
        return False, f"фасовка {o.pack_qty:g} вне диапазона"
    if not o.in_stock:
        return False, "нет в наличии"
    return True, ""


# --- база ---------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT, store TEXT,
  ok INTEGER, offers INTEGER, errors TEXT);
CREATE TABLE IF NOT EXISTS offers (
  run_id INTEGER, collected_at TEXT, store TEXT, ingredient TEXT, sku TEXT, name TEXT,
  price REAL, old_price REAL, promo_until TEXT, pack_qty REAL, unit TEXT, unit_price REAL,
  in_stock INTEGER, valid INTEGER, reject_reason TEXT, url TEXT, raw TEXT, img TEXT);
CREATE INDEX IF NOT EXISTS offers_lookup ON offers(store, ingredient, run_id);
"""


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    migrate(con)
    return con


def migrate(con: sqlite3.Connection) -> None:
    """Колонка img появилась позже — добавляем в старую базу."""
    if "img" not in {r[1] for r in con.execute("PRAGMA table_info(offers)")}:
        con.execute("ALTER TABLE offers ADD COLUMN img TEXT")
        con.commit()


def collect(store: str, ings: list[dict], con: sqlite3.Connection) -> None:
    started = datetime.now().isoformat(timespec="seconds")
    cur = con.execute("INSERT INTO runs(started_at, store, ok) VALUES (?, ?, 0)", (started, store))
    run_id = cur.lastrowid
    errors, n = [], 0
    headers = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"}
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        for ing in ings:
            term = ing["q"].get(store, ing["q"].get("default")) if isinstance(ing["q"], dict) else ing["q"]
            try:
                offers = SEARCH[store](client, term)
            except Exception as e:  # noqa: BLE001
                errors.append(f'{ing["key"]}: {type(e).__name__} {str(e)[:120]}')
                print(f"  ! {STORE_NAMES[store]} / {ing['name']}: {type(e).__name__}", flush=True)
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (403, 429):
                    print("  ! Похоже на блокировку — останавливаю сбор этой сети.")
                    break
                continue
            now = datetime.now().isoformat(timespec="seconds")
            offers = [normalize(ing, o) for o in offers]
            for o in offers:
                ok, why = matches(ing, o)
                con.execute(
                    "INSERT INTO offers(run_id, collected_at, store, ingredient, sku, name, price, old_price, promo_until, "
                    "pack_qty, unit, unit_price, in_stock, valid, reject_reason, url, raw, img) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, now, store, ing["key"], o.sku, o.name, o.price, o.old_price, o.promo_until,
                     o.pack_qty, o.unit, o.unit_price, int(o.in_stock), int(ok), why, o.url, o.raw, o.img))
            n += len(offers)
            valid = sum(1 for o in offers if matches(ing, o)[0])
            print(f"  {STORE_NAMES[store]:<9} {ing['name']:<38} найдено {len(offers):>3}, подходит {valid:>2}", flush=True)
            con.commit()
            time.sleep(random.uniform(*PAUSE))
    con.execute("UPDATE runs SET finished_at=?, ok=?, offers=?, errors=? WHERE id=?",
                (datetime.now().isoformat(timespec="seconds"), int(not errors), n, "\n".join(errors), run_id))
    con.commit()


def best_prices(con: sqlite3.Connection) -> list[dict]:
    """По каждому ингредиенту и сети из последнего сбора:
    econ — самый дешёвый подходящий товар (за кг/л/шт),
    std  — медианный по цене за единицу среди подходящих («стандарт», без эконом-марок на краю)."""
    migrate(con)
    cols = ["sku_name", "price", "old_price", "pack_qty", "unit_price", "promo_until", "url", "collected_at", "sku", "img"]
    rows = []
    for ing in INGREDIENTS:
        row = {"key": ing["key"], "name": ing["name"], "unit": ing["unit"]}
        for store in STORES:
            last = con.execute("SELECT MAX(run_id) FROM offers WHERE store=? AND ingredient=?",
                               (store, ing["key"])).fetchone()[0]
            if not last:
                continue
            found = [dict(zip(cols, r)) for r in con.execute(
                """SELECT name, price, old_price, pack_qty, unit_price, promo_until, url, collected_at, sku, img
                   FROM offers WHERE store=? AND ingredient=? AND run_id=? AND valid=1
                   ORDER BY unit_price""", (store, ing["key"], last))]
            if found:
                row[store] = {"econ": found[0], "std": found[(len(found) - 1) // 2], "n": len(found)}
        rows.append(row)
    return rows


def candidates(con: sqlite3.Connection, store: str, key: str) -> list[dict]:
    """Все подходящие товары ингредиента из последнего сбора сети — для ручной замены в списке покупок."""
    migrate(con)
    cols = ["sku_name", "price", "old_price", "pack_qty", "unit_price", "promo_until", "url", "collected_at", "sku", "img"]
    last = con.execute("SELECT MAX(run_id) FROM offers WHERE store=? AND ingredient=?", (store, key)).fetchone()[0]
    if not last:
        return []
    rows = con.execute(
        """SELECT name, price, old_price, pack_qty, unit_price, promo_until, url, collected_at, sku, img
           FROM offers WHERE store=? AND ingredient=? AND run_id=? AND valid=1
           GROUP BY sku ORDER BY unit_price""", (store, key, last)).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def per_unit_label(unit: str, key: str = "") -> tuple[float, str]:
    if unit == "pcs":
        return (10, "₽/10 шт") if key == "eggs" else (1, "₽/шт")
    return {"g": (1000, "₽/кг"), "ml": (1000, "₽/л")}[unit]


def report(con: sqlite3.Connection) -> None:
    rows = best_prices(con)
    shown = [s for s in STORES if any(s in r for r in rows)] or STORES[:2]
    head = "".join(f" {STORE_NAMES[s]:>13}" for s in shown)
    print(f"\n{'Ингредиент':<30}{head}  дешевле (станд.)")
    print(f"{'':<30}" + "".join(f" {'экон / станд':>13}" for _ in shown))
    print("-" * (32 + 14 * len(shown) + 16))
    with open(CSV_PATH, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["ingredient", "name", "store", "tier", "sku_name", "price", "old_price", "pack_qty", "unit",
                    "price_per_base", "promo_until", "url", "collected_at", "valid_offers"])
        for r in rows:
            k, _ = per_unit_label(r["unit"], r["key"])
            cells, std = [], {}
            for s in shown:
                b = r.get(s)
                if not b:
                    cells.append("—")
                    continue
                for tier in ("econ", "std"):
                    t = b[tier]
                    w.writerow([r["key"], r["name"], s, tier, t["sku_name"], t["price"], t["old_price"], t["pack_qty"],
                                r["unit"], round(t["unit_price"], 4), t["promo_until"], t["url"], t["collected_at"], b["n"]])
                std[s] = b["std"]["unit_price"] * k
                cells.append(f'{b["econ"]["unit_price"] * k:.0f} / {std[s]:.0f}')
            cheaper = STORE_NAMES[min(std, key=std.get)] if len(std) >= 2 else ""
            print(f"{r['name'][:30]:<30}" + "".join(f" {c:>13}" for c in cells) + f"  {cheaper}")
    print(f"\nЦены в {', '.join(sorted({per_unit_label(i['unit'], i['key'])[1] for i in INGREDIENTS}))}. "
          f"Сводка: {CSV_PATH.name}, все кандидаты: {DB_PATH.name}")
    missing = [f'{r["name"]} ({STORE_NAMES[s]})' for r in rows for s in STORES
               if s not in r and con.execute("SELECT 1 FROM offers WHERE store=? AND ingredient=? LIMIT 1",
                                             (s, r["key"])).fetchone()]
    if missing:
        print("Нет подходящего товара:", "; ".join(missing))
        print("→ посмотреть кандидатов: python collector.py --why <key>")


def why(con: sqlite3.Connection, key: str) -> None:
    for store in STORES:
        last = con.execute("SELECT MAX(run_id) FROM offers WHERE store=? AND ingredient=?", (store, key)).fetchone()[0]
        if not last:
            continue
        print(f"\n{STORE_NAMES[store]}:")
        for name, price, pack, unit, ok, reason in con.execute(
                """SELECT name, price, pack_qty, unit, valid, reject_reason FROM offers
                   WHERE store=? AND ingredient=? AND run_id=? ORDER BY valid DESC, unit_price""", (store, key, last)):
            mark = "✓" if ok else "✗"
            print(f"  {mark} {price:>8.2f} ₽  {pack or '?':>6} {unit or '':<3}  {name[:60]}  {reason}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="key ингредиента или несколько через запятую")
    ap.add_argument("--store", choices=STORES)
    ap.add_argument("--report", action="store_true", help="только отчёт по сохранённым данным")
    ap.add_argument("--why", help="показать всех кандидатов ингредиента и причины отсева")
    a = ap.parse_args()
    con = db()
    if a.why:
        return why(con, a.why)
    if not a.report:
        only = {k.strip() for k in (a.only or "").split(",") if k.strip()}
        ings = [i for i in INGREDIENTS if not only or i["key"] in only]
        if not ings:
            sys.exit(f"Нет ингредиента {a.only}. Есть: {', '.join(i['key'] for i in INGREDIENTS)}")
        for store in ([a.store] if a.store else STORES):
            print(f"\n== {STORE_NAMES[store]} ==")
            collect(store, ings, con)
        if a.only:
            print("\nПолная сводка цен: python collector.py --report")
            return
    report(con)


if __name__ == "__main__":
    main()
