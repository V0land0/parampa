"""
Рисованные иллюстрации блюд (SVG) — собираются из ингредиентов рецепта.
Своё фото блюда можно загрузить на странице рецепта — тогда показывается оно.
"""
import hashlib
import math
import random

W, H = 320, 200
CX, CY = 160, 102

SOUP_COLORS = {
    "borsch": "#B8323A", "shchi": "#E9B864", "lentil_soup": "#D9822B", "broccoli_soup": "#9BBE5C",
    "bean_soup": "#C7713F", "mushroom_soup": "#D8BE8E", "ukha": "#EBC872", "meatball_soup": "#EBC872",
    "chicken_noodle_soup": "#EFCB6A", "veg_peas_soup": "#E8C66C",
}
PORRIDGE = {"semolina": "#F6EEDB", "millet": "#F3D36B", "rice": "#F7F3EA", "buckwheat": "#9A6A43",
            "oats": "#E6D3AE"}
PANCAKES = {"syrniki", "bliny", "kefir_pancakes", "oat_banana_pancakes", "lazy_vareniki"}
TOASTS = {"cheese_toasts", "egg_tomato_toasts", "chicken_sandwich", "french_toast", "tuna_toasts"}
EGGS = {"omelet", "omelet_broccoli", "oven_omelet_veg", "eggs_soft"}
BOWLS = {"yogurt_oats_banana", "yogurt_fruit", "cottage_banana"}


