#!/usr/bin/env python3
"""
Иллюстрации блюд, сгенерированные нейросетью FLUX.1 [schnell] через Cloudflare Workers AI
(бесплатно 10 000 «нейронов» в день; одна картинка 1024×1024 — примерно 60).

Ключи в .env: CF_ACCOUNT_ID, CF_API_TOKEN (токен с правами Workers AI).

  python generate_photos.py                 — по одной картинке для блюд, где ещё нет сгенерированной
  python generate_photos.py --only syrniki  — одно блюдо (можно несколько через запятую)
  python generate_photos.py --n 2           — сколько вариантов на блюдо
  python generate_photos.py --default       — сделать сгенерированную картинку фото по умолчанию,
                                              если у блюда ещё нет фото
  python generate_photos.py --use-generated — без генерации: поставить последнюю сгенерированную
                                              картинку фото по умолчанию у всех блюд

Картинки появляются среди вариантов на странице «Выбрать фото блюд» (Профиль администратора).
"""
import argparse
import base64
import random
import sys
import time

import httpx

import photos
from recipes import RECIPES

MODEL = "@cf/black-forest-labs/flux-1-schnell"
STYLE = ("home-cooked family meal, served on a plain white ceramic plate on a light wooden kitchen table, "
         "45 degree view, soft natural daylight, realistic food photography, appetizing, simple, "
         "no text, no people, no hands, no cutlery clutter")

