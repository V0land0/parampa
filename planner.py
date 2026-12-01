#!/usr/bin/env python3
"""
Планировщик меню на неделю под бюджет — по реальным ценам из prices.db.

  python planner.py                     — меню с настройками по умолчанию
  python planner.py --budget 8500 --reserve 1500 --tier std --seed 2

Как работает:
1. Цены берутся из последнего сбора (collector.best_prices): «эконом» или «стандарт».
2. Для каждой сети решается задача CP-SAT: какие блюда поставить в каждый слот недели,
   чтобы меню было максимально «вашим» (любимое детьми, лёгкое, разнообразное) и укладывалось в бюджет.
3. По выбранному меню считается настоящая корзина: целые упаковки, продукты «кладовой» — по расходу.
   Если из-за округления упаковок вышли за бюджет — задача решается заново с поправкой.
4. Побеждает сеть, где меню лучше при той же стоимости (или дешевле при том же меню).
"""
import argparse
import html as htmllib
import math
import random
import sqlite3
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from ingredients import NUTRITION
from collector import DB_PATH, INGREDIENTS, STORE_NAMES, STORES, best_prices, candidates, per_unit_label
from recipe_steps import COOK_YIELD, GRAINS, LIQUIDS, PCS_GRAMS, STEPS
from recipes import (BASIC, GROUP_MAX, GROUP_SLOT_MAX, ALT_NAMES, LIGHTER, LIGHTER_PRICE_TOLERANCE, PANTRY, RECIPES, SAME, SUB_HINTS,
                     SUB_RATIO, SUBSTITUTES, WEEK_CAPS, alt_allowed)

ING = {i["key"]: i for i in INGREDIENTS}
REC = {r["key"]: r for r in RECIPES}
DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
TIER_NAMES = {"econ": "эконом", "std": "стандарт", "mix": "умный (эконом для круп и бакалеи)"}
MEAL_NAMES = {"breakfast": "Завтрак", "lunch": "Обед", "dinner": "Ужин"}

DEFAULTS = dict(
    adults=2,             # взрослых
    kids=2,               # детей (порция ребёнка ≈ 0,7 взрослой); рецепты рассчитаны на 2 + 2
    days=7,               # на сколько дней план
    start_day=0,          # с какого дня недели (0 — понедельник)
    lunch="weekend",      # обед дома: "weekend" — в выходные, "always" — каждый день, "never" — нет
    balance="none",       # профиль КБЖУ блюд: none / bal / protein / lowcarb
    avoid=[],             # блюда, которые желательно не повторять («Подобрать новые блюда»)
    budget=8500,          # всё на период, ₽
    reserve=1500,         # из них на сладости, напитки и мелочи вне меню
    stores=[],            # в каких сетях покупаем ([] — во всех, выбираем самую дешёвую)
    tier="mix",           # "econ" — всё самое дешёвое, "std" — всё обычных марок,
                          # "mix" — эконом для базовых продуктов (BASIC), стандарт для остального,
                          #         а если не влезаем в бюджет — эконом там, где экономия больше всего
    max_fatty=1,
    soups=(1, 2),         # сколько супов в неделю: от и до
    seed=0,
    banned=[],            # ключи рецептов, которые не предлагать
    excluded_ings=[],     # продукты, которых не должно быть в меню (блюда с ними не предлагаются)
    must=[],              # блюда, которые обязательно должны быть в меню
    only_selected=False,  # True — меню только из блюд must (для завтраков — если среди must есть завтраки)
    pins={},              # {store: {ingredient: sku}} — товар, выбранный вручную в списке покупок
    variety_breakfast=3,  # сколько разных завтраков за период (0 — без ограничения)
    variety_main=4,       # сколько разных обедов и ужинов (0 — без ограничения). Повторы ставятся на соседние дни:
                          # приготовили большую кастрюлю — ели два дня (используется, когда cooks=0)
    cooks=2,              # сколько раз в неделю готовим обеды и ужины: 2 — в первый день и в середине периода
                          # по 2 блюда, которые чередуем; готовое хранится не дольше 4 дней (без морозилки).
                          # 0 — по-старому: одно блюдо на 1–2 дня
)


