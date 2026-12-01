"""Проверка планировщика на тестовой базе (без сети): python test_planner.py"""
import sqlite3
import tempfile
from pathlib import Path

import collector
import planner

# ₽ за кг / л / 10 шт: (Магнит эконом, Магнит станд, ВкусВилл эконом, ВкусВилл станд, фасовка)
# первые 36 — из реального сбора 27.11, последние 6 — примерные
REAL = {
    "milk": (100, 111, 94, 118, 930), "kefir": (79, 117, 98, 131, 930), "sourcream": (220, 300, 372, 500, 300),
    "cottage": (233, 444, 512, 650, 300), "cheese": (590, 590, 1195, 1400, 200), "butter": (644, 939, 1161, 1379, 180),
    "eggs": (80, 110, 117, 155, 10), "chicken_fillet": (498, 498, 676, 796, 1000), "chicken_thigh": (None, None, 448, 578, 900),
    "beef_mince": (697, 697, 945, 958, 400), "mixed_mince": (697, 697, 732, 981, 400), "pollock": (300, 300, 1150, 1238, 800),
    "buckwheat": (67, 121, 103, 162, 900), "rice": (36, 152, 144, 284, 800), "pasta": (47, 162, 209, 575, 400),
    "oats": (142, 198, 135, 430, 500), "flour": (35, 52, 69, 93, 2000), "lentils": (222, 222, 311, 311, 450),
    "sugar": (55, 110, 93, 112, 1000), "salt": (12, 16, 46, 80, 1000), "sunoil": (130, 161, 165, 205, 1000),
    "ctomato": (160, 307, 324, 556, 400), "tomatopaste": (333, 486, 471, 648, 270), "beans_can": (194, 280, 290, 437, 400),
    "bread": (38, 170, 161, 180, 400), "potato": (40, 40, 54, 80, 2000), "onion": (50, 50, 62, 62, 1000),
    "carrot": (75, 109, 62, 88, 1000), "cabbage": (72, 72, 58, 58, 1500), "beet": (70, 70, 50, 98, 1000),
    "tomato": (191, 308, 250, 510, 500), "cucumber": (190, 381, 235, 522, 500), "garlic": (289, 289, 600, 800, 100),
    "apple": (80, 141, 98, 185, 1000), "banana": (140, 140, 168, 168, 1000), "frozen_veg": (286, 398, 330, 440, 400),
    "chicken_mince": (420, 480, 560, 640, 500), "chicken_wings": (290, 330, 380, 420, 1000),
    "basmati": (220, 320, 300, 420, 900), "iceberg": (149, 169, 199, 229, 1),
    "turkey": (590, 690, 790, 890, 700), "broccoli": (260, 320, 330, 420, 400),
    "zucchini": (120, 160, 150, 220, 1000), "yogurt": (220, 300, 280, 380, 500),
    "semolina": (60, 90, 110, 150, 800), "millet": (70, 100, 120, 160, 800),
    "mushrooms": (300, 380, 420, 520, 400), "bell_pepper": (350, 450, 480, 600, 1000),
    "green_peas": (260, 320, 330, 420, 400), "hake": (420, 520, 650, 800, 800),
    "pink_salmon": (650, 800, 1100, 1300, 800), "cod": (750, 900, 1100, 1300, 500),
    "tuna_can": (700, 900, 1000, 1200, 185), "mackerel": (300, 380, 450, 550, 1000),
    "cherry": (450, 600, 600, 800, 250), "feta": (900, 1100, 1300, 1600, 200),
    "turkey_mince": (450, 520, 600, 700, 500), "chicken_drumstick": (230, 260, 330, 380, 1000),
    "chicken_liver": (200, 240, 300, 360, 500), "beef_stew": (800, 900, 1000, 1150, 600),
    "pork_tenderloin": (550, 650, 700, 850, 600), "bulgur": (120, 180, 200, 260, 800),
    "pasta_wg": (150, 220, 250, 330, 400), "cauliflower": (250, 320, 330, 420, 400),
    "green_beans": (220, 280, 300, 380, 400), "corn_can": (90, 130, 140, 190, 340),
    "tangerine": (150, 190, 220, 280, 1000), "lavash": (60, 90, 100, 140, 200),
    "berries_frozen": (300, 380, 420, 520, 300), "cottage_light": (230, 420, 450, 600, 300),
}


