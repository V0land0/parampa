#!/usr/bin/env python3
"""
Фотографии блюд из Wikimedia Commons — только свободные лицензии (CC0, CC BY, CC BY-SA, public domain),
с указанием автора и лицензии на странице рецепта.

  python photos.py              — скачать фото для блюд, у которых его ещё нет
  python photos.py --force      — перекачать все
  python photos.py --only ukha  — одно блюдо

Своё фото, загруженное на странице рецепта, всегда важнее скачанного.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent
AUTO = BASE / "photos" / "auto"
CREDITS = AUTO / "credits.json"
API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "FamilyMenuPlanner/1.1 (meal planner; set PHOTOS_CONTACT in .env) python-httpx"}
PAUSE = 1.5            # пауза между запросами к Commons, сек — иначе Commons отвечает 429


def user_agent() -> dict:
    """Wikimedia просит указывать в User-Agent контакт — берём из .env (PHOTOS_CONTACT или ADMIN_EMAILS)."""
    env = {}
    f = BASE / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    contact = env.get("PHOTOS_CONTACT") or env.get("ADMIN_EMAILS", "").split(",")[0].strip()
    site = env.get("SITE_HOST", "")
    if contact:
        return {"User-Agent": f"FamilyMenuPlanner/1.1 ({'https://' + site + '; ' if site else ''}{contact}) python-httpx"}
    return UA


def get(client: httpx.Client, url: str, **kw) -> httpx.Response:
    """GET с вежливой паузой и повтором при 429/503 (Retry-After)."""
    for attempt in range(5):
        time.sleep(PAUSE)
        r = client.get(url, timeout=30, **kw)
        if r.status_code in (429, 503):
            wait = int(r.headers.get("Retry-After", "0") or 0) or 15 * (attempt + 1)
            print(f"    Commons просит подождать {min(wait, 120)} с…", file=sys.stderr)
            time.sleep(min(wait, 120))
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


def words(text: str) -> set[str]:
    """Основы слов (первые 5 букв) для сравнения названия файла с блюдом."""
    return {w[:5] for w in re.findall(r"[a-zа-яё]{4,}", text.lower())} - {"with", "and", "file", "photo", "jpeg"}
FREE = re.compile(r"^(cc0|cc[ -]by|public domain|pd)", re.I)
BAD_WORDS = ("logo", "1926", "advert", "cafeteria", "restaurant menu", "screenshot", "collage", "map", "menu", "packag", "label", "sign", "shop", "store", "market", "price", "drawing",
             "stamp", "poster", "recipe card")

# Что искать для каждого блюда: сначала категории Commons, затем поиск. Можно дописывать свои запросы.
QUERIES = {
    "syrniki": ["Category:Syrniki", "syrniki", "сырники"],
    "bliny": ["Category:Blini", "blini sour cream"],
    "oatmeal_apple": ["oatmeal porridge apple", "Category:Oatmeal"],
    "omelet": ["omelette tomatoes", "Category:Omelettes"],
    "cottage_banana": ["Category:Tvorog", "cottage cheese banana", "tvorog sour cream"],
    "buckwheat_milk": ["buckwheat porridge milk", "Category:Buckwheat porridge"],
    "cheese_toasts": ["cheese sandwich cucumber", "Category:Cheese sandwiches"],
    "kasha_rice": ["рисовая каша", "Category:Rice pudding", "rice porridge milk"],
    "lazy_vareniki": ["lazy vareniki", "Category:Varenyky"],
    "kefir_pancakes": ["oladyi", "Category:Oladyi"],
    "yogurt_oats_banana": ["yogurt oats banana", "Category:Yogurt with fruit"],
    "eggs_soft": ["Category:Soft-boiled eggs", "Category:Egg cups", "soft boiled egg cup"],
    "semolina_porridge": ["Category:Semolina porridge", "semolina porridge"],
    "millet_porridge": ["millet porridge", "Category:Millet porridge"],
    "druzhba_porridge": ["millet rice porridge", "millet porridge"],
    "omelet_broccoli": ["omelette broccoli", "Category:Omelettes"],
    "egg_tomato_toasts": ["poached egg toast", "Category:Poached eggs"],
    "oat_banana_pancakes": ["banana oat pancakes", "banana pancakes"],
    "chicken_sandwich": ["Category:Chicken sandwiches", "chicken sandwich cucumber"],
    "yogurt_fruit": ["yogurt fruit oats", "Category:Yogurt with fruit"],
    "french_toast": ["Category:French toast", "french toast"],
    "tuna_toasts": ["tuna egg sandwich", "tuna sandwich"],
    "breast_basmati_salad": ["grilled chicken breast rice salad", "chicken breast basmati"],
    "breast_buckwheat": ["chicken breast buckwheat", "buckwheat chicken"],
    "meatballs_tomato_rice": ["meatballs tomato sauce rice", "Category:Meatballs in tomato sauce"],
    "meatballs_tomato_buckwheat": ["meatballs buckwheat", "meatballs tomato sauce"],
    "chicken_noodle_soup": ["Category:Chicken noodle soup", "chicken noodle soup"],
    "shchi": ["Category:Shchi", "shchi cabbage soup"],
    "lentil_soup": ["Category:Lentil soup", "lentil soup tomato"],
    "oven_wings": ["baked chicken wings potatoes", "Category:Chicken wings as food"],
    "pollock_oven": ["baked fish potatoes carrots", "baked pollock"],
    "buckwheat_kupech": ["grechka po-kupecheski", "buckwheat with chicken"],
    "plov_basmati": ["chicken plov", "Category:Plov"],
    "pasta_chicken_tomato": ["chicken pasta tomato sauce", "pasta chicken"],
    "cottage_casserole": ["tvorog casserole", "zapekanka"],
    "lazy_golubtsy": ["lazy golubtsy", "Category:Golubtsy"],
    "iceberg_feta_chicken": ["chicken salad feta tomatoes", "chicken feta salad"],
    "chicken_stew_veg": ["chicken stew potatoes vegetables", "chicken stew"],
    "oven_omelet_veg": ["baked omelette vegetables", "frittata vegetables"],
    "chicken_cutlets_mash": ["chicken cutlets mashed potatoes", "kotlety mashed potatoes"],
    "turkey_buckwheat_broccoli": ["turkey buckwheat broccoli", "buckwheat broccoli"],
    "turkey_stew_potato": ["turkey stew potatoes", "stewed potatoes meat"],
    "breast_oven_veg": ["baked chicken zucchini potatoes", "roasted chicken vegetables"],
    "zucchini_chicken_ragout": ["zucchini chicken stew", "vegetable ragout"],
    "breast_salad_potato": ["chicken boiled potatoes salad", "boiled potatoes chicken"],
    "chicken_creamy_pasta": ["creamy chicken pasta", "chicken pasta cream sauce"],
    "broccoli_soup": ["Category:Cream of broccoli soup", "broccoli cream soup"],
    "borsch": ["Category:Borscht", "borscht sour cream"],
    "bean_soup": ["Category:Bean soup", "bean soup"],
    "beef_pasta_tomato": ["pasta minced meat tomato", "Category:Spaghetti bolognese"],
    "pollock_tomato_rice": ["fish tomato sauce rice", "fish in tomato sauce"],
    "fish_cutlets_mash": ["fish cakes mashed potatoes", "fish cutlets"],
    "lentils_chicken_veg": ["lentils chicken vegetables", "lentil stew"],
    "turkey_basmati_salad": ["turkey breast rice salad", "grilled turkey rice"],
    "steam_cutlets_buckwheat": ["steamed cutlets buckwheat", "kotlety buckwheat"],
    "meatball_soup": ["meatball soup", "Category:Meatball soups"],
    "mushroom_soup": ["Category:Mushroom soups", "mushroom soup potatoes"],
    "veg_peas_soup": ["vegetable soup green peas", "vegetable soup"],
    "turkey_goulash_pasta": ["goulash pasta", "Category:Goulash"],
    "breast_mushrooms_rice": ["chicken mushrooms cream sauce rice", "chicken mushrooms"],
    "hake_oven_veg": ["baked hake vegetables", "baked fish vegetables"],
    "hake_mash": ["steamed fish mashed potatoes", "fish mashed potatoes"],
    "rice_chicken_veg": ["chicken rice peas peppers", "chicken fried rice vegetables"],
    "stewed_cabbage_chicken": ["stewed cabbage chicken", "Category:Bigos"],
    "stuffed_peppers": ["Category:Stuffed peppers", "stuffed peppers"],
    "broccoli_chicken_pasta": ["chicken broccoli pasta", "pasta broccoli"],
    "buckwheat_mushrooms_chicken": ["buckwheat mushrooms", "buckwheat with mushrooms"],
    "turkey_veg_rice": ["turkey rice vegetables", "rice vegetables meat"],
    "salmon_rice_broccoli": ["baked salmon rice broccoli", "salmon rice broccoli"],
    "salmon_foil_veg": ["salmon baked vegetables", "salmon foil vegetables"],
    "ukha": ["Category:Ukha", "ukha fish soup"],
    "cod_sourcream_rice": ["cod cream sauce rice", "fish cream sauce"],
    "cod_cutlets_buckwheat": ["fish cutlets buckwheat", "fish cakes"],
    "tuna_pasta_tomato": ["tuna pasta tomato", "pasta with tuna"],
    "tuna_salad_potato": ["tuna potato egg salad", "tuna salad egg"],
    "mackerel_oven_potato": ["baked mackerel potatoes", "Category:Mackerel dishes"],
}


def strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def api(client: httpx.Client, **params) -> dict:
    params.update(action="query", format="json", prop="imageinfo", iiprop="url|size|mime|extmetadata",
                  iiurlwidth=800, iiextmetadatafilter="Artist|LicenseShortName|ImageDescription")
    return get(client, API, params=params).json()


# Основы слов других блюд: если в названии снимка есть чужое блюдо (борщ рядом с сырниками,
# пельмени, обед из нескольких блюд), снимок понижается — скорее всего это общий стол, а не наше блюдо.
OTHER_DISHES = {"scotc", "кебаб", "борщ", "borsc", "borsh", "борщ", "pelme", "пельм", "dumpl", "varen", "варен", "pizza", "пицц", "burge",
                "sushi", "суши", "lunch", "обед", "dinne", "ужин", "table", "стол", "set", "combo", "meal",
                "buffe", "кафе", "cafe", "canti", "stolo", "столо", "festi", "фести", "plate", "assor", "ассор",
                "soup", "суп", "salad", "салат", "fries", "kebab", "шашл", "wine", "beer", "пиво"}


def candidates(client: httpx.Client, key: str, want: int = 10) -> list[dict]:
    """Кандидаты в порядке похожести: сначала из категорий Commons, затем из поиска — те, в названии или
    описании которых есть слова из запроса или из русского названия блюда."""
    from recipes import RECIPES
    name = next((r["name"] for r in RECIPES if r["key"] == key), "")
    out: list = []
    seen = set()
    for q in QUERIES.get(key, []):
        is_cat = q.startswith("Category:")
        need = words(q.replace("Category:", "")) | words(name)
        found = []
        if q.startswith("Category:"):
            data = api(client, generator="categorymembers", gcmtitle=q, gcmtype="file", gcmlimit=20)
        else:
            data = api(client, generator="search", gsrsearch=q + " filetype:bitmap", gsrnamespace=6, gsrlimit=15)
        pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
        for p in pages:
            ii = (p.get("imageinfo") or [{}])[0]
            meta = ii.get("extmetadata") or {}
            lic = strip_html((meta.get("LicenseShortName") or {}).get("value", ""))
            title = p.get("title", "")
            if (title in seen or ii.get("mime") not in ("image/jpeg", "image/png", "image/webp")
                    or ii.get("width", 0) < 500 or not FREE.match(lic)
                    or any(w in title.lower() for w in BAD_WORDS)):
                continue
            desc = strip_html((meta.get("ImageDescription") or {}).get("value", ""))[:300]
            have = words(title) | words(desc) | set(re.findall(r"[a-zа-яё]{3,}", title.lower()))
            score = len(need & have)
            alien = {w for w in OTHER_DISHES if any(h.startswith(w) for h in have)} - {w[:5] for w in need} - need
            if not is_cat and score == 0:
                continue                                 # поиск нашёл что-то не про это блюдо
            seen.add(title)
            found.append((score + (3 if is_cat else 0) - 3 * len(alien), {
                "title": title, "thumb": ii.get("thumburl") or ii.get("url"), "page": ii.get("descriptionurl"),
                "author": strip_html((meta.get("Artist") or {}).get("value", ""))[:120] or "неизвестен",
                "license": lic}))
        out += found
        if len(out) >= want * 2:
            break
    # общий порядок по похожести; снимки с чужими блюдами уходят в конец
    out.sort(key=lambda t: -t[0])
    return [c for _, c in out][:want]


def load_credits() -> dict:
    try:
        return json.loads(CREDITS.read_text())
    except Exception:  # noqa: BLE001
        return {}


def save_credits(c: dict) -> None:
    AUTO.mkdir(parents=True, exist_ok=True)
    tmp = CREDITS.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1))
    tmp.replace(CREDITS)


def file_of(key: str, idx: int) -> Path:
    """Файл снимка: скачанные из Commons — <key>_<idx>.img, сгенерированные — имя из поля local."""
    cands = (load_credits().get(key) or {}).get("cands", [])
    if 0 <= idx < len(cands) and cands[idx].get("local"):
        return AUTO / cands[idx]["local"]
    return AUTO / f"{key}_{idx}.img"


def sniff(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def default_idx(key: str) -> int | None:
    c = load_credits().get(key)
    return c.get("idx") if c and file_of(key, c.get("idx", 0)).exists() else None


def credit(key: str, idx: int) -> dict | None:
    c = load_credits().get(key)
    if c and 0 <= idx < len(c.get("cands", [])):
        return c["cands"][idx]
    return None


def fetch(key: str, start: int = 0, client: httpx.Client | None = None) -> int | None:
    """Скачать фото блюда, начиная с кандидата start (если он не скачался — следующий).
    Возвращает номер скачанного кандидата или None."""
    own = client is None
    client = client or httpx.Client(headers=user_agent(), follow_redirects=True)
    try:
        credits = load_credits()
        cur = credits.get(key) or {}
        cands = cur.get("cands") or candidates(client, key)
        if not cands:
            return None
        if not cur.get("cands"):
            credits = load_credits()
            credits[key] = {"cands": cands, "idx": 0}
            save_credits(credits)
        for i in range(len(cands)):
            idx = (start + i) % len(cands)
            if file_of(key, idx).exists():
                return idx
            try:
                r = get(client, cands[idx]["thumb"])
            except httpx.HTTPError:
                continue
            if sniff(r.content):
                AUTO.mkdir(parents=True, exist_ok=True)
                file_of(key, idx).write_bytes(r.content)
                return idx
        return None
    finally:
        if own:
            client.close()


def set_default(key: str, idx: int) -> int | None:
    """Администратор выбрал снимок для всех: скачать его и сделать снимком по умолчанию."""
    got = fetch(key, start=idx)
    if got is not None:
        cr = load_credits()
        cr[key]["idx"] = got
        save_credits(cr)
    return got


def refresh_candidates(key: str) -> list[dict]:
    """Заново поискать кандидатов (кнопка «Искать заново» у администратора)."""
    with httpx.Client(headers=user_agent(), follow_redirects=True) as client:
        cands = candidates(client, key)
    if not cands:
        return (load_credits().get(key) or {}).get("cands", [])     # ничего нового — оставляем как было
    for f in AUTO.glob(f"{key}_*.img"):                             # сгенерированные (<key>.genN.img) не трогаем
        f.unlink()
    cr = load_credits()
    keep = [c for c in (cr.get(key) or {}).get("cands", []) if c.get("local")]
    cr[key] = {"cands": keep + cands, "idx": len(keep)}
    save_credits(cr)
    set_default(key, len(keep))
    return cands


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only")
    a = ap.parse_args()
    from recipes import RECIPES
    keys = [a.only] if a.only else [r["key"] for r in RECIPES]
    have = load_credits()
    ok = miss = 0
    with httpx.Client(headers=user_agent(), follow_redirects=True) as client:
        for k in keys:
            if not a.force and default_idx(k) is not None:
                continue
            if a.force and k in have:
                for f in AUTO.glob(f"{k}_*.img"):
                    f.unlink()
                have = load_credits()
                have.pop(k, None)
                save_credits(have)
            try:
                idx = fetch(k, client=client)
            except httpx.HTTPError as e:
                print(f"  {k}: ошибка сети {e}", file=sys.stderr)
                idx = None
            if idx is not None:
                cr = load_credits()
                cr[k]["idx"] = idx
                save_credits(cr)
                c = cr[k]["cands"][idx]
                ok += 1
                print(f"  {k}: {c['title']} ({c['license']})")
            else:
                miss += 1
                print(f"  {k}: не нашлось — останется рисунок")
    print(f"Готово: скачано {ok}, без фото {miss}")


if __name__ == "__main__":
    main()
