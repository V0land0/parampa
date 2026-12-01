#!/usr/bin/env python3
"""Разведка страницы магазина: где в HTML лежат товары и цены. Ничего не обходит.
   python inspect_store.py URL"""
import json
import re
import sys

import httpx

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def walk(o, path="", out=None, depth=0):
    """Найти в JSON объекты, похожие на товар: есть name/title и price."""
    out = [] if out is None else out
    if depth > 12 or len(out) >= 3:
        return out
    if isinstance(o, dict):
        keys = {k.lower() for k in o}
        if keys & {"name", "title"} and any("price" in k for k in keys):
            out.append((path, {k: o[k] for k in list(o)[:25] if not isinstance(o[k], (dict, list))}))
        for k, v in o.items():
            walk(v, f"{path}.{k}", out, depth + 1)
    elif isinstance(o, list):
        for i, v in enumerate(o[:50]):
            walk(v, f"{path}[{i}]", out, depth + 1)
    return out


def main(url: str) -> None:
    r = httpx.get(url, headers={"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"}, follow_redirects=True, timeout=20)
    t = r.text
    print(f"{r.status_code} {r.url} {len(t) // 1024} КБ")
    blobs = re.findall(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', t, re.S)
    blobs += re.findall(r'<script[^>]*type="application/(?:ld\+)?json"[^>]*>(.*?)</script>', t, re.S)
    blobs += re.findall(r'window\.__[A-Z_]+__\s*=\s*(\{.*?\});?\s*</script>', t, re.S)
    print(f"JSON-блоков: {len(blobs)}")
    for b in blobs[:10]:
        try:
            data = json.loads(b)
        except ValueError:
            continue
        for path, item in walk(data):
            print("  товар в JSON:", path[:120])
            print("   ", json.dumps(item, ensure_ascii=False)[:400])
    names = re.findall(r'class="([^"]*(?:product|card|item|goods)[^"]*)"', t, re.I)
    common = {}
    for n in names:
        common[n] = common.get(n, 0) + 1
    print("Частые классы карточек:", sorted(common.items(), key=lambda x: -x[1])[:8])
    for m in list(re.finditer(r"(\d[\d\s ]{0,6}(?:[.,]\d{1,2})?)\s*(?:₽|руб)", t))[:4]:
        s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t[max(0, m.start() - 300):m.end() + 50]))
        print("  цена в HTML: …", s[-200:])
    apis = sorted(set(re.findall(r'https?://[a-z0-9.-]*(?:api|gql|graphql)[a-z0-9./_-]*', t, re.I)))[:10]
    print("Адреса API в странице:", apis)


if __name__ == "__main__":
    main(sys.argv[1])
