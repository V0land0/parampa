"""Проверка разбора на реальных образцах ответов (без сети): python test_parsers.py"""
from collector import parse_pack, magnit_item, vkusvill_parse, matches
from ingredients import INGREDIENTS

ING = {i["key"]: i for i in INGREDIENTS}


def test_pack():
    cases = {
        "Гречневая крупа Агро-альянс Экстра 900г": (900, "g"),
        "Крупа Увелка Гречневая ядрица Экстра 5пак*80г": (400, "g"),
        "Молоко Простоквашино пастеризованное 2.5% 930мл": (930, "ml"),
        "Молоко 3,2% в бутылке, 900 мл": (900, "ml"),
        "Молоко ультрапастеризованное безлактозное Домик в Деревне 1.8% 950г": (950, "g"),
        "Картофель мытый фасованный, 2,5 кг": (2500, "g"),
        "Яйца куриные С1 10шт": (10, "pcs"),
        "Молоко Чабан отборное 3,4-4,5% канистра 1,85 л, 1.9 кг": (1900, "g"),
        "Масло подсолнечное 1л": (1000, "ml"),
        "Хлеб": None,
    }
    for text, want in cases.items():
        assert parse_pack(text) == want, (text, parse_pack(text), want)


def test_magnit():
    weighted = {"productId": "1", "name": "Картофель фасованный", "price": 12397, "quantity": 5400,
                "promotion": {"isPromotion": False, "oldPrice": None, "endDate": None},
                "weighted": {"isWeighted": True, "shelfWeight": 2480, "unitPrice": 4999}}
    o = magnit_item(weighted)
    assert (o.price, o.pack_qty, o.unit) == (123.97, 2480.0, "g")
    assert round(o.unit_price * 1000, 2) == 49.99          # совпадает с unitPrice сайта
    assert matches(ING["potato"], o)[0]

    promo = {"productId": "2", "name": "Гречневая крупа Агро-альянс Экстра 900г", "price": 9999, "quantity": 5,
             "promotion": {"isPromotion": True, "oldPrice": 12399, "endDate": "2026-12-08T23:59:59Z"},
             "weighted": {"isWeighted": False}}
    o = magnit_item(promo)
    assert (o.old_price, o.promo_until, o.pack_qty) == (123.99, "2026-12-08", 900)
    assert matches(ING["buckwheat"], o)[0]

    bags = dict(promo, name="Крупа Увелка Гречневая ядрица Экстра 5пак*80г")
    assert not matches(ING["buckwheat"], magnit_item(bags))[0]   # пакетики для варки отсекаем

    pic = dict(promo, gallery=[{"type": "IMAGE", "url": "https://images-foodtech.magnit.ru/x/rs:fit:416:416/plain/s3://a/b.jpeg@webp"}])
    assert magnit_item(pic).img.endswith("b.jpeg@webp")

    no_end = dict(promo, promotion={"isPromotion": True, "oldPrice": 9518, "endDate": "1970-01-01T00:00:00Z"})
    assert magnit_item(no_end).promo_until is None

    fries = dict(promo, name="Картофель фри Green Ribbon быстрозамороженный 700г")
    assert not matches(ING["potato"], magnit_item(fries))[0]

    milk_g = dict(promo, name="Молоко Простоквашино пастеризованное 2.5% 930мл")
    assert matches(ING["milk"], magnit_item(milk_g))[0]
    lactose = dict(promo, name="Молоко ультрапастеризованное безлактозное Домик в Деревне 1.8% 950г")
    assert not matches(ING["milk"], magnit_item(lactose))[0]


VV_HTML = """
<div class="ProductCard js-product-v-tizer" data-id="17699">
 <div class="ProductCard__price"><span class="Price subtitle">93 <span class="Currency"><span class="Currency__text">руб</span></span>/шт</span>
 <span class="js-datalayer-catalog-list-price hidden">93</span><span class="js-datalayer-catalog-list-price-old hidden">93</span></div>
 <a class="ProductCard__link js-product-detail-link" href="/goods/krupa-grechnevaya-yadritsa-17699/">
 <span class="js-product-v-tizer__title-text">Крупа гречневая ядрица, 900&nbsp;г</span>, <span class="ProductCard__linkWeight">900 г</span></a>
</div>
<div class="ProductCard" data-id="1713">
 <div class="ProductCard__price"><span class="Price">54 <span class="Currency__text">руб</span>/кг</span>
 <span class="js-datalayer-catalog-list-price hidden">54</span><span class="js-datalayer-catalog-list-price-old hidden">54</span></div>
 <a class="js-product-detail-link" href="/goods/kartofel-1713/"><span class="js-product-v-tizer__title-text">Картофель</span></a>
</div>
<div class="ProductCard" data-id="47752">
 <div class="ProductCard__price"><span class="Price">274 руб/кг</span>
 <span class="js-datalayer-catalog-list-price hidden">274</span><span class="js-datalayer-catalog-list-price-old hidden">315</span></div>
 <a class="js-product-detail-link" href="/goods/batat-47752/"><span class="js-product-v-tizer__title-text">Батат Египет</span></a>
</div>
"""