def make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(collector.SCHEMA)
    for store_i, store in enumerate(collector.STORES[:2]):     # тестовые цены — для Магнита и ВкусВилла
        con.execute("INSERT INTO runs(id, store, ok) VALUES (?, ?, 1)", (store_i + 1, store))
        for key, v in REAL.items():
            unit = planner.ING[key]["unit"]
            per = 10 if unit == "pcs" and key == "eggs" else (1 if unit == "pcs" else 1000)
            pack = v[4]
            econ, std = v[store_i * 2: store_i * 2 + 2]
            # три товара: эконом, стандарт (медиана) и дорогой — как в реальном сборе
            for tier_i, ppk in enumerate([econ, std, std * 1.3 if std else None]):
                if ppk is None:
                    continue
                up = ppk / per
                con.execute("INSERT INTO offers(run_id, collected_at, store, ingredient, sku, name, price, old_price, promo_until, "
                            "pack_qty, unit, unit_price, in_stock, valid, reject_reason, url, raw) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (store_i + 1, "2026-11-27T06:30:00", store, key, f"{key}{tier_i}",
                             f"{planner.ING[key]['name']} {['эконом', 'стандарт', 'премиум'][tier_i]}",
                             round(up * pack, 2), None, None, pack, unit, up, 1, 1, "", "https://example/" + key, ""))
    con.commit()


