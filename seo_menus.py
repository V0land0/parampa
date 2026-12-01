"""
Готовые меню на неделю под бюджет — публичные страницы для поиска («меню на неделю на 5000 рублей для семьи из 4»).

Меню считаются тем же планировщиком, что и у пользователей, по сегодняшним ценам и хранятся в cache/seo_menus.json.
web.py пересчитывает их в фоне, когда сборщик обновил цены (раз в день). Вручную:

    python seo_menus.py           # пересчитать все страницы и показать итоги
"""
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

import planner

BASE = Path(__file__).resolve().parent
CACHE = BASE / "cache" / "seo_menus.json"

FAMILIES = {
    (1, 0): ("na-odnogo", "на одного", "на одного человека"),
    (2, 0): ("na-dvoih", "на двоих", "на двоих"),
    (2, 1): ("dlya-semi-iz-3", "для семьи из 3 человек", "для семьи из 3 человек: 2 взрослых и ребёнок"),
    (2, 2): ("dlya-semi-iz-4", "для семьи из 4 человек", "для семьи из 4 человек: 2 взрослых и 2 детей"),
    (2, 3): ("dlya-semi-iz-5", "для семьи из 5 человек", "для семьи из 5 человек: 2 взрослых и 3 детей"),
}
BUDGETS = {
    (1, 0): [2000, 3000, 4000],
    (2, 0): [3000, 4000, 5000, 6000],
    (2, 1): [4000, 5000, 6000, 7000],
    (2, 2): [5000, 6000, 7000, 8000, 10000],
    (2, 3): [7000, 8000, 10000],
}


TIER_NOTE = {"econ": "Чтобы уложиться, везде берём самые дешёвые товары и эконом-марки.",
             "mix": "Крупы и бакалею берём эконом, мясо, молочное и овощи — привычных марок.",
             "std": "Бюджет позволяет брать привычные марки на всё, без эконом-линеек."}


def pages() -> list[dict]:
    """Бюджеты одной семьи — от меньшего к большему. Каждая страница — своё меню: на самый маленький бюджет
    всё эконом, на самый большой — привычные марки, и блюда не повторяют меню соседнего бюджета."""
    out = []
    for fam, budgets in BUDGETS.items():
        slug_f, short, long = FAMILIES[fam]
        for i, b in enumerate(budgets):
            tier = "econ" if i == 0 else "std" if i == len(budgets) - 1 else "mix"
            out.append({"slug": f"na-{b}-rubley-{slug_f}", "adults": fam[0], "kids": fam[1], "budget": b,
                        "family": short, "family_long": long, "tier": tier, "tier_note": TIER_NOTE[tier]})
    return out


def cfg_of(p: dict, avoid: list | None = None, attempt: int = 0) -> dict:
    return {"adults": p["adults"], "kids": p["kids"], "days": 7, "start_day": 0, "lunch": "weekend",
            "budget": p["budget"], "reserve": 0, "tier": p["tier"], "cooks": 2,
            "seed": p["budget"] // 1000 + 7 * attempt, "balance": "none", "avoid": avoid or []}


ATTEMPTS = 4


def compute(p: dict, avoid: list | None = None, floor: float = 0) -> dict | None:
    """Меню для страницы или None, если в такой бюджет сегодня не уложиться — такую страницу не показываем.
    floor — сколько стоит меню предыдущего (меньшего) бюджета той же семьи: меню на больший бюджет не должно
    выйти дешевле. Пробуем несколько вариантов и берём самый близкий к бюджету."""
    best = None
    for attempt in range(ATTEMPTS):
        c = cfg_of(p, avoid, attempt)
        try:
            plan = planner.make_plan(c)
        except planner.PlanError:
            continue
        if not plan.fits:
            continue
        if best is None or plan.food_total > best[1].food_total:
            best = (c, plan)
        if plan.food_total >= floor and plan.food_total >= p["budget"] * 0.85:
            break                                   # достаточно близко к бюджету и не дешевле соседа
    if not best:
        return None
    c, plan = best
    d = asdict(plan)
    d["fits"] = True
    return {**p, "cfg": c, "plan": d}


def load() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"prices_at": None, "menus": {}}


def save(data: dict) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CACHE)


def refresh(lock=None, log=print) -> dict:
    """Пересчитать все страницы. lock — семафор web.py, чтобы не мешать подбору меню пользователям."""
    prices_at = planner.last_collected()
    menus = {}
    t0 = time.time()
    prev = {}                                   # блюда и стоимость меню предыдущего бюджета той же семьи
    for p in pages():
        fam = (p["adults"], p["kids"])
        avoid, floor = prev.get(fam, ([], 0))
        if lock:
            lock.acquire()
        try:
            m = compute(p, avoid, floor)
        finally:
            if lock:
                lock.release()
        if m:
            menus[p["slug"]] = m
            prev[fam] = (sorted({k for _, _, k in m["plan"]["slots"]}), m["plan"]["food_total"])
    data = {"prices_at": prices_at, "computed": time.strftime("%Y-%m-%d %H:%M"), "menus": menus}
    save(data)
    log(f"SEO-меню: {len(menus)} из {len(pages())} страниц за {time.time() - t0:.0f} с (цены от {prices_at})")
    return data


if __name__ == "__main__":
    d = refresh()
    for p in pages():
        m = d["menus"].get(p["slug"])
        print(f"  {p['slug']:<32} " + (f"{m['plan']['food_total']:>6.0f} ₽ · {planner.STORE_NAMES[m['plan']['store']]}"
                                       if m else "не укладывается — страницы не будет"))
    sys.exit(0)