def test_vkusvill():
    offers = vkusvill_parse(VV_HTML)
    assert len(offers) == 3
    g, p, b = offers
    assert (g.sku, g.price, g.pack_qty, g.unit, g.old_price) == ("17699", 93.0, 900.0, "g", None)
    assert g.url == "https://vkusvill.ru/goods/krupa-grechnevaya-yadritsa-17699/"
    assert matches(ING["buckwheat"], g)[0]
    assert (p.price, p.pack_qty) == (54.0, 1000.0) and matches(ING["potato"], p)[0]
    assert b.old_price == 315.0 and not matches(ING["potato"], b)[0]


if __name__ == "__main__":
    for t in (test_pack, test_magnit, test_vkusvill):
        t()
        print("ok", t.__name__)


def test_globus():
    page = ('<div data-testid="product_card"><a href="/products/grechka-900g-181698_ST"></a>'
            '<span data-testid="product_title">Крупа гречневая ядрица, 900г</span>'
            '<span>61,49 ₽</span><span>от 3x шт</span>'
            '<div data-testid="product_current_price"><div>76</div><div><div>99</div><div>руб.</div></div></div>'
            '<img data-testid="product_image" src="data:image/gif;base64,R0lG">'
            '<img data-testid="product_image" src="/_next/image?url=https%3A%2F%2Fimage.globus.ru%2Fmobile%2F1.jpg&amp;w=640">'
            '<div>за 1 шт</div><button data-testid="product_btn_add_to_cart"></button></div>')
    import collector
    o = collector.globus_parse(page)[0]
    assert (o.price, o.pack_qty, o.unit, o.in_stock) == (76.99, 900.0, "g", True), o
    assert o.url == "https://www.globus.ru/products/grechka-900g-181698_ST"
    assert o.img == "https://image.globus.ru/mobile/1.jpg", o.img
    card_link = page.replace('<div data-testid="product_card"><a href="/products/grechka-900g-181698_ST"></a>',
                             '<a data-testid="product_card" href="/products/grechka-900g-181698_ST">').replace("</button></div>", "</button></a>")
    o2 = collector.globus_parse(card_link)[0]
    assert o2.url == "https://www.globus.ru/products/grechka-900g-181698_ST" and o2.sku == "181698_ST", (o2.url, o2.sku)
    print("ok test_globus")


def test_metro():
    page = ('<div class="product-card" data-sku="77507"><a class="product-card-name" href="/products/g-800g" '
            'title="Гречка Националь, 800г" data-gtm-in-stock="1">x</a>'
            '<span class="product-unit-prices__actual"><span class="product-price__sum-rubles">89</span>'
            '<span class="product-price__sum-penny">.90</span><span class="product-price__unit">/шт</span></span>'
            '<span class="product-unit-prices__old"><span class="product-price__sum-rubles">119</span>'
            '<span class="product-price__unit">/шт</span></span>'
            '<img class="product-card-photo__image" src="https://cdn.metro-cc.ru/ru/1.png?maxwidth=230"></div>')
    import collector
    o = collector.metro_parse(page)[0]
    assert o.img == "https://cdn.metro-cc.ru/ru/1.png?maxwidth=230", o.img
    whole = page.replace("/шт", "/кг").replace("Гречка", "Лопатка говяжья, ~7кг")
    w = collector.metro_parse(whole)[0]
    assert w.pack_qty == 7000 and w.price == round(o.price * 7, 2), (w.pack_qty, w.price)
    assert (o.price, o.old_price, o.pack_qty, o.in_stock) == (89.9, 119.0, 800.0, True), o
    print("ok test_metro")


test_globus()
test_metro()