class Art:
    def __init__(self, key: str):
        self.rng = random.Random(int(hashlib.md5(key.encode()).hexdigest()[:8], 16))
        self.parts: list[str] = []

    def add(self, s: str):
        self.parts.append(s)

    def r(self, a, b):
        return self.rng.uniform(a, b)

    def scatter(self, cx, cy, rad, n, fn):
        for _ in range(n):
            a, d = self.r(0, 2 * math.pi), rad * math.sqrt(self.r(0, 1))
            fn(cx + d * math.cos(a), cy + d * math.sin(a))

    # --- кусочки
    def dot(self, x, y, r, c, op=1):
        self.add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{c}" opacity="{op}"/>')

    def grains(self, cx, cy, rad, base, grain, n=70, size=(2.2, 1.1)):
        self.add(f'<circle cx="{cx}" cy="{cy}" r="{rad}" fill="{base}"/>')
        def g(x, y):
            a = self.r(0, 180)
            self.add(f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="{size[0]}" ry="{size[1]}" fill="{grain}" '
                     f'transform="rotate({a:.0f} {x:.1f} {y:.1f})"/>')
        self.scatter(cx, cy, rad - 3, n, g)

    def pasta(self, cx, cy, rad, color="#E8BE55"):
        self.add(f'<circle cx="{cx}" cy="{cy}" r="{rad}" fill="#F2D27E"/>')
        for _ in range(14):
            x, y = cx + self.r(-rad * .7, rad * .7), cy + self.r(-rad * .7, rad * .7)
            dx, dy = self.r(-16, 16), self.r(-16, 16)
            self.add(f'<path d="M{x:.0f} {y:.0f} q{dx:.0f} {dy:.0f} {dx * 2:.0f} 0" stroke="{color}" '
                     f'stroke-width="4" fill="none" stroke-linecap="round"/>')

    def mash(self, cx, cy, rad):
        self.add(f'<circle cx="{cx}" cy="{cy}" r="{rad}" fill="#F3E3AE"/>')
        for i in range(3):
            self.add(f'<circle cx="{cx}" cy="{cy}" r="{rad * (0.75 - i * 0.22):.0f}" fill="none" '
                     f'stroke="#E5CF8C" stroke-width="2"/>')
        self.add(f'<rect x="{cx - 6}" y="{cy - 6}" width="12" height="10" rx="2" fill="#F7E07A"/>')

    def wedges(self, cx, cy, rad, color="#E3B34F"):
        for _ in range(7):
            x, y = cx + self.r(-rad * .6, rad * .6), cy + self.r(-rad * .6, rad * .6)
            a = self.r(0, 180)
            self.add(f'<path d="M{x - 12:.0f} {y:.0f} a12 9 0 0 1 24 0 z" fill="{color}" stroke="#C99536" '
                     f'stroke-width="1.5" transform="rotate({a:.0f} {x:.0f} {y:.0f})"/>')

    def fillets(self, cx, cy, n, fill, stripe=None, w=34, h=20):
        for i in range(n):
            x, y = cx + (i - (n - 1) / 2) * w * 0.55, cy + self.r(-4, 4)
            a = self.r(-25, 25)
            self.add(f'<g transform="rotate({a:.0f} {x:.0f} {y:.0f})">'
                     f'<rect x="{x - w / 2:.0f}" y="{y - h / 2:.0f}" width="{w}" height="{h}" rx="{h / 2:.0f}" '
                     f'fill="{fill}" stroke="#00000018"/>')
            if stripe:
                for k in (-8, 0, 8):
                    self.add(f'<line x1="{x + k - 4:.0f}" y1="{y - 7:.0f}" x2="{x + k + 4:.0f}" y2="{y + 7:.0f}" '
                             f'stroke="{stripe}" stroke-width="2.5" stroke-linecap="round"/>')
            self.add('</g>')

    def balls(self, cx, cy, n, fill, r=10, oval=False):
        for i in range(n):
            a = 2 * math.pi * i / n + self.r(0, .4)
            d = 0 if n == 1 else 15 + self.r(0, 4)
            x, y = cx + d * math.cos(a), cy + d * math.sin(a)
            rx, ry = (r * 1.5, r) if oval else (r, r)
            self.add(f'<ellipse cx="{x:.0f}" cy="{y:.0f}" rx="{rx}" ry="{ry}" fill="{fill}" stroke="#5B3420" '
                     f'stroke-width="1"/><ellipse cx="{x - 3:.0f}" cy="{y - 3:.0f}" rx="{rx / 3:.0f}" '
                     f'ry="{ry / 3:.0f}" fill="#FFFFFF" opacity=".18"/>')

    def wings(self, cx, cy):
        for i in range(4):
            x, y = cx + (i % 2) * 26 - 13, cy + (i // 2) * 22 - 11
            a = self.r(0, 180)
            self.add(f'<g transform="rotate({a:.0f} {x} {y})"><ellipse cx="{x}" cy="{y}" rx="16" ry="9" '
                     f'fill="#C4692E"/><ellipse cx="{x + 13}" cy="{y}" rx="5" ry="6" fill="#B35A25"/></g>')

    def fish(self, cx, cy, fill, line="#E2C9B3", n=2):
        for i in range(n):
            x, y = cx + (i - (n - 1) / 2) * 30, cy + self.r(-4, 4)
            self.add(f'<g transform="rotate({self.r(-20, 20):.0f} {x:.0f} {y:.0f})">'
                     f'<path d="M{x - 24:.0f} {y:.0f} q24 -18 48 0 q-24 18 -48 0z" fill="{fill}" stroke="#00000015"/>')
            for k in (-10, 0, 10):
                self.add(f'<path d="M{x + k:.0f} {y - 7:.0f} q4 7 0 14" stroke="{line}" stroke-width="1.5" fill="none"/>')
            self.add('</g>')

    def sauce(self, cx, cy, rad, color="#C8402E"):
        self.add(f'<circle cx="{cx}" cy="{cy}" r="{rad}" fill="{color}" opacity=".85"/>')

    def dollop(self, x, y, r=9):
        self.add(f'<circle cx="{x}" cy="{y}" r="{r}" fill="#FFFDF6" stroke="#EDE6D3"/>'
                 f'<circle cx="{x - 2}" cy="{y - 2}" r="{r / 2.5:.0f}" fill="#FFFFFF"/>')

    def veg(self, k, cx, cy, rad):
        R = self.r
        if k == "iceberg":
            self.scatter(cx, cy, rad, 7, lambda x, y: self.add(
                f'<ellipse cx="{x:.0f}" cy="{y:.0f}" rx="13" ry="9" fill="#A8D277" stroke="#86B85A" '
                f'transform="rotate({R(0, 180):.0f} {x:.0f} {y:.0f})"/>'))
        elif k == "cherry":
            self.scatter(cx, cy, rad * .8, 4, lambda x, y: self.dot(x, y, 6, "#D7372F") or self.dot(x - 2, y - 2, 1.8, "#FFFFFF", .5))
        elif k == "tomato":
            self.scatter(cx, cy, rad * .8, 3, lambda x, y: self.add(
                f'<circle cx="{x:.0f}" cy="{y:.0f}" r="9" fill="#E04B3A"/><circle cx="{x:.0f}" cy="{y:.0f}" r="5" fill="#F07A5E"/>'))
        elif k == "cucumber":
            self.scatter(cx, cy, rad * .8, 5, lambda x, y: self.add(
                f'<circle cx="{x:.0f}" cy="{y:.0f}" r="7.5" fill="#5E9B3C"/><circle cx="{x:.0f}" cy="{y:.0f}" r="6" fill="#D5EBAE"/>'))
        elif k == "broccoli":
            self.scatter(cx, cy, rad * .8, 5, lambda x, y: self.add(
                f'<rect x="{x - 2:.0f}" y="{y:.0f}" width="4" height="8" fill="#9CC46A"/>'
                f'<circle cx="{x - 4:.0f}" cy="{y:.0f}" r="5" fill="#3E8E41"/><circle cx="{x + 4:.0f}" cy="{y:.0f}" r="5" fill="#3E8E41"/>'
                f'<circle cx="{x:.0f}" cy="{y - 4:.0f}" r="5.5" fill="#4FA052"/>'))
        elif k == "zucchini":
            self.scatter(cx, cy, rad * .8, 4, lambda x, y: self.add(
                f'<path d="M{x - 9:.0f} {y:.0f} a9 9 0 0 1 18 0z" fill="#DCEBB0" stroke="#5D8B3A" stroke-width="2"/>'))
        elif k == "carrot":
            self.scatter(cx, cy, rad * .8, 6, lambda x, y: self.add(
                f'<rect x="{x - 3:.0f}" y="{y - 3:.0f}" width="6" height="6" rx="1" fill="#EE8A2C"/>'))
        elif k == "bell_pepper":
            self.scatter(cx, cy, rad * .8, 6, lambda x, y: self.add(
                f'<rect x="{x - 8:.0f}" y="{y - 2:.0f}" width="16" height="4" rx="2" fill="{self.rng.choice(["#E5432C", "#F2C230"])}" '
                f'transform="rotate({R(0, 180):.0f} {x:.0f} {y:.0f})"/>'))
        elif k == "green_peas":
            self.scatter(cx, cy, rad * .8, 14, lambda x, y: self.dot(x, y, 2.8, "#6DBE45"))
        elif k == "mushrooms":
            self.scatter(cx, cy, rad * .8, 4, lambda x, y: self.add(
                f'<path d="M{x - 8:.0f} {y:.0f} a8 7 0 0 1 16 0z" fill="#D8C3A5"/>'
                f'<rect x="{x - 2.5:.0f}" y="{y:.0f}" width="5" height="6" fill="#EFE3CF"/>'))
        elif k == "frozen_veg":
            for k2 in ("carrot", "green_peas", "bell_pepper"):
                self.veg(k2, cx, cy, rad)
        elif k == "cabbage":
            self.scatter(cx, cy, rad * .8, 10, lambda x, y: self.add(
                f'<path d="M{x - 8:.0f} {y:.0f} q8 -5 16 0" stroke="#CFE0A2" stroke-width="3" fill="none"/>'))
        elif k == "feta":
            self.scatter(cx, cy, rad * .7, 5, lambda x, y: self.add(
                f'<rect x="{x - 4:.0f}" y="{y - 4:.0f}" width="8" height="8" rx="1.5" fill="#FBFAF4" stroke="#E5E1D3"/>'))
        elif k == "cheese":
            self.scatter(cx, cy, rad * .7, 10, lambda x, y: self.add(
                f'<rect x="{x - 4:.0f}" y="{y - 1:.0f}" width="8" height="2.5" rx="1" fill="#F4C84A" '
                f'transform="rotate({R(0, 180):.0f} {x:.0f} {y:.0f})"/>'))
        elif k == "banana":
            self.scatter(cx, cy, rad * .8, 5, lambda x, y: self.add(
                f'<circle cx="{x:.0f}" cy="{y:.0f}" r="7" fill="#F7E3A0" stroke="#E9CB70"/>'))
        elif k == "apple":
            self.scatter(cx, cy, rad * .8, 4, lambda x, y: self.add(
                f'<path d="M{x - 9:.0f} {y:.0f} a9 9 0 0 1 18 0z" fill="#F4E1AE" stroke="#C83B2C" stroke-width="2.5"/>'))
        elif k == "beet":
            self.scatter(cx, cy, rad * .8, 8, lambda x, y: self.add(
                f'<rect x="{x - 6:.0f}" y="{y - 1.5:.0f}" width="12" height="3" rx="1.5" fill="#7A1F3A"/>'))
        elif k == "potato":
            self.scatter(cx, cy, rad * .8, 6, lambda x, y: self.add(
                f'<rect x="{x - 4:.0f}" y="{y - 4:.0f}" width="8" height="8" rx="2" fill="#F1DE9C"/>'))

    # --- целиком
    def svg(self, bg: str) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img">'
                f'<rect width="{W}" height="{H}" fill="{bg}"/>'
                f'<circle cx="{CX + 4}" cy="{CY + 6}" r="88" fill="#00000012"/>'
                + "".join(self.parts) + '</svg>')