def check(plan, cfg):
    from collections import Counter
    full = planner.effective({**planner.DEFAULTS, **cfg})
    slots = planner.build_slots(full)
    assert len(plan.slots) == len(slots), "каждый слот заполнен"
    fatty = sum("fatty" in planner.REC[k]["tags"] for _, _, k in plan.slots)
    assert fatty <= 1, "жирное не чаще раза в неделю"
    batch = bool(plan.cook_days)
    if batch:   # готовка впрок: блюдо — в одном блоке, в блоке блюда чередуются, хранение ≤ 4 дней
        blocks = planner.cook_blocks(full)
        assert [b[0] for b in blocks] == plan.cook_days and all(len(b) <= 4 for b in blocks)
        for b in blocks:
            seq = [k for d, m, k in sorted(plan.slots, key=lambda x: (x[0], ["breakfast", "lunch", "dinner"].index(x[1])))
                   if m != "breakfast" and d in b]
            dn = planner.block_dishes(len(seq))
            assert len(set(seq)) == dn, (b, seq)
            if dn >= 2:
                assert all(a != c for a, c in zip(seq, seq[1:])), ("чередование", seq)
        owner = {}
        for d, m, k in plan.slots:
            if m != "breakfast":
                bi = planner.block_of(d, plan.cook_days)
                assert owner.setdefault(k, bi) == bi, ("блюдо в двух готовках", k)
    for kind, vkey in (("breakfast", "variety_breakfast"),) + ((("main", "variety_main"),) if not batch else ()):
        ks = [(d, k) for d, m, k in plan.slots if (m == "breakfast") == (kind == "breakfast")]
        n = len(ks)
        v = full[vkey] if 0 < full[vkey] < n else 0
        cnt = Counter(k for _, k in ks)
        if v and not plan.notes or (v and not any("Блюд мало" in x for x in plan.notes)):
            assert len(cnt) <= v, (kind, len(cnt), v)
            assert max(cnt.values()) <= max(2, -(-n // v)), (kind, cnt)
            seq = [k for _, k in ks]
            assert all(not (a == b == c) for a, b, c in zip(seq, seq[1:], seq[2:])), "не больше 2 раз подряд"
        elif not v:
            assert max(cnt.values()) <= 2, "блюдо не чаще 2 раз"
    groups = Counter(planner.REC[k].get("group") for _, _, k in plan.slots)
    for g, mx in planner.GROUP_SLOT_MAX.items():
        assert groups.get(g, 0) <= mx or batch or any("Блюд мало" in x for x in plan.notes), (g, groups.get(g))
    days = len({d for d, _, _ in plan.slots})
    for name, (keys, cap) in planner.WEEK_CAPS.items():
        amt = sum(planner.rec_ings(planner.REC[k], plan.alt_map).get(i, 0) for _, _, k in plan.slots for i in keys)
        top = max([sum(planner.rec_ings(planner.REC[k], plan.alt_map).get(i, 0) for i in keys) for k in planner.REC] + [0])
        assert amt <= max(cap * days / 7, top) or any("Блюд мало" in x for x in plan.notes) or full["must"], (name, amt)
    per = Counter(k for _, _, k in plan.slots)
    assert all(per[k] <= planner.REC[k].get("max_week", 99) for k in per), per
    mains = [(d, k) for d, m, k in plan.slots if m != "breakfast"]
    assert all(not (a[0] == b[0] and a[1] == b[1]) for a, b in zip(mains, mains[1:])), "не одно и то же в один день"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "p.db"
        make_db(db)
        for cfg in ({}, {"tier": "econ"}, {"tier": "std"}, {"budget": 6000}, {"seed": 3},
                    {"tier": "std", "budget": 7000}, {"tier": "mix", "budget": 7000},
                    {"variety_breakfast": 0, "variety_main": 0, "cooks": 0}, {"adults": 1, "kids": 1, "days": 3, "start_day": 4},
                    {"balance": "protein"}, {"days": 5, "lunch": "never", "variety_breakfast": 2, "variety_main": 2, "cooks": 0},
                    {"cooks": 0}, {"cooks": 3}, {"lunch": "always"}, {"start_day": 6}):
            full = {**planner.DEFAULTS, **cfg}
            p = planner.make_plan(cfg, db_path=db)
            check(p, cfg)
            print(f"ok {cfg or 'defaults'}: {planner.STORE_NAMES[p.store]}, еда {p.food_total:.0f} из "
                  f"{p.food_budget}, fits={p.fits}, эконом ради бюджета: {p.downgraded}")
        # исключение продуктов
        p = planner.make_plan({"excluded_ings": ["chicken_mince", "pollock"]}, db_path=db)
        assert not any({"chicken_mince", "pollock"} & set(planner.rec_ings(planner.REC[k], p.alt_map)) for _, _, k in p.slots)
        assert not any(l.key in ("chicken_mince", "pollock") for l in p.lines)
        print("ok исключение продуктов")
        # обязательные блюда
        must = ["borsch", "turkey_buckwheat_broccoli", "lazy_vareniki"]
        p = planner.make_plan({"must": must, "variety_breakfast": 0, "variety_main": 0}, db_path=db)
        assert set(must) <= {k for _, _, k in p.slots}
        print("ok обязательные блюда")
        # только выбранные: 3 ужина-обеда на 9 слотов и 2 завтрака на 7 — правила ослабляются
        sel = ["borsch", "breast_basmati_salad", "meatballs_tomato_rice", "syrniki", "bliny"]
        p = planner.make_plan({"must": sel, "only_selected": True}, db_path=db)
        assert {k for _, _, k in p.slots} == set(sel), {k for _, _, k in p.slots}
        print("ok только выбранные:", p.notes)
        # ошибки понятным текстом
        for bad in ({"must": ["borsch"], "excluded_ings": ["beet"]},
                    {"must": [r["key"] for r in planner.RECIPES if r["meal"] == "main"][:12], "variety_main": 0},
                    {"excluded_ings": ["eggs", "milk", "cottage", "oats", "bread", "buckwheat", "rice", "yogurt", "kefir", "banana"]}):
            try:
                planner.make_plan(bad, db_path=db)
                raise AssertionError(f"ожидалась ошибка: {bad}")
            except planner.PlanError as e:
                print("ok ошибка:", e)
        # взаимозаменяемые продукты
        allp = planner.load_all_prices(db)
        prices = planner.price_view(allp, planner.initial_choice("std"), {}, None)
        cfg0 = {**planner.DEFAULTS}
        alts = planner.choose_alts("vkusvill", prices, cfg0)
        assert alts.get("pollock") == "hake", alts                 # хек во ВкусВилле дешевле минтая
        assert "sourcream" not in alts                              # без цели по питанию сметану не меняем
        ing = planner.rec_ings(planner.REC["pollock_oven"], alts)
        assert "hake" in ing and "pollock" not in ing, ing
        light = planner.choose_alts("vkusvill", prices, {**cfg0, "balance": "bal"})
        assert light.get("sourcream") == "yogurt", light
        assert "yogurt" in planner.rec_ings(planner.REC["syrniki"], light)          # к сырникам — йогурт
        assert "sourcream" in planner.rec_ings(planner.REC["liver_buckwheat"], light)  # в соусе — сметана
        thigh = planner.rec_ings(planner.REC["chicken_beans_stew"], {"chicken_thigh": "chicken_fillet"})
        assert thigh["chicken_fillet"] == 900 * 0.75, thigh                         # мясо на кости → филе
        # исключённый продукт меняется на разрешённый, блюдо остаётся доступным
        p = planner.make_plan({"excluded_ings": ["pollock"], "must": ["pollock_oven"]}, db_path=db)
        assert "pollock_oven" in {k for _, _, k in p.slots}
        assert not any(l.key == "pollock" for l in p.lines) and p.alt_map.get("pollock") in ("hake", "cod")
        assert planner.dish_name(planner.REC["pollock_oven"], alts).startswith("Хек"), planner.dish_name(planner.REC["pollock_oven"], alts)
        assert planner.dish_name(planner.REC["pollock_oven"], {}).startswith("Минтай")
        nomince = {st: dict(v) for st, v in prices.items()}
        nomince["vkusvill"].pop("turkey_mince")
        fa = planner.choose_alts("vkusvill", nomince, cfg0)
        assert fa.get("turkey_mince") == "chicken_mince" and "turkey_mince" in fa["_forced"], fa
        r = planner.REC["turkey_mince_pasta"]                  # индейка в нём «главная», но её нет в магазине
        assert "chicken_mince" in planner.rec_ings(r, fa) and planner.dish_name(r, fa).startswith("Макароны с куриным")
        lines, _ = planner.basket([(0, "dinner", "turkey_mince_pasta")], "vkusvill", nomince, 1.0, fa)
        assert any(l.key == "chicken_mince" and "вместо" in l.note for l in lines), [(l.key, l.note) for l in lines]
        print("ok замены продуктов:", alts)
        # выбор магазина
        p = planner.make_plan({"stores": ["vkusvill"]}, db_path=db)
        assert p.store == "vkusvill" and not p.other, (p.store, p.other)
        print("ok только ВкусВилл:", round(p.food_total))
        # ручная замена товара и пересчёт корзины без смены меню
        from dataclasses import asdict
        p = planner.make_plan({}, db_path=db)
        d = asdict(p)
        line = next(l for l in d["lines"] if not l["pantry"] and l["store"] == p.store)
        ik = line["key"]
        before = d["pay_total"]
        d2 = planner.rebasket(dict(d), {"pins": {p.store: {ik: ik + "2"}}}, db_path=db)
        l2 = next(l for l in d2["lines"] if l["key"] == ik)
        assert "премиум" in l2["sku_name"] and d2["slots"] == d["slots"] and d2["pay_total"] > before
        print(f"ok замена товара: {line['sku_name']} → {l2['sku_name']}, к оплате {before:.0f} → {d2['pay_total']:.0f}")
        # замена варианта блюда и «Подобрать новые блюда»
        d = asdict(planner.make_plan({}, db_path=db))
        k = d["slots"][-1][2]
        opt = planner.replacement_options(d, k, {}, planner.dish_costs({}, db_path=db))[0]["key"]
        d2 = planner.swap_dish(d, k, opt, {}, db_path=db)
        assert opt in {x[2] for x in d2["slots"]} and k not in {x[2] for x in d2["slots"]}
        cur = {x[2] for x in d2["slots"]}
        p3 = planner.make_plan({"avoid": sorted(cur), "seed": 9}, db_path=db)
        print(f"ok замена варианта {k} → {opt}; новые блюда: повторов {len(cur & {x[2] for x in p3.slots})} из {len(cur)}")
        costs = planner.dish_costs({}, db_path=db)
        print("ok стоимость блюд:", {k: round(v) for k, v in list(costs.items())[:3]})
        p = planner.make_plan({}, db_path=db)
        print()
        print(planner.format_menu(p, planner.DEFAULTS))
        print()
        print(planner.format_list(p))
