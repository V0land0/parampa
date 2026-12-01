#!/usr/bin/env python3
"""
Проверка, какие сети доставки продуктов отвечают с этого сервера без капчи и антибот-защиты.
Ничего не обходит: один обычный запрос к главной странице и к поиску, затем отчёт.

  python check_stores.py
"""
import re
import time

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
# сеть: (главная, страница поиска «гречка»)
SITES = {
    "Лента":          ("https://lenta.com/", "https://lenta.com/search/?searchText=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Ашан":           ("https://www.auchan.ru/", "https://www.auchan.ru/search/?q=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Metro":          ("https://online.metro-cc.ru/", "https://online.metro-cc.ru/search?q=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Дикси":          ("https://dixy.ru/", "https://dixy.ru/catalog/search/?q=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Утконос":        ("https://www.utkonos.ru/", "https://www.utkonos.ru/search/%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "О'КЕЙ":          ("https://www.okeydostavka.ru/", "https://www.okeydostavka.ru/msk/search?query=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Глобус":         ("https://online.globus.ru/", "https://online.globus.ru/search/?q=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Spar":           ("https://myspar.ru/", "https://myspar.ru/search/?q=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Мираторг":       ("https://shop.miratorg.ru/", "https://shop.miratorg.ru/search/?q=%D0%B3%D1%80%D0%B5%D1%87%D0%BA%D0%B0"),
    "Верный":         ("https://www.verno-info.ru/", "https://www.verno-info.ru/"),
    "Пятёрочка":      ("https://5ka.ru/", "https://5ka.ru/"),
    "Перекрёсток":    ("https://www.perekrestok.ru/", "https://www.perekrestok.ru/"),
    "Самокат":        ("https://samokat.ru/", "https://samokat.ru/"),
    "Яндекс Лавка":   ("https://lavka.yandex.ru/", "https://lavka.yandex.ru/"),
    "Купер":          ("https://kuper.ru/", "https://kuper.ru/"),
}
BLOCK = re.compile(r"captcha|showcaptcha|qrator|ddos-guard|servicepipe|variti|проверьте vpn|access denied|"
                   r"robot|антибот|enable javascript|cf-chl|attention required", re.I)


def probe(client: httpx.Client, url: str) -> str:
    try:
        r = client.get(url, timeout=15)
    except httpx.HTTPError as e:
        return f"нет связи ({type(e).__name__})"
    text = r.text[:200_000]
    if r.status_code in (401, 403, 429, 503) or BLOCK.search(text[:20_000]):
        return f"{r.status_code}, похоже на защиту от ботов"
    hint = "есть цены" if re.search(r"\d+[.,]?\d*\s*(₽|руб)", text) else "цен в HTML нет (нужен API)"
    return f"{r.status_code}, {len(r.content) // 1024} КБ, {hint}"


def main() -> None:
    with httpx.Client(headers={"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"}, follow_redirects=True) as c:
        for name, (home, search) in SITES.items():
            print(f"{name:14} главная: {probe(c, home)}")
            if search != home:
                print(f"{'':14} поиск:   {probe(c, search)}")
            time.sleep(1)


if __name__ == "__main__":
    main()