def plate(a: Art, deep=False):
    a.add(f'<circle cx="{CX}" cy="{CY}" r="86" fill="#FFFFFF" stroke="#E4E0D6" stroke-width="2"/>')
    a.add(f'<circle cx="{CX}" cy="{CY}" r="{64 if deep else 68}" fill="{"#F2EFE8" if deep else "#FBFAF7"}" '
          f'stroke="#EEEAE1" stroke-width="2"/>')


def protein(a: Art, ing: dict, key: str, cx, cy):
    if "chicken_wings" in ing:
        a.wings(cx, cy)
    elif "chicken_mince" in ing or "beef_mince" in ing:
        if "cutlet" in key:
            a.balls(cx, cy, 2, "#A8683F" if "steam" not in key else "#D9B48B", r=11, oval=True)
        elif "golubtsy" in key:
            a.balls(cx, cy, 3, "#D8B07E", r=10, oval=True)
        elif "beef" in key:
            a.scatter(cx, cy, 18, 18, lambda x, y: a.dot(x, y, 3.2, "#6E3B25"))
        else:
            a.balls(cx, cy, 4, "#A0623A", r=9)
    elif "chicken_fillet" in ing or "turkey" in ing:
        a.fillets(cx, cy, 3, "#E8C9A0" if "chicken_fillet" in ing else "#E7CBAE", "#B98552")
    elif "chicken_thigh" in ing:
        a.balls(cx, cy, 3, "#C47B3E", r=11, oval=True)
    elif "pink_salmon" in ing:
        a.fish(cx, cy, "#F29E7A", "#F8C8B0")
    elif "mackerel" in ing:
        a.fish(cx, cy, "#9EB0B9", "#6E8590")
    elif "tuna_can" in ing:
        a.scatter(cx, cy, 16, 12, lambda x, y: a.dot(x, y, 4, "#C9A27E"))
    elif {"pollock", "hake", "cod"} & set(ing):
        if "cutlet" in key:
            a.balls(cx, cy, 2, "#D9B07A", r=11, oval=True)
        else:
            a.fish(cx, cy, "#F6E9DC")
    elif "eggs" in ing:
        for i in range(2):
            x = cx + i * 22 - 11
            a.add(f'<ellipse cx="{x}" cy="{cy}" rx="11" ry="9" fill="#FFFFFF" stroke="#EAE4D5"/>'
                  f'<circle cx="{x}" cy="{cy}" r="5" fill="#F5B731"/>')