# Как блюдо выглядит — по-английски модель понимает точнее.
DISH = {
    "syrniki": "Russian syrniki: five small golden-brown pan-fried cottage cheese pancakes with a bowl of sour cream",
    "bliny": "a stack of thin Russian blini crepes folded into triangles with a small bowl of sour cream",
    "oatmeal_apple": "bowl of creamy oatmeal porridge with milk topped with diced fresh apple",
    "omelet": "fluffy omelette with sliced tomatoes and two slices of white bread",
    "cottage_banana": "bowl of crumbly cottage cheese with sour cream topped with banana slices",
    "buckwheat_milk": "bowl of boiled buckwheat groats with warm milk poured over",
    "cheese_toasts": "open sandwiches with butter and yellow cheese slices, cucumber sticks on the side",
    "kasha_rice": "bowl of sweet creamy rice porridge cooked in milk with a pat of butter",
    "lazy_vareniki": "Russian lazy vareniki: small soft cottage cheese dumplings with sour cream",
    "kefir_pancakes": "Russian oladyi: small thick fluffy pancakes with grated apple, sour cream on the side",
    "yogurt_oats_banana": "glass bowl of natural yogurt with rolled oats and banana slices",
    "eggs_soft": "two soft-boiled eggs in egg cups, bread with butter and sliced cucumbers",
    "semolina_porridge": "bowl of smooth white semolina porridge with milk and a melting pat of butter",
    "millet_porridge": "bowl of yellow millet porridge cooked in milk with butter",
    "druzhba_porridge": "bowl of porridge made of rice and yellow millet cooked in milk, with butter",
    "omelet_broccoli": "omelette with broccoli florets, slice of bread",
    "egg_tomato_toasts": "toasts with poached eggs and sliced fresh tomatoes",
    "oat_banana_pancakes": ("rustic homemade oatmeal banana fritters: small thick uneven patties with clearly visible "
                            "whole rolled oat flakes in the texture, coarse and bumpy surface, golden-brown edges, "
                            "a few fresh banana slices on the side, not smooth flour pancakes, no syrup"),
    "chicken_sandwich": "sandwiches with sliced boiled chicken breast, cheese and cucumber",
    "yogurt_fruit": "bowl of natural yogurt with diced apple, banana slices and rolled oats",
    "french_toast": "golden sweet French toast slices fried in butter",
    "tuna_toasts": "open sandwiches with tuna and chopped boiled egg spread, cucumber slices on top",
    "breast_basmati_salad": "sliced pan-seared chicken breast with fluffy basmati rice and iceberg lettuce salad with cherry tomatoes",
    "breast_buckwheat": "sliced pan-seared chicken breast with buckwheat groats and fresh cucumber slices",
    "meatballs_tomato_rice": "chicken meatballs in tomato sauce with fluffy basmati rice",
    "meatballs_tomato_buckwheat": "chicken meatballs in tomato sauce with buckwheat groats",
    "chicken_noodle_soup": "bowl of clear chicken noodle soup with potato, carrot and pieces of chicken",
    "shchi": "bowl of Russian shchi: fresh cabbage soup with potatoes, carrot, chicken, dollop of sour cream",
    "lentil_soup": "bowl of orange lentil and tomato soup, slice of bread",
    "oven_wings": "oven-baked chicken wings with roasted potato wedges and cucumber",
    "pollock_oven": "baked white fish fillet on sliced potatoes and carrots with sour cream",
    "buckwheat_kupech": "buckwheat stewed with chicken pieces, carrot, onion and a little tomato",
    "plov_basmati": "chicken plov: basmati rice with chicken pieces, julienned carrots and whole garlic",
    "pasta_chicken_tomato": "pasta with chicken pieces in tomato sauce sprinkled with grated cheese",
    "cottage_casserole": "square slices of Russian cottage cheese casserole zapekanka with golden top and sour cream",
    "lazy_golubtsy": "lazy cabbage rolls: oval patties of chicken, cabbage and rice stewed in tomato and sour cream sauce",
    "iceberg_feta_chicken": "salad of iceberg lettuce, cherry tomatoes, cucumber, feta cubes and sliced chicken breast, bread on the side",
    "chicken_stew_veg": "chicken thighs stewed with potatoes, carrots and mixed vegetables",
    "oven_omelet_veg": "oven-baked omelette with mixed vegetables and melted cheese, cut into squares",
    "chicken_cutlets_mash": "pan-fried chicken cutlets with creamy mashed potatoes",
    "turkey_buckwheat_broccoli": "turkey breast pieces with buckwheat groats and steamed broccoli",
    "turkey_stew_potato": "turkey stewed with potatoes and carrots in sour cream sauce",
    "breast_oven_veg": "chicken breast baked with zucchini, potatoes and carrots",
    "zucchini_chicken_ragout": "zucchini and chicken vegetable ragout with tomatoes and carrots",
    "breast_salad_potato": "sliced chicken breast with boiled potatoes and cucumber tomato salad with sour cream",
    "chicken_creamy_pasta": "pasta with chicken in creamy sour cream sauce with grated cheese",
    "broccoli_soup": "bowl of green broccoli cream soup with croutons",
    "borsch": "bowl of red Russian borscht with beetroot, cabbage, chicken and a dollop of sour cream",
    "bean_soup": "bowl of bean soup with potatoes, carrot and chicken in light tomato broth",
    "beef_pasta_tomato": "pasta with ground beef and tomato sauce",
    "pollock_tomato_rice": "white fish fillet stewed in tomato sauce with carrot, served with rice",
    "fish_cutlets_mash": "golden fish cutlets with creamy mashed potatoes",
    "lentils_chicken_veg": "brown lentils stewed with chicken breast pieces, carrots and tomatoes",
    "turkey_basmati_salad": "sliced pan-seared turkey breast with basmati rice and iceberg lettuce with cucumber",
    "steam_cutlets_buckwheat": "pale steamed chicken cutlets with buckwheat groats and cucumber slices",
    "meatball_soup": "bowl of clear soup with small chicken meatballs, potato, carrot and rice",
    "mushroom_soup": "bowl of champignon mushroom soup with potatoes and a dollop of sour cream",
    "veg_peas_soup": "bowl of vegetable soup with chicken, potatoes, carrot and green peas",
    "turkey_goulash_pasta": "turkey goulash in creamy tomato sauce served with pasta",
    "breast_mushrooms_rice": "chicken and champignon mushrooms in sour cream sauce with rice",
    "hake_oven_veg": "baked hake fillet with zucchini, bell pepper and potato wedges",
    "hake_mash": "steamed white fish fillet with mashed potatoes",
    "rice_chicken_veg": "rice with chicken pieces, red bell pepper and green peas",
    "stewed_cabbage_chicken": "Russian stewed cabbage with chicken and potatoes",
    "stuffed_peppers": "bell peppers stuffed with chicken and rice stewed in tomato sauce, sour cream",
    "broccoli_chicken_pasta": "pasta with chicken and broccoli in creamy sauce with cheese",
    "buckwheat_mushrooms_chicken": "buckwheat with chicken pieces and fried champignon mushrooms",
    "turkey_veg_rice": "rice with turkey pieces, bell pepper, zucchini and carrot",
    "salmon_rice_broccoli": "baked pink salmon fillet with rice and steamed broccoli",
    "salmon_foil_veg": "pink salmon baked in foil with zucchini and carrot, roasted potatoes",
    "ukha": "bowl of Russian ukha: clear fish soup with pink salmon pieces, potatoes, carrot and millet, slice of bread",
    "cod_sourcream_rice": "cod fillet stewed in sour cream sauce with carrot, served with rice",
    "cod_cutlets_buckwheat": "golden cod fish cutlets with buckwheat groats and cucumber",
    "tuna_pasta_tomato": "pasta with tuna in tomato sauce with grated cheese",
    "tuna_salad_potato": "warm salad of tuna, boiled potatoes, boiled egg halves, iceberg lettuce and cucumber",
    "mackerel_oven_potato": "oven-baked mackerel pieces with potatoes and onion, cucumber slices",
    "cottage_berries": "bowl of crumbly cottage cheese mixed with plain yogurt topped with thawed mixed red berries and their juice",
    "oatmeal_berries": "bowl of creamy oatmeal porridge with milk topped with red currants, cherries and blueberries",
    "lavash_omelet_roll": "thin lavash flatbread rolled with omelette, melted cheese and diced tomato, cut into slices showing the spiral",
    "corn_omelet": "fluffy omelette with sweet corn kernels and green peas, two slices of bread and three tangerines beside the plate",
    "kefir_oats_berries": "glass jar of overnight oats soaked in kefir with berries and banana slices on top",
    "toasts_cottage_tomato": "toasted bread slices spread with white cottage cheese and topped with tomato rounds",
    "egg_muffins": "six baked egg muffins with broccoli, red bell pepper and melted cheese",
    "baked_oatmeal": "square portions of baked oatmeal with apple pieces and dark berries, golden top",
    "turkey_meatballs_bulgur": "meatballs in tomato sauce served with fluffy bulgur wheat",
    "bulgur_chicken_veg": "bulgur wheat with chicken pieces, diced zucchini, red bell pepper and carrot",
    "liver_buckwheat": "chicken liver pieces in creamy sour cream sauce with onions served with buckwheat",
    "liver_mash": "pan-fried chicken liver with caramelized onions and carrot next to mashed potatoes",
    "drumsticks_oven_potato": "roasted golden chicken drumsticks with baked potato wedges and carrots",
    "drumsticks_rice_peas": "braised chicken drumsticks with rice, carrots and green peas",
    "beef_goulash_buckwheat": "Russian beef goulash, tender beef cubes in thick red-brown gravy, with buckwheat",
    "beef_stew_potato": "beef stew with large potato chunks and carrots in a rich gravy",
    "pork_oven_veg": "roasted pork tenderloin medallions with baked potatoes, zucchini and red bell pepper",
    "pork_stroganoff": "pork stroganoff, thin pork strips in creamy sour cream sauce with onions, served with pasta",
    "cauliflower_chicken_bake": "slice of baked cauliflower and chicken casserole with golden melted cheese crust",
    "green_beans_chicken": "stir-fried chicken strips with green beans served with white rice",
    "lavash_chicken_bake": "baked lavash rolls stuffed with chicken, tomato and melted cheese, cucumber sticks on the side",
    "turkey_mince_pasta": "whole wheat pasta with ground turkey tomato sauce",
    "corn_chicken_soup": "bowl of clear chicken soup with sweet corn, rice, potato and carrot",
    "cauliflower_soup": "bowl of creamy white cauliflower soup with croutons",
    "fish_bulgur_veg": "white fish fillet braised with zucchini and bell pepper served with bulgur",
    "fish_cauliflower_bake": "baked white fish with cauliflower and potato slices under melted cheese",
    "stuffed_zucchini": "zucchini boats stuffed with ground turkey and rice, baked with tomato and cheese",
    "potato_mince_bake": "slice of layered mashed potato and ground meat casserole with cheese crust",
    "navy_pasta": "Russian makarony po-flotski: pasta mixed with fried ground meat and onion, cucumber slices on the side",
    "chicken_beans_stew": "chicken thighs stewed with red beans, sweet corn, bell pepper and tomatoes",
    "turkey_cutlets_cauliflower": "two turkey cutlets with mashed potato and cauliflower puree",
    "liver_cutlets_rice": "small pan-fried chicken liver fritters with rice and cucumber slices",
}