def cook_blocks(cfg: dict) -> list[list[int]]:
    """Дни периода, разбитые на «готовки»: в первый день блока готовим обеды и ужины на весь блок.
    Блок не длиннее 4 дней — столько готовое блюдо безопасно хранится в холодильнике."""
    c = int(cfg.get("cooks") or 0)
    days = max(1, min(7, int(cfg.get("days", 7))))
    if c <= 0:
        return []
    b = max(math.ceil(days / 4), min(days, round(days * c / 7)), 1)
    sizes = [days // b + (1 if i < days % b else 0) for i in range(b)]
    out, d = [], 0
    for n in sizes:
        out.append(list(range(d, d + n)))
        d += n
    return out


def block_dishes(n_slots: int) -> int:
    """Сколько разных блюд готовить за раз: чередуем, чтобы не есть одно и то же 3 дня подряд."""
    return 1 if n_slots <= 2 else 2 if n_slots <= 6 else 3


class PlanError(Exception):
    """Понятная человеку причина, почему меню не собрать."""


@dataclass
class Line:
    key: str
    name: str
    qty: float            # сколько нужно на неделю, базовые единицы
    store: str
    sku_name: str
    packs: int
    pack_qty: float
    cost: float           # во что обойдётся неделе, ₽
    pay: float            # сколько заплатить на кассе, ₽
    url: str
    pantry: bool
    note: str = ""
    sku: str = ""
    img: str = ""


@dataclass
class Plan:
    store: str
    slots: list           # [(day, meal, recipe_key)]
    lines: list[Line]
    food_total: float
    pay_total: float
    food_budget: float
    score: int
    notes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    other: dict = field(default_factory=dict)   # {store: food_total того же меню}
    downgraded: list[str] = field(default_factory=list)  # что перевели на эконом ради бюджета
    choice: dict = field(default_factory=dict)           # {ingredient: 'econ'|'std'} — какой уровень цен взят
    cook_days: list = field(default_factory=list)        # дни готовки обедов и ужинов (режим cooks>0)
    alt_map: dict = field(default_factory=dict)          # {продукт рецепта: чем его заменили} в этом магазине

    @property
    def fits(self) -> bool:
        return self.food_total <= self.food_budget


# ---------------------------------------------------------------- цены
def load_all_prices(db_path=DB_PATH) -> dict:
    """{tier: {store: {ingredient: {'unit_price','pack_qty','price','sku_name','url'}}}}"""
    con = sqlite3.connect(db_path)
    rows = best_prices(con)
    out = {t: {s: {} for s in STORES} for t in ("econ", "std")}
    for r in rows:
        for s in STORES:
            if s in r:
                for t in ("econ", "std"):
                    out[t][s][r["key"]] = r[s][t]
    return out


def price_view(all_prices: dict, choice: dict, pinned: dict | None = None, stores=None) -> dict:
    """Цены по выбору уровня для каждого ингредиента: choice[key] = 'econ' | 'std';
    pinned = {store: {key: offer}} — вручную выбранные товары, они важнее уровня;
    stores — в каких сетях покупаем (остальные считаются пустыми)."""
    allowed = set(stores or STORES)
    out = {s: ({k: all_prices[choice.get(k, "std")][s][k] for k in all_prices["std"][s]} if s in allowed else {})
           for s in STORES}
    for s, d in (pinned or {}).items():
        if s in allowed:
            out.setdefault(s, {}).update(d)
    return out


def load_pins(pins: dict, db_path=DB_PATH) -> dict:
    """{store: {key: sku}} → {store: {key: offer}} для товаров, которые есть в последнем сборе."""
    con = sqlite3.connect(db_path)
    out = {}
    for s, d in (pins or {}).items():
        for k, sku in d.items():
            for o in candidates(con, s, k):
                if o["sku"] == sku:
                    out.setdefault(s, {})[k] = o
    return out


def load_prices(tier: str, db_path=DB_PATH) -> dict:
    allp = load_all_prices(db_path)
    return price_view(allp, initial_choice(tier))


def initial_choice(tier: str) -> dict:
    keys = [i["key"] for i in INGREDIENTS]
    if tier == "econ":
        return {k: "econ" for k in keys}
    if tier == "mix":
        return {k: ("econ" if k in BASIC else "std") for k in keys}
    return {k: "std" for k in keys}


def last_collected(db_path=DB_PATH) -> str | None:
    con = sqlite3.connect(db_path)
    try:
        return con.execute("SELECT MAX(collected_at) FROM offers").fetchone()[0]
    except sqlite3.Error:
        return None


def resolve(ing_key: str, store: str, prices: dict) -> tuple[str, str, str]:
    """Чем и где покупать ингредиент для плана в сети store: (ingredient, store, note)."""
    if ing_key in prices[store]:
        return ing_key, store, ""
    sub = SUBSTITUTES.get(ing_key)
    if sub and sub in prices[store]:
        hint = SUB_HINTS.get(ing_key)
        return sub, store, (f"вместо «{ING[ing_key]['name']}» — нет в {STORE_NAMES[store]}"
                            + (f"; {hint}" if hint else ""))
    for other in STORES:
        if other != store and ing_key in prices[other]:
            return ing_key, other, f"нет в {STORE_NAMES[store]}, купить в {STORE_NAMES[other]}"
    return ing_key, "", "нет цены ни в одной сети"


BASE_EATERS = 2 + 2 * 0.7   # рецепты рассчитаны на 2 взрослых и 2 детей


def eaters(cfg: dict) -> float:
    """Сколько «взрослых порций» в семье."""
    return max(0.7, int(cfg.get("adults", 2)) + 0.7 * int(cfg.get("kids", 2)))


def factor(cfg: dict) -> float:
    """Во сколько раз умножить количества рецептов под размер семьи."""
    return eaters(cfg) / BASE_EATERS


# ---------------------------------------------------------------- взаимозаменяемые продукты
def alt_options(k: str) -> list[str]:
    """Чем можно заменить продукт: равноценные (SAME) и более лёгкие (LIGHTER)."""
    same = next((g for g in SAME if k in g), [])
    return [a for a in same if a != k] + [a for a in LIGHTER.get(k, []) if a not in same]


def _price_of(k: str, store: str, prices: dict):
    k2, s2, _ = resolve(k, store, prices)
    return prices[s2][k2]["unit_price"] if s2 else None


def choose_alts(store: str, prices: dict, cfg: dict) -> dict:
    """{продукт: замена} для сети store. Равноценные — берём самый дешёвый; более лёгкий — если выбрана цель
    по питанию и он дороже не больше чем на LIGHTER_PRICE_TOLERANCE; исключённый продукт — всегда меняем."""
    excl = set(cfg.get("excluded_ings") or ())
    light = cfg.get("balance", "none") != "none"
    out = {}
    for o in set(LIGHTER) | {k for g in SAME for k in g}:
        po = None if o in excl else _price_of(o, store, prices)
        best, pb = (o, po) if po is not None else (None, None)
        same = next((g for g in SAME if o in g), [])
        for a in same:
            pa = None if a in excl or a == o else _price_of(a, store, prices)
            if pa is not None and (pb is None or pa < pb * 0.97):
                best, pb = a, pa
        for a in LIGHTER.get(o, []):
            pa = None if a in excl else _price_of(a, store, prices)
            if pa is None:
                continue
            pa *= SUB_RATIO.get((o, a), 1.0)
            if pb is None or (light and pa <= pb * LIGHTER_PRICE_TOLERANCE):
                best, pb = a, pa
                break
        if best and best != o:
            out[o] = best
    # Продукта нет в этом магазине — замена из SUBSTITUTES (или равноценный), даже если в рецепте он «главный»:
    # так рецепт, список покупок и название блюда говорят об одном и том же.
    forced = []
    for o in set(SUBSTITUTES) | set(out):
        if o in prices[store]:
            continue
        sub = out.get(o) or SUBSTITUTES.get(o)
        if sub and sub in prices[store] and sub not in excl:
            out[o] = sub
            forced.append(o)
    if forced:
        out["_forced"] = sorted(forced)
    return out


def _sub_ok(rec: dict, k: str, alts: dict) -> bool:
    a = alts.get(k)
    return bool(a) and k != "_forced" and (k in alts.get("_forced", ()) or alt_allowed(rec, k, a))


def rec_ings(rec: dict, alts: dict | None = None) -> dict:
    """Продукты рецепта с учётом замен (количества пересчитаны для мяса на кости → филе)."""
    if not alts:
        return rec["ing"]
    out: dict[str, float] = {}
    for k, q in rec["ing"].items():
        a = alts.get(k)
        if _sub_ok(rec, k, alts):
            out[a] = out.get(a, 0) + q * SUB_RATIO.get((k, a), 1.0)
        else:
            out[k] = out.get(k, 0) + q
    return out


def recipe_subs(rec: dict, alts: dict | None) -> dict:
    """{исходный продукт: замена} именно в этом рецепте — для подписи «вместо …» на странице рецепта."""
    return {k: alts[k] for k in rec["ing"] if alts and _sub_ok(rec, k, alts)}


def dish_name(rec: dict, alts: dict | None = None) -> str:
    """Название блюда с учётом замены главного продукта: «Минтай, запечённый…» → «Хек, запечённый…»."""
    names = ALT_NAMES.get(rec["key"], {})
    for _, a in recipe_subs(rec, alts).items():
        if a in names:
            return names[a]
    return rec["name"]


def recipe_cost(rec: dict, store: str, prices: dict, f: float = 1.0, alts: dict | None = None) -> float:
    total = 0.0
    for k, q in rec_ings(rec, alts).items():
        k2, s2, _ = resolve(k, store, prices)
        if s2:
            total += q * f * prices[s2][k2]["unit_price"]
    return total


# ---------------------------------------------------------------- КБЖУ
BALANCE = {
    # доли калорий меню в целом (не каждого блюда): (белки, жиры, углеводы) → (мин %, макс %)
    "none": ("Без ограничений", "Обычное меню.", {}),
    "bal": ("Сбалансированно", "Белки 15–30%, жиры 25–35%, углеводы 45–60% калорий меню.",
            {"p": (15, 30), "f": (25, 35), "c": (45, 60)}),
    "protein": ("Больше белка", "Белки от 25% калорий меню, жиры до 35%.", {"p": (25, 100), "f": (0, 35)}),
    "lowcarb": ("Меньше углеводов", "Углеводы до 40% калорий меню.", {"c": (0, 40)}),
}
KCAL_PER_G = {"p": 4, "f": 9, "c": 4}


def dish_yield(rec: dict, cfg: dict | None = None, alts: dict | None = None) -> dict:
    """Примерный вес готового блюда: всего, на взрослого и на ребёнка (г)."""
    info = STEPS.get(rec["key"], {})
    boil = info.get("boil", False)
    water = info.get("water", 0)
    total = 0.0
    for k, q in rec_ings(rec, alts).items():
        g = q * PCS_GRAMS.get(k, ING[k].get("pcs_weight") or 50) if ING[k]["unit"] == "pcs" else q
        coef = COOK_YIELD.get(k, 1.0)
        if k in GRAINS and boil:
            coef = 1.0                       # крупа в каше или супе — её вода учтена ниже
        if k in LIQUIDS and boil:
            coef = 0.9                       # молоко в каше немного уваривается
        total += g * coef
    if boil:
        total += water * 0.9                 # вода в супе или каше (часть выкипает)
    f = factor(cfg) if cfg else 1.0
    total *= f
    eat = eaters(cfg) if cfg else BASE_EATERS
    adult = total / eat
    return {"total": round(total, -1), "adult": round(adult, -1), "kid": round(adult * 0.7, -1)}


def recipe_text(rec: dict, cfg: dict | None = None, meals: int = 1, alts: dict | None = None) -> dict:
    """Ингредиенты (под семью и число приёмов пищи из одной готовки), вода, шаги и выход — для страницы рецепта.
    ings: [(ключ, название, количество, вместо чего — название исходного продукта или "")]."""
    f = (factor(cfg) if cfg else 1.0) * meals
    info = STEPS.get(rec["key"], {})
    subs = {a: o for o, a in recipe_subs(rec, alts).items()}
    ings = []
    for k, q in rec_ings(rec, alts).items():
        ings.append((k, ING[k]["name"], fmt_qty(k, q * f), ING[subs[k]]["name"] if k in subs else ""))
    water = info.get("water", 0) * f
    y = dish_yield(rec, cfg, alts)
    return {"ings": ings, "water": water, "steps": info.get("steps", []), "yield": y["total"] * meals}


def meals_per_cooking(eat: int, cook: int) -> int:
    """Сколько приёмов пищи даёт одна готовка (готовим на 2 дня — 2)."""
    return eat // cook if cook and eat % cook == 0 else 1


def fmt_qty(k: str, q: float) -> str:
    unit = ING[k]["unit"]
    if unit == "pcs":
        n = max(1, round(q))
        return f"{n} шт"
    if q >= 1000:
        return f"{q / 1000:.1f}".replace(".", ",").replace(",0", "") + (" кг" if unit == "g" else " л")
    return f"{int(round(q / 10) * 10 if q >= 100 else round(q))} {'г' if unit == 'g' else 'мл'}"


def recipe_nutrition(rec: dict, alts: dict | None = None) -> tuple[float, float, float, float]:
    """КБЖУ одной готовки рецепта на всю «базовую» семью (2 + 2)."""
    t = [0.0, 0.0, 0.0, 0.0]
    for k, q in rec_ings(rec, alts).items():
        nu = NUTRITION.get(k)
        if not nu:
            continue
        mult = q if ING[k]["unit"] == "pcs" else q / 100
        for i in range(4):
            t[i] += nu[i] * mult
    return tuple(t)


def macro_shares(rec: dict) -> tuple[float, float, float]:
    kcal, p, f, c = recipe_nutrition(rec)
    if kcal <= 0:
        return 0, 0, 0
    return p * 4 / kcal * 100, f * 9 / kcal * 100, c * 4 / kcal * 100


def balance_shares(slots: list, alts: dict | None = None) -> dict:
    """Доли калорий из белков, жиров и углеводов в меню, %."""
    t = [0.0, 0.0, 0.0, 0.0]
    for _, _, k in slots:
        for i, v in enumerate(recipe_nutrition(REC[k], alts)):
            t[i] += v
    kcal = t[0] or 1
    return {"p": t[1] * 4 / kcal * 100, "f": t[2] * 9 / kcal * 100, "c": t[3] * 4 / kcal * 100}


def balance_gaps(slots: list, mode: str, alts: dict | None = None) -> list[str]:
    """Что из профиля КБЖУ не выполнено, человеческим языком."""
    names = {"p": "белки", "f": "жиры", "c": "углеводы"}
    sh = balance_shares(slots, alts)
    out = []
    for m, (lo, hi) in BALANCE.get(mode, BALANCE["none"])[2].items():
        if sh[m] < lo - 0.5:
            out.append(f"{names[m]} {sh[m]:.0f}% (нужно от {lo}%)")
        elif sh[m] > hi + 0.5:
            out.append(f"{names[m]} {sh[m]:.0f}% (нужно до {hi}%)")
    return out


def nutrition_per_adult_day(slots: list, cfg: dict, alts: dict | None = None) -> dict:
    """Средние КБЖУ меню на одного взрослого в день (ребёнку — примерно 0,7 от этого)."""
    t = [0.0, 0.0, 0.0, 0.0]
    for _, _, k in slots:
        for i, v in enumerate(recipe_nutrition(REC[k], alts)):
            t[i] += v / BASE_EATERS          # на одну взрослую порцию
    days = max(1, len({d for d, _, _ in slots}))
    return dict(zip(("kcal", "p", "f", "c"), (v / days for v in t)))


def day_label(cfg: dict, d: int) -> str:
    return DAYS[(int(cfg.get("start_day", 0)) + d) % 7]


# ---------------------------------------------------------------- оптимизация
def build_slots(cfg: dict) -> list[tuple[int, str]]:
    """Слоты периода: (номер дня от начала, приём пищи)."""
    slots = []
    for d in range(max(1, min(7, int(cfg.get("days", 7))))):
        weekday = (int(cfg.get("start_day", 0)) + d) % 7
        lunch = cfg.get("lunch", "weekend")
        for meal in ("breakfast", "lunch", "dinner"):
            if meal == "lunch" and not (lunch == "always" or (lunch == "weekend" and weekday >= 5)):
                continue
            slots.append((d, meal))
    return slots


def score_of(rec: dict, rng: random.Random, avoid=()) -> int:
    t = rec["tags"]
    s = 30 + 20 * ("fav" in t) + 10 * ("light" in t) + 10 * ("fish" in t) - 10 * ("fatty" in t)
    s -= 35 if rec["key"] in avoid else 0          # «Подобрать новые блюда»: прошлые — в конец очереди
    return s + rng.randint(0, 12)     # шум: разные варианты при повторной сборке


def blocked_by(rec: dict, excl: set) -> bool:
    """Рецепт нельзя готовить: в нём исключённый продукт, которому нет разрешённой замены."""
    return any(k in excl and not any(a not in excl and alt_allowed(rec, k, a) for a in alt_options(k))
               for k in rec["ing"])


def available_recipes(cfg: dict) -> list[dict]:
    """Блюда, которые можно предлагать: без запрещённых блюд и продуктов; в режиме «только выбранные» —
    только отмеченные (для каждого типа приёма пищи, где что-то отмечено)."""
    excl = set(cfg["excluded_ings"])
    recs = [r for r in RECIPES if r["key"] not in cfg["banned"] and not blocked_by(r, excl)]
    if cfg["only_selected"] and cfg["must"]:
        must = set(cfg["must"])
        for kind in ("breakfast", "main"):
            if any(REC[k]["meal"] == kind for k in must if k in REC):
                recs = [r for r in recs if r["meal"] != kind or r["key"] in must]
    return recs


def solve(cfg: dict, store: str, prices: dict, budget_rub: float | None, rng_seed: int,
          cheapest: bool = False, relaxed: bool = False):
    slots = build_slots(cfg)
    rng = random.Random(rng_seed)
    recs = available_recipes(cfg)
    blocks = cook_blocks(cfg)
    batch = bool(blocks) and any(meal != "breakfast" for _, meal in slots)
    if batch:   # блюда, которые не стоят 3–4 дня (свежие салаты, омлет), в готовку впрок не берём
        recs = [r for r in recs if not (r["meal"] == "main" and "nobatch" in r["tags"] and r["key"] not in cfg["must"])]
    alts = choose_alts(store, prices, cfg)
    cost = {r["key"]: int(round(recipe_cost(r, store, prices, factor(cfg), alts))) for r in recs}
    m = cp_model.CpModel()
    x = {}
    score = {}
    for i, (d, meal) in enumerate(slots):
        kind = "breakfast" if meal == "breakfast" else "main"
        cands = [r for r in recs if r["meal"] == kind]
        if not cands:
            return None
        for r in cands:
            x[r["key"], i] = m.NewBoolVar(f"x_{r['key']}_{i}")
            score[r["key"], i] = score_of(r, rng, set(cfg.get("avoid") or ()))
        m.AddExactlyOne(x[r["key"], i] for r in cands)

    def uses(key):
        return [v for (k, _), v in x.items() if k == key]

    n_kind = {kind: sum(1 for r in recs if r["meal"] == kind) for kind in ("breakfast", "main")}
    kind_of = lambda meal: "breakfast" if meal == "breakfast" else "main"
    n_slots = {kind: sum(1 for _, meal in slots if kind_of(meal) == kind) for kind in ("breakfast", "main")}
    variety = {"breakfast": int(cfg.get("variety_breakfast") or 0), "main": int(cfg.get("variety_main") or 0)}
    variety = {k: (v if 0 < v < n_slots[k] else 0) for k, v in variety.items()}
    if batch:
        variety["main"] = 0
        # слоты обедов/ужинов по блокам готовки: сколько блюд и по сколько приёмов на каждое
        bl = []
        for days_b in blocks:
            idx = [i for i, (d, meal) in enumerate(slots) if meal != "breakfast" and d in days_b]
            if idx:
                n = len(idx)
                dn = block_dishes(n)
                bl.append((idx, dn, n // dn, -(-n // dn)))
        batch_hi = max(hi for *_, hi in bl)
    # y[k] = блюдо k есть в меню хотя бы раз
    y = {}
    for (k, i), v in x.items():
        if k not in y:
            y[k] = m.NewBoolVar(f"y_{k}")
        m.Add(v <= y[k])
    for kind, n in variety.items():
        if n:
            m.Add(sum(y[k] for k in y if REC[k]["meal"] == kind) <= n)
    for r in recs:
        if uses(r["key"]):
            n = variety[r["meal"]]
            if batch and r["meal"] == "main":
                cap = batch_hi
            elif n:
                cap = max(2, -(-n_slots[r["meal"]] // n))
            elif relaxed:
                cap = max(2, -(-n_slots[r["meal"]] // max(1, n_kind[r["meal"]])))
            else:
                cap = 2
            if r.get("max_week"):
                cap = min(cap, max(r["max_week"], 1 if r["key"] in cfg["must"] else 0))
            m.Add(sum(uses(r["key"])) <= cap)
    for k in cfg["must"]:
        if uses(k):
            m.Add(sum(uses(k)) >= 1)
    bonus_terms = []
    for kind in ("breakfast", "main"):
        idx = [i for i, (d, meal) in enumerate(slots) if kind_of(meal) == kind]
        if variety[kind]:
            # не больше двух раз подряд: «на два дня» — нормально, три дня одно и то же — надоедает
            for a, b, c3 in zip(idx, idx[1:], idx[2:]):
                for r in recs:
                    if all((r["key"], t) in x for t in (a, b, c3)):
                        m.Add(x[r["key"], a] + x[r["key"], b] + x[r["key"], c3] <= 2)
            # мало разных блюд: повтор на следующий день — это «приготовить на два дня» (поощряем),
            # а одно и то же на обед и ужин одного дня — нет
            for a, b in zip(idx, idx[1:]):
                da, db = slots[a][0], slots[b][0]
                for r in recs:
                    if (r["key"], a) in x and (r["key"], b) in x:
                        if da == db:
                            m.Add(x[r["key"], a] + x[r["key"], b] <= 1)
                        elif db == da + 1:
                            z = m.NewBoolVar(f"z_{r['key']}_{a}")
                            m.Add(z <= x[r["key"], a])
                            m.Add(z <= x[r["key"], b])
                            bonus_terms.append(z)
        elif batch and kind == "main":
            pass                       # порядок задают блоки готовки (ниже)
        elif not relaxed:
            # не одно и то же блюдо подряд
            for a, b in zip(idx, idx[1:]):
                for r in recs:
                    if (r["key"], a) in x and (r["key"], b) in x:
                        m.Add(x[r["key"], a] + x[r["key"], b] <= 1)
    if batch:
        mains = [r["key"] for r in recs if r["meal"] == "main" and uses(r["key"])]
        yb_all = {k: [] for k in mains}
        for bi, (idx, dn, lo_n, hi_n) in enumerate(bl):
            for k in mains:
                xs = [x[k, i] for i in idx if (k, i) in x]
                yb = m.NewBoolVar(f"yb_{k}_{bi}")
                yb_all[k].append(yb)
                for v in xs:
                    m.Add(v <= yb)
                m.Add(sum(xs) >= lo_n * yb)          # каждое блюдо блока — поровну приёмов
                m.Add(sum(xs) <= hi_n * yb)
            m.Add(sum(yb_all[k][bi] for k in mains) == dn)
            if dn >= 2:                               # чередуем: соседние приёмы — разные блюда
                for a, b in zip(idx, idx[1:]):
                    for k in mains:
                        if (k, a) in x and (k, b) in x:
                            m.Add(x[k, a] + x[k, b] <= 1)
            if not relaxed and not cfg["only_selected"]:
                m.Add(sum(yb_all[k][bi] for k in mains if "soup" in REC[k]["tags"]) <= 1)   # суп — один за готовку
        for k in mains:
            m.Add(sum(yb_all[k]) <= 1)                # одно блюдо — одна готовка за период
    must_in_group = lambda g: sum(1 for k in cfg["must"] if k in REC and REC[k].get("group") == g)
    for g in {r.get("group") for r in recs if r.get("group")} if not relaxed else ():
        if batch and any(REC[k]["meal"] == "main" and REC[k].get("group") == g for k in y):
            total = sum(dn for _, dn, _, _ in bl)
            vs = [y[k] for k in y if REC[k].get("group") == g]
            m.Add(sum(vs) <= max(min(GROUP_MAX.get(g, 3), max(1, total // 2)), must_in_group(g)))
        elif variety["main"]:
            # при ограниченном числе блюд считаем разные блюда одной основы, а не порции
            vs = [y[k] for k in y if REC[k].get("group") == g]
            m.Add(sum(vs) <= max(min(GROUP_MAX.get(g, 3), max(1, variety["main"] // 2)), must_in_group(g)))
        else:
            vs = [v for (k, _), v in x.items() if REC[k].get("group") == g]
            m.Add(sum(vs) <= max(GROUP_MAX.get(g, 3), must_in_group(g)))
    for g, mx in GROUP_SLOT_MAX.items():
        vs = [v for (k, _), v in x.items() if REC[k].get("group") == g]
        if vs and not relaxed:
            m.Add(sum(vs) <= max(mx, must_in_group(g), batch_hi if batch else 0))
    # недельные потолки продуктов (курица, овощная смесь, творог)
    if not relaxed:
        days = max(1, len({d for d, _ in slots}))
        for _, (keys, cap) in WEEK_CAPS.items():
            amt = {k: int(sum(rec_ings(REC[k], alts).get(i, 0) for i in keys)) for k in y}
            terms = [amt[k] * v for (k, _), v in x.items() if amt[k]]
            if terms:
                lim = max(int(cap * days / 7), max(amt.values()))
                m.Add(sum(terms) <= lim)
    # КБЖУ: мягкие ограничения на меню целиком — нарушение штрафуется, но меню всё равно соберётся
    penalty_terms = []
    rules = BALANCE.get(cfg.get("balance", "none"), BALANCE["none"])[2]
    if rules:
        nut = {k: [int(round(v)) for v in recipe_nutrition(REC[k], alts)] for k in y}
        K = sum(nut[k][0] * v for (k, _), v in x.items())
        G = {"p": sum(nut[k][1] * v for (k, _), v in x.items()),
             "f": sum(nut[k][2] * v for (k, _), v in x.items()),
             "c": sum(nut[k][3] * v for (k, _), v in x.items())}
        for mac, (lo, hi) in rules.items():
            kc = KCAL_PER_G[mac]
            if lo > 0:
                sv = m.NewIntVar(0, 10**9, f"lo_{mac}")
                m.Add(100 * kc * G[mac] - lo * K + sv >= 0)       # доля ≥ lo
                penalty_terms.append(sv)
            if hi < 100:
                sv = m.NewIntVar(0, 10**9, f"hi_{mac}")
                m.Add(100 * kc * G[mac] - hi * K - sv <= 0)       # доля ≤ hi
                penalty_terms.append(sv)
    tagged = lambda tag: [v for (k, _), v in x.items() if tag in REC[k]["tags"]]
    must_fatty = sum(1 for k in cfg["must"] if k in REC and "fatty" in REC[k]["tags"])
    m.Add(sum(tagged("fatty")) <= max(cfg["max_fatty"], must_fatty))
    n_main = sum(1 for _, meal in slots if meal != "breakfast")
    lo, hi = cfg["soups"]
    if variety["main"]:
        hi = max(hi, -(-n_slots["main"] // variety["main"]))
    if batch:
        pass                       # супы — не больше одного за готовку (см. блоки выше)
    elif n_main >= 5 and tagged("soup") and not relaxed and not cfg["only_selected"]:
        m.Add(sum(tagged("soup")) >= min(lo, n_main))
        m.Add(sum(tagged("soup")) <= hi)
    week_cost = sum(cost[k] * v for (k, _), v in x.items())
    if budget_rub is not None:
        m.Add(week_cost <= int(budget_rub))
    # главное — «насколько меню ваше», при равенстве — дешевле
    if cheapest:
        m.Minimize(week_cost * 100 - sum(score[k] * v for k, v in x.items()) + sum(penalty_terms))
    else:
        m.Maximize(sum(score[k] * 100 * v for k, v in x.items()) + 1500 * sum(bonus_terms) - week_cost
                   - sum(penalty_terms))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 2.5   # хорошее решение важнее доказанно лучшего
    solver.parameters.relative_gap_limit = 0.02
    solver.parameters.num_workers = 4
    solver.parameters.random_seed = rng_seed % 1000
    st = solver.Solve(m)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    chosen = []
    total_score = 0
    for i, (d, meal) in enumerate(slots):
        for (k, j), v in x.items():
            if j == i and solver.Value(v):
                chosen.append((d, meal, k))
                total_score += score[k, j]
    return chosen, total_score


# ---------------------------------------------------------------- корзина
def basket_for(slots: list, store: str, prices: dict, cfg: dict) -> tuple[list[Line], list[str]]:
    return basket(slots, store, prices, factor(cfg), choose_alts(store, prices, cfg))


def basket(slots: list, store: str, prices: dict, f: float = 1.0,
           alts: dict | None = None) -> tuple[list[Line], list[str]]:
    need: dict[tuple[str, str], float] = {}
    notes: dict[tuple[str, str], str] = {}
    missing = []
    forced_note = {}
    for o in (alts or {}).get("_forced", ()):
        hint = SUB_HINTS.get(o)
        forced_note[alts[o]] = (f"вместо «{ING[o]['name']}» — нет в {STORE_NAMES[store]}" + (f"; {hint}" if hint else ""))
    for _, _, rk in slots:
        for k, q in rec_ings(REC[rk], alts).items():
            k2, s2, note = resolve(k, store, prices)
            if not note and k in forced_note and any(o in REC[rk]["ing"] and alts.get(o) == k
                                                     for o in alts.get("_forced", ())):
                note = forced_note[k]
            if not s2:
                missing.append(ING[k]["name"] if k in ING else k)
                continue
            need[k2, s2] = need.get((k2, s2), 0) + q * f
            if note and note not in notes.get((k2, s2), ""):
                notes[k2, s2] = (notes[k2, s2] + "; " if (k2, s2) in notes else "") + note
    lines = []
    for (k, s), q in need.items():
        p = prices[s][k]
        pantry = k in PANTRY
        packs = max(1, math.ceil(q / p["pack_qty"] - 0.05))
        pay = packs * p["price"]
        cost = q * p["unit_price"] if pantry else pay
        lines.append(Line(k, ING[k]["name"], q, s, p["sku_name"], packs, p["pack_qty"], cost, pay, p["url"],
                          pantry, notes.get((k, s), ""), str(p.get("sku", "")), p.get("img") or ""))
    order = {i["key"]: n for n, i in enumerate(INGREDIENTS)}
    lines.sort(key=lambda l: (l.pantry, l.store != store, order.get(l.key, 999)))
    return lines, sorted(set(missing))


def plan_for_store(cfg: dict, store: str, prices: dict) -> Plan | None:
    food_budget = cfg["budget"] - cfg["reserve"]
    target = food_budget
    best = None
    relaxed = False
    batch_note = ""
    if cook_blocks(cfg) and solve(cfg, store, prices, None, cfg["seed"]) is None:
        # готовить впрок не из чего (мало блюд) — собираем по-старому: блюдо на 1–2 дня
        cfg = {**cfg, "cooks": 0}
        batch_note = "Для готовки 2 раза в неделю мало подходящих блюд — готовить придётся чаще."
    if solve(cfg, store, prices, target, cfg["seed"]) is None and \
            solve(cfg, store, prices, None, cfg["seed"]) is None:
        relaxed = True                     # правила разнообразия невыполнимы даже без бюджета — ослабляем
    for attempt in range(6):
        res = solve(cfg, store, prices, target, cfg["seed"], relaxed=relaxed)
        if res is None:
            break
        slots, sc = res
        lines, missing = basket_for(slots, store, prices, cfg)
        food = sum(l.cost for l in lines)
        best = Plan(store, slots, lines, food, sum(l.pay for l in lines if not l.pantry), food_budget, sc,
                    missing=missing)
        if food <= food_budget:
            break
        target -= (food - food_budget) + 50          # поправка на округление упаковок
    if best is None or best.food_total > food_budget:
        # в бюджет не влезает — показываем самое дешёвое меню с теми же правилами разнообразия
        res = solve(cfg, store, prices, None, cfg["seed"], cheapest=True, relaxed=relaxed)
        if res is None:
            return None
        slots, sc = res
        lines, missing = basket_for(slots, store, prices, cfg)
        best = Plan(store, slots, lines, sum(l.cost for l in lines),
                    sum(l.pay for l in lines if not l.pantry), food_budget, sc, missing=missing)
        if best.food_total > food_budget:    # самое экономное меню может и уложиться — тогда молчим
            best.notes.append("В бюджет не уложиться: это самое экономное меню по вашим правилам. "
                              "Можно увеличить бюджет, перейти на «эконом» или убрать часть приёмов пищи.")
    if relaxed and best:
        best.notes.append("Блюд мало для правил разнообразия — некоторые повторяются чаще обычного.")
    if best:
        best.cook_days = [b[0] for b in cook_blocks(cfg)]
        best.alt_map = choose_alts(store, prices, cfg)
        if batch_note:
            best.notes.append(batch_note)
    return best


def store_order(cfg: dict, prices: dict) -> list[str]:
    """Сети по возрастанию средней стоимости доступных блюд: меню собираем в самой дешёвой,
    вторую считаем для сравнения (это вдвое быстрее, чем решать задачу для каждой сети)."""
    recs = available_recipes(cfg)
    avg = {}
    for s in STORES:
        if prices[s]:
            alts = choose_alts(s, prices, cfg)
            avg[s] = sum(recipe_cost(r, s, prices, factor(cfg), alts) for r in recs) / max(1, len(recs))
    return sorted(avg, key=avg.get)


def best_of_stores(cfg: dict, prices: dict) -> Plan:
    plans = []
    for s in store_order(cfg, prices):
        p = plan_for_store(cfg, s, prices)
        if p:
            plans.append(p)
            break
    if not plans:
        raise PlanError("Не получилось собрать меню: слишком мало подходящих блюд. "
                        "Отметьте больше блюд или уберите часть исключённых продуктов.")
    fitting = [p for p in plans if p.fits]
    return (max(fitting, key=lambda p: (p.score, -p.food_total)) if fitting
            else min(plans, key=lambda p: p.food_total))


def validate(cfg: dict) -> None:
    slots = build_slots(cfg)
    n_main = sum(1 for _, m in slots if m != "breakfast")
    n_bf = sum(1 for _, m in slots if m == "breakfast")
    must = [k for k in cfg["must"] if k in REC]
    excl = set(cfg["excluded_ings"])
    blocked = [REC[k]["name"] for k in must if k in cfg["banned"] or blocked_by(REC[k], excl)]
    if blocked:
        raise PlanError("Отмеченные блюда содержат исключённые продукты или сами исключены: " + ", ".join(blocked))
    m_main = sum(1 for k in must if REC[k]["meal"] == "main")
    m_bf = sum(1 for k in must if REC[k]["meal"] == "breakfast")
    if m_main > n_main:
        raise PlanError(f"Отмечено {m_main} обедов/ужинов, а в неделе их {n_main}. Снимите лишние отметки.")
    if m_bf > n_bf:
        raise PlanError(f"Отмечено {m_bf} завтраков, а в неделе их {n_bf}. Снимите лишние отметки.")
    vb, vm = int(cfg.get("variety_breakfast") or 0), int(cfg.get("variety_main") or 0)
    if vm and m_main > vm:
        raise PlanError(f"Отмечено {m_main} обедов/ужинов, а разных блюд в неделе — {vm}. "
                        "Увеличьте число вариантов или снимите отметки.")
    if vb and m_bf > vb:
        raise PlanError(f"Отмечено {m_bf} завтраков, а разных завтраков в неделе — {vb}. "
                        "Увеличьте число вариантов или снимите отметки.")
    recs = available_recipes(cfg)
    for kind, n, name in (("breakfast", n_bf, "завтраков"), ("main", n_main, "обедов и ужинов")):
        if n and not any(r["meal"] == kind for r in recs):
            raise PlanError(f"Не осталось ни одного блюда для {name}: ослабьте исключения продуктов "
                            "или профиль КБЖУ.")


def effective(cfg: dict) -> dict:
    """В режиме «только выбранные» число разных блюд = число отмеченных: повторы ставим на соседние дни."""
    cfg = {**DEFAULTS, **(cfg or {})}
    if cfg["only_selected"] and cfg["must"]:
        for kind, key in (("breakfast", "variety_breakfast"), ("main", "variety_main")):
            n = sum(1 for k in cfg["must"] if k in REC and REC[k]["meal"] == kind)
            if n:
                cfg[key] = n
    return cfg


def make_plan(cfg: dict | None = None, db_path=DB_PATH) -> Plan:
    cfg = effective(cfg)
    validate(cfg)
    allp = load_all_prices(db_path)
    if not any(allp["std"][s] for s in STORES):
        raise PlanError("Нет цен: сначала запустите collector.py")
    if cfg.get("stores") and not any(allp["std"].get(s) for s in cfg["stores"]):
        raise PlanError("Для выбранных магазинов пока нет цен — выберите другой магазин.")
    pinned = load_pins(cfg["pins"], db_path)
    choice = initial_choice(cfg["tier"])
    prices = price_view(allp, choice, pinned, cfg.get("stores"))
    downgraded = []
    food_budget = cfg["budget"] - cfg["reserve"]
    if cfg["tier"] != "mix":
        best = best_of_stores(cfg, prices)
    else:
        # «Умный» режим: берём лучшее меню без ограничения бюджета и, если оно не влезает,
        # переводим на эконом продукты этого меню, где экономия больше всего, — меню остаётся тем же.
        # Только если не хватает даже со всеми эконом-вариантами — пересобираем меню под бюджет.
        ideal = best_of_stores({**cfg, "budget": 10**7, "reserve": 0}, prices)
        st = ideal.store
        pinned_keys = set(pinned.get(st, {}))
        savings = sorted(
            ((l.qty * (allp["std"][st][l.key]["unit_price"] - allp["econ"][st][l.key]["unit_price"]), l.key)
             for l in ideal.lines
             if choice.get(l.key) == "std" and l.store == st and l.key not in pinned_keys
             and l.key in allp["econ"][st]),
            reverse=True)
        lines, missing = basket_for(ideal.slots, st, prices, cfg)
        food = sum(l.cost for l in lines)
        for gain, k in savings:
            if food <= food_budget or gain <= 5:
                break
            choice[k] = "econ"
            downgraded.append(ING[k]["name"])
            prices = price_view(allp, choice, pinned, cfg.get("stores"))
            lines, missing = basket_for(ideal.slots, st, prices, cfg)
            food = sum(l.cost for l in lines)
        if food <= food_budget:
            best = Plan(st, ideal.slots, lines, food, sum(l.pay for l in lines if not l.pantry), food_budget,
                        ideal.score, notes=[n for n in ideal.notes if "Блюд мало" in n or "готовить придётся" in n],
                        missing=missing, cook_days=ideal.cook_days)
        else:
            best = best_of_stores(cfg, prices)
    best.downgraded = downgraded
    best.choice = choice
    best.alt_map = choose_alts(best.store, prices, cfg)
    if not best.fits and cfg["tier"] == "std":
        best.notes.append("Режим цен «умный» возьмёт эконом-марки для круп и бакалеи и, если нужно, "
                          "для части других продуктов — так меню чаще укладывается в бюджет.")
    gaps = balance_gaps(best.slots, cfg.get("balance", "none"), best.alt_map)
    if gaps:
        best.notes.append("Профиль КБЖУ выполнен не полностью: " + ", ".join(gaps) + ".")
    if downgraded:
        best.notes.insert(0, "Чтобы уложиться в бюджет, взяли эконом-вариант: " + ", ".join(downgraded) + ".")
    for s in STORES:
        if s != best.store and prices[s]:
            lines, _ = basket_for(best.slots, s, prices, cfg)
            best.other[s] = sum(l.cost for l in lines)
    return best


def rebasket(plan: dict, cfg: dict, db_path=DB_PATH) -> dict:
    """Пересчитать список покупок того же меню после ручной замены товара (меню не меняется)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    allp = load_all_prices(db_path)
    prices = price_view(allp, plan.get("choice") or initial_choice(cfg["tier"]), load_pins(cfg["pins"], db_path),
                        cfg.get("stores"))
    slots = [tuple(x) for x in plan["slots"]]
    lines, missing = basket_for(slots, plan["store"], prices, cfg)
    plan["lines"] = [vars(l) for l in lines]
    plan["missing"] = missing
    plan["alt_map"] = choose_alts(plan["store"], prices, cfg)
    plan["food_total"] = sum(l.cost for l in lines)
    plan["pay_total"] = sum(l.pay for l in lines if not l.pantry)
    plan["fits"] = plan["food_total"] <= plan["food_budget"]
    plan["other"] = {s: sum(l.cost for l in basket_for(slots, s, prices, cfg)[0]) for s in STORES
                     if s != plan["store"] and prices[s]}
    return plan


def switch_store(plan: dict, store: str, cfg: dict, db_path=DB_PATH) -> dict:
    """Собрать список покупок того же меню в другой сети (меню не меняется)."""
    if store not in STORES:
        raise PlanError("Такого магазина нет.")
    old = plan["store"]
    plan["store"] = store
    rebasket(plan, cfg, db_path)
    if not any(l["store"] == store for l in plan["lines"]):
        plan["store"] = old
        rebasket(plan, cfg, db_path)
        raise PlanError("В этом магазине пока нет цен — выберите другой.")
    plan["notes"] = [n for n in plan["notes"] if not n.startswith("Чтобы уложиться")]
    return plan


def swap_dish(plan: dict, old: str, new: str, cfg: dict, db_path=DB_PATH) -> dict:
    """Заменить вариант блюда во всех его слотах; расписание то же, список покупок пересчитывается."""
    if old not in REC or new not in REC or REC[old]["meal"] != REC[new]["meal"]:
        raise PlanError("Эту замену сделать нельзя.")
    plan["slots"] = [[d, m, new if k == old else k] for d, m, k in plan["slots"]]
    plan["notes"] = [n for n in plan["notes"] if not n.startswith("Чтобы уложиться")]
    return rebasket(plan, cfg, db_path)


def replacement_options(plan: dict, key: str, cfg: dict, costs: dict) -> list[dict]:
    """Чем можно заменить блюдо key: того же типа, разрешённые настройками, ещё не в меню; дешёвые — выше."""
    cfg = effective(cfg)
    used = {k for _, _, k in plan["slots"]}
    kind = REC[key]["meal"]
    opts = [r for r in available_recipes({**cfg, "must": [], "only_selected": False})
            if r["meal"] == kind and r["key"] not in used]
    return sorted(({"key": r["key"], "name": r["name"], "cost": costs.get(r["key"]), "minutes": r["minutes"],
                    "fav": "fav" in r["tags"]} for r in opts), key=lambda o: (o["cost"] or 0))


def dish_costs(cfg: dict, db_path=DB_PATH) -> dict:
    """Примерная стоимость одной готовки каждого блюда (по расходу продуктов) в самой дешёвой сети — для выбора блюд."""
    cfg = {**DEFAULTS, **(cfg or {})}
    allp = load_all_prices(db_path)
    prices = price_view(allp, initial_choice(cfg["tier"]), load_pins(cfg["pins"], db_path), cfg.get("stores"))
    out = {}
    alts = {s: choose_alts(s, prices, cfg) for s in STORES if prices[s]}
    for r in RECIPES:
        costs = [recipe_cost(r, s, prices, factor(cfg), alts[s]) for s in alts]
        out[r["key"]] = min(costs) if costs else None
    return out


def block_of(day: int, cook_days: list) -> int:
    return sum(1 for c in cook_days if c <= day) - 1


def dishes_summary(slots: list, cook_days: list | None = None) -> list[tuple[str, int, int]]:
    """[(recipe_key, сколько раз едим, сколько раз готовим)] в порядке первого появления.
    Одно блюдо в соседние дни подряд = одна готовка на два дня; при готовке впрок (cook_days) обеды и ужины
    готовятся один раз за блок."""
    order, eat, cook = [], {}, {}
    if cook_days:
        for d, meal, k in sorted((x for x in slots if x[1] != "breakfast"),
                                 key=lambda x: (x[0], ["breakfast", "lunch", "dinner"].index(x[1]))):
            if k not in eat:
                order.append(k)
            eat[k] = eat.get(k, 0) + 1
        for k in order:
            cook[k] = len({block_of(d, cook_days) for d, meal, kk in slots if kk == k and meal != "breakfast"})
    for kind in ("breakfast",) if cook_days else ("breakfast", "main"):
        prev_k, prev_d, run = None, None, 0
        for d, meal, k in sorted((x for x in slots if (x[1] == "breakfast") == (kind == "breakfast")),
                                 key=lambda x: (x[0], ["breakfast", "lunch", "dinner"].index(x[1]))):
            if k not in eat:
                order.append(k)
            eat[k] = eat.get(k, 0) + 1
            if k == prev_k and prev_d is not None and d == prev_d + 1 and run < 2:
                run += 1
            else:
                cook[k] = cook.get(k, 0) + 1
                run = 1
            prev_k, prev_d = k, d
    first = {k: min(i for i, x in enumerate(slots) if x[2] == k) for k in order}
    return [(k, eat[k], cook[k]) for k in sorted(order, key=first.get)]


def eat_cook_label(n: int, c: int) -> str:
    if n == 1:
        return ""
    return f"×{n}" + (f" · готовить {c} {'раза' if 2 <= c % 10 <= 4 and not 12 <= c % 100 <= 14 else 'раз'}"
                      if c < n else "")


# ---------------------------------------------------------------- вывод
def rub(x: float) -> str:
    return f"{x:,.0f} ₽".replace(",", " ")


def qty_label(q: float, unit: str) -> str:
    if unit == "pcs":
        return f"{math.ceil(q - 1e-9):g} шт"
    if q >= 1000:
        return f"{round(q / 1000, 1):g} {'кг' if unit == 'g' else 'л'}".replace(".", ",")
    return f"{round(q / 10) * 10:g} {'г' if unit == 'g' else 'мл'}"


def format_menu(p: Plan, cfg: dict, html: bool = False) -> str:
    b = (lambda s: f"<b>{s}</b>") if html else (lambda s: s)
    e = htmllib.escape if html else (lambda s: s)
    out = [b(f"Меню на неделю · {STORE_NAMES[p.store]}"), "", b("Что готовим")]
    for kind, title in (("breakfast", "Завтраки"), ("main", "Обеды и ужины")):
        items = [(k, n, c) for k, n, c in dishes_summary(p.slots, p.cook_days) if REC[k]["meal"] == kind]
        if items:
            out.append(f"  {title}: разных блюд — {len(items)}, готовить — {sum(c for _, _, c in items)}")
        for k, n, c in items:
            r = REC[k]
            lab = eat_cook_label(n, c)
            out.append(f"  • {e(r['name'])}{' ★' if 'fav' in r['tags'] else ''}"
                       f"{f' {lab}' if lab else ''} — {r['minutes']} мин")
    for d in range(7):
        day = [(meal, rk) for dd, meal, rk in p.slots if dd == d]
        if not day:
            continue
        out.append("")
        out.append(b(day_label(cfg, d)))
        for meal, rk in day:
            r = REC[rk]
            mark = " ★" if "fav" in r["tags"] else ""
            out.append(f"  {MEAL_NAMES[meal]}: {e(r['name'])}{mark} ({r['minutes']} мин)")
    out.append("")
    status = "укладываемся" if p.fits else "НЕ укладываемся"
    out.append(b(f"Еда по меню: {rub(p.food_total)} из {rub(p.food_budget)} — {status}"))
    out.append(f"На сладости и напитки отложено: {rub(cfg['reserve'])} (всего бюджет {rub(cfg['budget'])})")
    out.append(f"На кассе сейчас: {rub(p.pay_total)} (без продуктов, которые обычно есть дома)")
    for s, v in p.other.items():
        out.append(f"То же меню в {STORE_NAMES[s]}: {rub(v)}")
    for n in p.notes:
        out.append("! " + e(n))
    if p.missing:
        out.append("Нет цены для: " + e(", ".join(p.missing)))
    out.append("★ — любят дети. Цены: " + TIER_NAMES[cfg["tier"]])
    return "\n".join(out)


def format_list(p: Plan, html: bool = False) -> str:
    e = htmllib.escape if html else (lambda s: s)

    def link(text, url):
        if html and url:
            return f'<a href="{htmllib.escape(url, quote=True)}">{e(text)}</a>'
        return e(text)

    b = (lambda s: f"<b>{s}</b>") if html else (lambda s: s)
    out = [b(f"Список покупок · {STORE_NAMES[p.store]}")]
    cur = None
    for l in p.lines:
        section = ("Если закончилось" if l.pantry else
                   f"Купить в {STORE_NAMES[l.store]}" if l.store != p.store else "Купить")
        if section != cur:
            out += ["", b(section)]
            cur = section
        unit = ING[l.key]["unit"]
        need = qty_label(l.qty, unit)
        line = f"• {e(l.name)}: {l.packs} × {link(l.sku_name, l.url)} — {rub(l.pay)} (нужно {need})"
        if l.note:
            line += f" — {e(l.note)}"
        out.append(line)
    out += ["", b(f"Итого к оплате: {rub(p.pay_total)}") + " (без раздела «Если закончилось»)"]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int)
    ap.add_argument("--reserve", type=int)
    ap.add_argument("--tier", choices=["econ", "std", "mix"])
    ap.add_argument("--seed", type=int)
    a = ap.parse_args()
    cfg = {**DEFAULTS, **{k: v for k, v in vars(a).items() if v is not None}}
    p = make_plan(cfg)
    print(format_menu(p, cfg))
    print()
    print(format_list(p))


if __name__ == "__main__":
    main()