def dish_svg(rec: dict) -> str:
    key, ing = rec["key"], rec["ing"]
    a = Art(key)
    bg = "#F4EEE3" if rec["meal"] == "breakfast" else "#E9F0E6"
    if "soup" in rec["tags"]:
        bg = "#F3EBDD"
        plate(a, deep=True)
        a.add(f'<circle cx="{CX}" cy="{CY}" r="62" fill="{SOUP_COLORS.get(key, "#E8C66C")}"/>')
        for k in ("potato", "carrot", "beet", "cabbage", "green_peas", "mushrooms", "broccoli"):
            if k in ing and key != "broccoli_soup":
                a.veg(k, CX, CY, 46)
        if "pasta" in ing:
            for _ in range(10):
                x, y = CX + a.r(-40, 40), CY + a.r(-40, 40)
                a.add(f'<path d="M{x:.0f} {y:.0f} q6 6 12 0" stroke="#F6DB8A" stroke-width="2.5" fill="none"/>')
        if "chicken_mince" in ing:
            a.balls(CX, CY, 5, "#C79A6B", r=7)
        if "pink_salmon" in ing:
            a.scatter(CX, CY, 35, 5, lambda x, y: a.add(
                f'<rect x="{x - 6:.0f}" y="{y - 5:.0f}" width="12" height="10" rx="3" fill="#F4A786"/>'))
        if "beans_can" in ing:
            a.scatter(CX, CY, 42, 12, lambda x, y: a.add(f'<ellipse cx="{x:.0f}" cy="{y:.0f}" rx="4.5" ry="3" fill="#8E3B26"/>'))
        if "lentils" in ing:
            a.scatter(CX, CY, 45, 40, lambda x, y: a.dot(x, y, 2, "#B5561E"))
        if "sourcream" in ing:
            a.dollop(CX + 8, CY - 6, 11)
        a.scatter(CX, CY, 50, 14, lambda x, y: a.dot(x, y, 1.6, "#4C8C3A"))
        return a.svg(bg)
    if key in PANCAKES:
        plate(a)
        col = {"syrniki": "#E2A75A", "lazy_vareniki": "#F3E9D2", "bliny": "#EDC077"}.get(key, "#D9984C")
        if key == "bliny":
            for i in range(4):
                a.add(f'<path d="M{CX - 40 + i * 6} {CY + 20 - i * 6} l50 -45 a50 50 0 0 1 25 55z" fill="{col}" '
                      f'stroke="#C98E3E" stroke-width="1.5"/>')
        elif key == "lazy_vareniki":
            a.scatter(CX, CY, 40, 9, lambda x, y: a.add(
                f'<rect x="{x - 8:.0f}" y="{y - 6:.0f}" width="16" height="12" rx="5" fill="{col}" stroke="#E0D2B2"/>'))
        else:
            for i in range(5):
                ang = 2 * math.pi * i / 5
                a.add(f'<circle cx="{CX + 30 * math.cos(ang):.0f}" cy="{CY + 30 * math.sin(ang):.0f}" r="20" '
                      f'fill="{col}" stroke="#B9782F" stroke-width="2"/>')
        if "banana" in ing:
            a.veg("banana", CX, CY, 20)
        if "sourcream" in ing:
            a.dollop(CX, CY, 13)
        return a.svg(bg)
    if key in TOASTS:
        plate(a)
        for i, (dx, dy) in enumerate([(-28, -14), (24, 12)]):
            x, y = CX + dx, CY + dy
            a.add(f'<rect x="{x - 30}" y="{y - 26}" width="60" height="52" rx="12" fill="#D9A55B" '
                  f'transform="rotate({-10 + i * 18} {x} {y})"/>'
                  f'<rect x="{x - 25}" y="{y - 21}" width="50" height="42" rx="9" fill="#F3DDAE" '
                  f'transform="rotate({-10 + i * 18} {x} {y})"/>')
            if "cheese" in ing:
                a.add(f'<rect x="{x - 20}" y="{y - 16}" width="40" height="32" rx="3" fill="#F4C84A" '
                      f'transform="rotate({-10 + i * 18} {x} {y})"/>')
            if "chicken_fillet" in ing:
                a.fillets(x, y, 1, "#EAD0AA", w=36, h=16)
            if "tuna_can" in ing:
                a.scatter(x, y, 14, 8, lambda px, py: a.dot(px, py, 3.5, "#D2AE89"))
            if key == "egg_tomato_toasts":
                a.add(f'<ellipse cx="{x}" cy="{y}" rx="15" ry="12" fill="#FFFFFF"/><circle cx="{x}" cy="{y}" r="6" fill="#F2A81D"/>')
        for k in ("cucumber", "tomato"):
            if k in ing:
                a.veg(k, CX + 40, CY - 40, 12)
        return a.svg(bg)
    if key in EGGS:
        plate(a)
        if key == "eggs_soft":
            for i in range(3):
                x = CX - 30 + i * 30
                a.add(f'<ellipse cx="{x}" cy="{CY - 10}" rx="14" ry="11" fill="#FFFFFF" stroke="#E8E1CF"/>'
                      f'<circle cx="{x}" cy="{CY - 10}" r="7" fill="#F7B52C"/>')
            a.veg("cucumber", CX, CY + 30, 22)
        else:
            a.add(f'<path d="M{CX - 50} {CY + 10} q0 -45 50 -45 q55 0 52 40 q-5 30 -52 32 q-50 0 -50 -27z" '
                  f'fill="#F7D560" stroke="#E5B93A" stroke-width="2"/>')
            for k in ("tomato", "broccoli", "frozen_veg", "cheese"):
                if k in ing:
                    a.veg(k, CX, CY, 30)
        return a.svg(bg)
    if key in BOWLS:
        plate(a, deep=True)
        a.add(f'<circle cx="{CX}" cy="{CY}" r="60" fill="{"#FBF8F1" if "cottage" not in ing else "#FFFDF8"}"/>')
        if "cottage" in ing:
            a.scatter(CX, CY, 50, 40, lambda x, y: a.dot(x, y, 3, "#F1ECE0"))
        if "oats" in ing:
            a.scatter(CX - 20, CY + 15, 25, 25, lambda x, y: a.add(
                f'<ellipse cx="{x:.0f}" cy="{y:.0f}" rx="3.5" ry="2.5" fill="#D9C08F"/>'))
        for k in ("banana", "apple"):
            if k in ing:
                a.veg(k, CX + 15, CY - 10, 28)
        return a.svg(bg)
    if rec["meal"] == "breakfast":           # каши
        plate(a, deep=True)
        g = next((k for k in PORRIDGE if k in ing), "oats")
        a.grains(CX, CY, 60, PORRIDGE[g], "#FFFFFF" if g in ("rice", "semolina") else "#00000022", 60)
        if "butter" in ing:
            a.add(f'<rect x="{CX - 8}" y="{CY - 8}" width="16" height="13" rx="3" fill="#F7E07A" stroke="#E7C95A"/>')
        if "apple" in ing:
            a.veg("apple", CX + 20, CY + 10, 20)
        return a.svg(bg)
    if key == "cottage_casserole":
        plate(a)
        for i, (dx, dy) in enumerate([(-24, -8), (22, 10)]):
            a.add(f'<rect x="{CX + dx - 28}" y="{CY + dy - 22}" width="56" height="44" rx="6" fill="#F6E1A6" '
                  f'stroke="#D8A44C" stroke-width="4" transform="rotate({i * 12 - 6} {CX + dx} {CY + dy})"/>')
        a.dollop(CX + 40, CY - 35, 12)
        return a.svg(bg)

    # обычная тарелка: гарнир слева, основное справа, овощи сверху
    plate(a)
    side = (CX - 26, CY + 12, 36)
    if "basmati" in ing or "rice" in ing:
        a.grains(*side, "#F6F2E7", "#FFFFFF", 80, (2.6, 1.1))
    elif "buckwheat" in ing:
        a.grains(*side, "#7C5233", "#A47552", 90, (2.2, 1.6))
    elif "pasta" in ing:
        a.pasta(*side)
    elif "lentils" in ing:
        a.grains(*side, "#C46A2B", "#D88A4E", 90, (2, 2))
    elif "potato" in ing and ("milk" in ing or "mash" in key):
        a.mash(*side)
    elif "potato" in ing:
        a.wedges(*side)
    elif "cabbage" in ing:
        a.veg("cabbage", *side)
    elif "bread" in ing:
        a.add(f'<rect x="{side[0] - 22}" y="{side[1] - 18}" width="44" height="36" rx="9" fill="#D9A55B"/>'
              f'<rect x="{side[0] - 18}" y="{side[1] - 14}" width="36" height="28" rx="7" fill="#F3DDAE"/>')
    if "ctomato" in ing and "pasta" not in ing:
        a.sauce(CX + 26, CY + 4, 32)
    if "sourcream" in ing and "ctomato" not in ing and "soup" not in rec["tags"]:
        a.sauce(CX + 26, CY + 4, 30, "#FBF6EA")
    protein(a, ing, key, CX + 26, CY + 4)
    if "ctomato" in ing and "pasta" in ing:
        a.scatter(*side[:2], 26, 6, lambda x, y: a.dot(x, y, 5, "#C8402E", .85))
    vegs = [k for k in ("iceberg", "cherry", "cucumber", "tomato", "broccoli", "zucchini", "bell_pepper",
                        "green_peas", "mushrooms", "frozen_veg", "feta", "carrot", "cheese") if k in ing]
    for k in vegs[:3]:
        a.veg(k, CX + 4, CY - 36, 22)
    a.scatter(CX, CY, 55, 8, lambda x, y: a.dot(x, y, 1.5, "#4C8C3A"))
    return a.svg(bg)