def env_vars() -> dict:
    env = {}
    f = photos.BASE / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def generate(client: httpx.Client, account: str, token: str, prompt: str, seed: int = 0) -> bytes:
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{MODEL}"
    for attempt in range(4):
        r = client.post(url, headers={"Authorization": f"Bearer {token}"},
                        json={"prompt": prompt, "steps": 4}, timeout=120)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code in (401, 403):
            sys.exit("Cloudflare отказал в доступе: проверьте CF_ACCOUNT_ID и права токена (Workers AI).")
        data = r.json()
        if not data.get("success", True) or "result" not in data:
            raise RuntimeError(str(data.get("errors") or data)[:300])
        return base64.b64decode(data["result"]["image"])
    raise RuntimeError("Cloudflare не ответил после нескольких попыток")


def add_generated(key: str, data: bytes, prompt: str, make_default: bool) -> int:
    photos.AUTO.mkdir(parents=True, exist_ok=True)
    cr = photos.load_credits()
    entry = cr.setdefault(key, {"cands": [], "idx": None})
    n = sum(1 for c in entry["cands"] if c.get("local")) + 1
    name = f"{key}.gen{n}.img"
    (photos.AUTO / name).write_bytes(data)
    entry["cands"].append({"title": f"Сгенерировано: {prompt[:80]}", "thumb": "", "page": "", "local": name,
                           "author": "FLUX.1 [schnell] (Cloudflare Workers AI)", "license": "иллюстрация"})
    idx = len(entry["cands"]) - 1
    if make_default and photos.default_idx(key) is None:
        entry["idx"] = idx
    photos.save_credits(cr)
    return idx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--default", action="store_true")
    ap.add_argument("--again", action="store_true", help="генерировать и там, где картинка уже есть")
    ap.add_argument("--use-generated", action="store_true")
    a = ap.parse_args()
    if a.use_generated:
        cr = photos.load_credits()
        n = 0
        for v in cr.values():
            gens = [i for i, c in enumerate(v.get("cands", [])) if c.get("local")]
            if gens:
                v["idx"] = gens[-1]
                n += 1
        photos.save_credits(cr)
        print(f"Сгенерированные картинки стали основными у {n} блюд")
        return
    env = env_vars()
    account, token = env.get("CF_ACCOUNT_ID"), env.get("CF_API_TOKEN")
    if not account or not token:
        sys.exit("Нет CF_ACCOUNT_ID / CF_API_TOKEN в .env")
    only = {k.strip() for k in (a.only or "").split(",") if k.strip()}
    keys = [r["key"] for r in RECIPES if not only or r["key"] in only]
    ok = fail = 0
    with httpx.Client() as client:
        for k in keys:
            have = [c for c in (photos.load_credits().get(k) or {}).get("cands", []) if c.get("local")]
            if have and not a.again and not only:
                continue
            prompt = f"{DISH.get(k, k)}, {STYLE}"
            for _ in range(max(1, a.n)):
                try:
                    data = generate(client, account, token, prompt, random.randint(1, 10**9))
                    if not photos.sniff(data):
                        raise RuntimeError("ответ не похож на картинку")
                    add_generated(k, data, DISH.get(k, k), a.default)
                    ok += 1
                    print(f"  {k}: готово", flush=True)
                except (httpx.HTTPError, RuntimeError, ValueError) as e:
                    fail += 1
                    print(f"  {k}: ошибка — {e}", flush=True)
                time.sleep(1)
    print(f"Готово: сгенерировано {ok}, ошибок {fail}")


if __name__ == "__main__":
    main()
