"""
Семейные рецепты: 2 взрослых + 2 ребёнка 8–10 лет, одна готовка = один приём пищи на всех.
Количества — в базовых единицах ингредиентов (г / мл / шт), ключи — из ingredients.py.

meal:  "breakfast" — завтрак, "main" — обед или ужин
tags:  fav    — любят дети (чаще попадает в меню)
       light  — лёгкое, нежирное
       fatty  — жирное (не чаще 1 раза в неделю)
       soup   — суп
       fish   — рыба
minutes — время готовки активное + пассивное, для подсказки
max_week — не больше стольких приёмов пищи в неделю (для тяжёлых блюд)
group   — основа блюда (фарш, грудка, суп…): не больше GROUP_MAX[group] раз в неделю, чтобы меню не было однообразным

Правьте свободно: добавляйте свои блюда, меняйте граммовки. Ингредиент без цены
(не собран сборщиком) просто не учитывается в стоимости — бот об этом скажет.
"""

RECIPES = [
    # ---------- Завтраки ----------
    dict(key="syrniki", group="cottage_bf", name="Сырники со сметаной", meal="breakfast", tags=["fav"], minutes=30,
         ing={"cottage": 500, "eggs": 2, "flour": 80, "sugar": 40, "sourcream": 150, "sunoil": 30}),
    dict(key="bliny", name="Блины со сметаной", meal="breakfast", tags=["fav"], minutes=40,
         ing={"milk": 700, "eggs": 3, "flour": 300, "sugar": 30, "sunoil": 40, "sourcream": 150}),
    dict(key="oatmeal_apple", name="Овсянка на молоке с яблоком", meal="breakfast", tags=["light"], minutes=15,
         ing={"oats": 250, "milk": 800, "apple": 300, "sugar": 20}),
    dict(key="omelet", name="Омлет с помидорами, хлеб", meal="breakfast", tags=["light"], minutes=15,
         ing={"eggs": 8, "milk": 200, "tomato": 300, "bread": 200, "butter": 20}),
    dict(key="cottage_banana", group="cottage_bf", name="Творог со сметаной и бананом", meal="breakfast", tags=["light"], minutes=5,
         ing={"cottage": 400, "sourcream": 100, "banana": 300}),
    dict(key="buckwheat_milk", name="Гречка с молоком", meal="breakfast", tags=["light"], minutes=25,
         ing={"buckwheat": 250, "milk": 800, "sugar": 20}),
    dict(key="cheese_toasts", name="Бутерброды с сыром и огурцы", meal="breakfast", tags=[], minutes=10,
         ing={"bread": 300, "cheese": 150, "butter": 30, "cucumber": 300}),
    dict(key="kasha_rice", name="Рисовая каша на молоке", meal="breakfast", tags=["light"], minutes=30,
         ing={"rice": 200, "milk": 900, "sugar": 30, "butter": 20}),

    # ---------- Обеды и ужины ----------
    dict(key="breast_basmati_salad", name="Куриная грудка с басмати и салатом айсберг с черри", meal="main", group="breast",
         tags=["fav", "light"], minutes=35,
         ing={"chicken_fillet": 600, "basmati": 300, "iceberg": 1, "cherry": 250, "sunoil": 30}),
    dict(key="breast_buckwheat", name="Куриная грудка с гречкой и огурцами", meal="main", group="breast", tags=["light"], minutes=35,
         ing={"chicken_fillet": 600, "buckwheat": 300, "cucumber": 400, "sunoil": 30}),
    dict(key="meatballs_tomato_rice", name="Куриные тефтели в томатном соусе с басмати", meal="main", group="mince",
         tags=["fav"], minutes=50,
         ing={"chicken_mince": 600, "basmati": 300, "onion": 150, "eggs": 1, "ctomato": 800,
              "tomatopaste": 70, "garlic": 15, "carrot": 150}),
    dict(key="meatballs_tomato_buckwheat", name="Куриные тефтели в томатном соусе с гречкой", meal="main", group="mince",
         tags=["fav"], minutes=50,
         ing={"chicken_mince": 600, "buckwheat": 300, "onion": 150, "eggs": 1, "ctomato": 800,
              "tomatopaste": 70, "garlic": 15, "carrot": 150}),
    dict(key="chicken_noodle_soup", name="Куриный суп с вермишелью", meal="main", group="soup", tags=["soup", "light"], minutes=50,
         ing={"chicken_fillet": 400, "pasta": 150, "potato": 400, "carrot": 150, "onion": 100}),
    dict(key="shchi", name="Щи из свежей капусты с курицей", meal="main", group="soup", tags=["soup", "light"], minutes=60,
         ing={"cabbage": 500, "potato": 400, "carrot": 150, "onion": 100, "chicken_fillet": 400,
              "tomatopaste": 40, "sourcream": 150}),
    dict(key="lentil_soup", name="Чечевичный суп с томатами", meal="main", group="soup", tags=["soup", "light"], minutes=45,
         ing={"lentils": 250, "potato": 300, "carrot": 150, "onion": 100, "ctomato": 400, "bread": 200}),
    dict(key="oven_wings", max_week=1, name="Крылышки в духовке с картофелем", meal="main", group="wings", tags=["fatty", "fav"], minutes=60,
         ing={"chicken_wings": 1000, "potato": 1000, "sunoil": 30, "garlic": 10, "cucumber": 300}),
    dict(key="pollock_oven", name="Минтай, запечённый с картофелем и морковью", meal="main", group="fish",
         tags=["fish", "light"], minutes=45,
         ing={"pollock": 700, "potato": 1000, "carrot": 200, "sourcream": 100}),
    dict(key="buckwheat_kupech", name="Гречка по-купечески с курицей", meal="main", group="breast", tags=["light"], minutes=45,
         ing={"chicken_fillet": 600, "buckwheat": 300, "onion": 100, "carrot": 150, "tomatopaste": 40, "sunoil": 20}),
    dict(key="plov_basmati", name="Плов с курицей и басмати", meal="main", group="breast", tags=[], minutes=60,
         ing={"chicken_fillet": 600, "basmati": 350, "carrot": 300, "onion": 150, "garlic": 20, "sunoil": 50}),
    dict(key="pasta_chicken_tomato", name="Паста с курицей в томатном соусе", meal="main", group="breast", tags=["fav"], minutes=30,
         ing={"chicken_fillet": 500, "pasta": 350, "ctomato": 400, "cheese": 80, "garlic": 10}),
    dict(key="cottage_casserole", max_week=2, name="Творожная запеканка со сметаной", meal="main", group="cottage", tags=["light", "fav"], minutes=50,
         ing={"cottage": 600, "eggs": 2, "sourcream": 150, "sugar": 50, "flour": 50, "apple": 200}),
    dict(key="lazy_golubtsy", name="Ленивые голубцы из куриного фарша", meal="main", group="mince", tags=["light"], minutes=55,
         ing={"chicken_mince": 600, "cabbage": 500, "rice": 150, "onion": 100, "carrot": 150,
              "ctomato": 400, "sourcream": 150}),
    dict(key="iceberg_feta_chicken", name="Салат айсберг с черри, фетой и курицей", meal="main", group="breast", tags=["nobatch", "light"],
         minutes=25,
         ing={"chicken_fillet": 600, "iceberg": 1, "cherry": 250, "feta": 200, "cucumber": 300, "sunoil": 30,
              "bread": 200}),
    dict(key="chicken_stew_veg", name="Курица, тушённая с овощами и картофелем", meal="main", group="thigh", tags=["light"],
         minutes=60,
         ing={"chicken_thigh": 900, "potato": 1000, "carrot": 200, "onion": 150, "frozen_veg": 300}),
    dict(key="oven_omelet_veg", max_week=2, name="Запечённый омлет с овощами", meal="main", group="eggs", tags=["nobatch", "light"], minutes=30,
         ing={"eggs": 8, "milk": 300, "frozen_veg": 300, "cheese": 100, "bread": 200}),
    dict(key="chicken_cutlets_mash", name="Куриные котлеты с картофельным пюре", meal="main", group="mince", tags=["fav"],
         minutes=60,
         ing={"chicken_mince": 600, "onion": 100, "eggs": 1, "bread": 80, "potato": 1000, "milk": 150,
              "butter": 30}),

    # ---------- Добавлено: завтраки ----------
    dict(key="lazy_vareniki", group="cottage_bf", name="Ленивые вареники со сметаной", meal="breakfast", tags=["fav"], minutes=30,
         ing={"cottage": 450, "flour": 150, "eggs": 1, "sugar": 30, "sourcream": 120}),
    dict(key="kefir_pancakes", name="Оладьи на кефире с яблоком", meal="breakfast", tags=["fav"], minutes=35,
         ing={"kefir": 500, "flour": 300, "eggs": 2, "sugar": 30, "apple": 200, "sunoil": 40, "sourcream": 150}),
    dict(key="yogurt_oats_banana", name="Йогурт с овсяными хлопьями и бананом", meal="breakfast", tags=["light"],
         minutes=5, ing={"yogurt": 600, "oats": 150, "banana": 300}),
    dict(key="eggs_soft", name="Яйца всмятку, хлеб с маслом, огурцы", meal="breakfast", tags=["light"], minutes=10,
         ing={"eggs": 8, "bread": 200, "butter": 20, "cucumber": 300}),

    # ---------- Добавлено: обеды и ужины ----------
    dict(key="turkey_buckwheat_broccoli", name="Индейка с гречкой и брокколи", meal="main", group="turkey",
         tags=["light"], minutes=40, ing={"turkey": 700, "buckwheat": 300, "broccoli": 400, "sunoil": 20}),
    dict(key="turkey_stew_potato", name="Индейка, тушённая с картофелем и морковью в сметане", meal="main",
         group="turkey", tags=["light"], minutes=55,
         ing={"turkey": 800, "potato": 1000, "carrot": 200, "onion": 150, "sourcream": 150}),
    dict(key="breast_oven_veg", name="Куриная грудка, запечённая с кабачками и картофелем", meal="main",
         group="breast", tags=["light"], minutes=50,
         ing={"chicken_fillet": 600, "zucchini": 600, "potato": 800, "carrot": 200, "sunoil": 30}),
    dict(key="zucchini_chicken_ragout", name="Рагу из кабачков с курицей", meal="main", group="breast",
         tags=["light"], minutes=45,
         ing={"chicken_fillet": 600, "zucchini": 800, "carrot": 200, "onion": 150, "tomato": 300, "bread": 200}),
    dict(key="breast_salad_potato", name="Куриная грудка с отварным картофелем и салатом из огурцов и помидоров",
         meal="main", group="breast", tags=["light", "fav"], minutes=40,
         ing={"chicken_fillet": 600, "potato": 1000, "cucumber": 400, "tomato": 400, "sourcream": 100}),
    dict(key="chicken_creamy_pasta", name="Макароны с курицей в сметанном соусе", meal="main", group="breast",
         tags=["fav"], minutes=30,
         ing={"chicken_fillet": 600, "pasta": 350, "sourcream": 250, "cheese": 80, "garlic": 10}),
    dict(key="broccoli_soup", name="Суп-пюре из брокколи с картофелем", meal="main", group="soup",
         tags=["soup", "light"], minutes=35,
         ing={"broccoli": 600, "potato": 400, "onion": 100, "milk": 300, "bread": 200}),
    dict(key="borsch", name="Борщ с курицей", meal="main", group="soup", tags=["soup", "light"], minutes=75,
         ing={"beet": 400, "cabbage": 400, "potato": 400, "carrot": 150, "onion": 100, "chicken_fillet": 400,
              "tomatopaste": 40, "sourcream": 150, "garlic": 10}),
    dict(key="bean_soup", name="Фасолевый суп с курицей", meal="main", group="soup", tags=["soup", "light"],
         minutes=45, ing={"beans_can": 800, "potato": 300, "carrot": 150, "onion": 100, "tomatopaste": 40,
                          "chicken_fillet": 300}),
    dict(key="beef_pasta_tomato", max_week=2, name="Макароны с говяжьим фаршем и томатами", meal="main", group="beef",
         tags=[], minutes=30, ing={"beef_mince": 500, "pasta": 350, "ctomato": 400, "onion": 100}),
    dict(key="pollock_tomato_rice", name="Минтай в томатном соусе с рисом", meal="main", group="fish",
         tags=["fish", "light"], minutes=40,
         ing={"pollock": 700, "rice": 300, "ctomato": 400, "carrot": 150, "onion": 100}),
    dict(key="fish_cutlets_mash", name="Рыбные котлеты из минтая с картофельным пюре", meal="main", group="fish",
         tags=["fish"], minutes=60,
         ing={"pollock": 700, "onion": 100, "eggs": 1, "bread": 80, "potato": 1000, "milk": 150, "butter": 30}),
    dict(key="lentils_chicken_veg", name="Чечевица с овощами и куриной грудкой", meal="main", group="breast",
         tags=["light"], minutes=40,
         ing={"lentils": 300, "chicken_fillet": 500, "carrot": 200, "onion": 100, "ctomato": 400}),
    dict(key="turkey_basmati_salad", name="Филе индейки с басмати и салатом айсберг", meal="main", group="turkey",
         tags=["light"], minutes=35,
         ing={"turkey": 700, "basmati": 300, "iceberg": 1, "cucumber": 300, "sunoil": 20}),

    # ---------- Ещё завтраки ----------
    dict(key="semolina_porridge", name="Манная каша на молоке", meal="breakfast", tags=["fav"], minutes=15,
         ing={"semolina": 120, "milk": 900, "sugar": 30, "butter": 20}),
    dict(key="millet_porridge", name="Пшённая каша на молоке", meal="breakfast", tags=["light"], minutes=35,
         ing={"millet": 200, "milk": 800, "sugar": 25, "butter": 20}),
    dict(key="druzhba_porridge", name="Каша «Дружба» (рис и пшено) на молоке", meal="breakfast", tags=["light"],
         minutes=40, ing={"rice": 100, "millet": 100, "milk": 900, "sugar": 30, "butter": 20}),
    dict(key="omelet_broccoli", name="Омлет с брокколи", meal="breakfast", tags=["light"], minutes=20,
         ing={"eggs": 8, "milk": 200, "broccoli": 300, "bread": 150}),
    dict(key="egg_tomato_toasts", name="Тосты с яйцом-пашот и помидорами", meal="breakfast", tags=[], minutes=20,
         ing={"eggs": 6, "bread": 300, "tomato": 300, "butter": 20}),
    dict(key="oat_banana_pancakes", name="Овсяные оладьи с бананом", meal="breakfast", tags=["fav", "light"],
         minutes=25, ing={"oats": 200, "banana": 300, "eggs": 2, "kefir": 300, "sunoil": 20}),
    dict(key="chicken_sandwich", name="Сэндвичи с курицей, сыром и огурцом", meal="breakfast", tags=[],
         minutes=25, ing={"chicken_fillet": 300, "bread": 300, "cheese": 100, "cucumber": 200}),
    dict(key="yogurt_fruit", name="Йогурт с яблоком, бананом и овсяными хлопьями", meal="breakfast",
         tags=["light"], minutes=5, ing={"yogurt": 500, "apple": 300, "banana": 200, "oats": 100}),
    dict(key="french_toast", name="Сладкие гренки с молоком", meal="breakfast", tags=["fav"], minutes=15,
         ing={"bread": 400, "eggs": 3, "milk": 200, "butter": 30, "sugar": 20}),

    # ---------- Ещё обеды и ужины ----------
    dict(key="steam_cutlets_buckwheat", name="Паровые куриные котлеты с гречкой и огурцами", meal="main",
         group="mince", tags=["light", "fav"], minutes=45,
         ing={"chicken_mince": 600, "onion": 100, "eggs": 1, "buckwheat": 300, "cucumber": 300}),
    dict(key="meatball_soup", name="Суп с куриными фрикадельками", meal="main", group="soup",
         tags=["soup", "light", "fav"], minutes=45,
         ing={"chicken_mince": 400, "potato": 400, "carrot": 150, "onion": 100, "rice": 60}),
    dict(key="mushroom_soup", name="Грибной суп с картофелем", meal="main", group="soup", tags=["soup", "light"],
         minutes=40, ing={"mushrooms": 400, "potato": 500, "carrot": 150, "onion": 100, "sourcream": 100}),
    dict(key="veg_peas_soup", name="Овощной суп с курицей и зелёным горошком", meal="main", group="soup",
         tags=["soup", "light"], minutes=45,
         ing={"chicken_fillet": 400, "potato": 400, "carrot": 150, "green_peas": 300, "onion": 100}),
    dict(key="turkey_goulash_pasta", name="Гуляш из индейки с макаронами", meal="main", group="turkey",
         tags=["fav"], minutes=50,
         ing={"turkey": 650, "onion": 150, "carrot": 150, "tomatopaste": 40, "sourcream": 150, "pasta": 350}),
    dict(key="breast_mushrooms_rice", name="Курица с шампиньонами в сметане и рис", meal="main", group="breast",
         tags=["fav"], minutes=40,
         ing={"chicken_fillet": 600, "mushrooms": 400, "sourcream": 200, "rice": 300, "onion": 100}),
    dict(key="hake_oven_veg", name="Хек, запечённый с кабачками, перцем и картофелем", meal="main", group="fish",
         tags=["fish", "light"], minutes=45,
         ing={"hake": 700, "zucchini": 400, "bell_pepper": 300, "potato": 800, "sunoil": 20}),
    dict(key="hake_mash", name="Хек на пару с картофельным пюре", meal="main", group="fish",
         tags=["fish", "light"], minutes=40, ing={"hake": 700, "potato": 1000, "milk": 150, "butter": 30}),
    dict(key="rice_chicken_veg", name="Рис с курицей, сладким перцем и горошком", meal="main", group="breast",
         tags=["light", "fav"], minutes=35,
         ing={"chicken_fillet": 600, "rice": 300, "bell_pepper": 300, "green_peas": 300, "carrot": 150}),
    dict(key="stewed_cabbage_chicken", name="Тушёная капуста с курицей и картофелем", meal="main", group="breast",
         tags=["light"], minutes=50,
         ing={"cabbage": 900, "chicken_fillet": 500, "carrot": 150, "onion": 100, "tomatopaste": 40, "potato": 800}),
    dict(key="stuffed_peppers", name="Перцы, фаршированные курицей и рисом", meal="main", group="mince",
         tags=["fav"], minutes=70,
         ing={"chicken_mince": 500, "bell_pepper": 1000, "rice": 150, "ctomato": 400, "sourcream": 150, "onion": 100}),
    dict(key="broccoli_chicken_pasta", name="Паста с курицей и брокколи в сметанном соусе", meal="main",
         group="breast", tags=["fav"], minutes=30,
         ing={"chicken_fillet": 500, "broccoli": 400, "pasta": 350, "sourcream": 200, "cheese": 60}),
    dict(key="buckwheat_mushrooms_chicken", name="Гречка с курицей и шампиньонами", meal="main", group="breast",
         tags=["light"], minutes=40,
         ing={"chicken_fillet": 500, "buckwheat": 300, "mushrooms": 300, "onion": 100, "sunoil": 20}),
    dict(key="turkey_veg_rice", name="Индейка с овощами и рисом", meal="main", group="turkey", tags=["light"],
         minutes=40, ing={"turkey": 650, "rice": 300, "bell_pepper": 300, "zucchini": 300, "carrot": 150}),

    # ---------- Рыба ----------
    dict(key="salmon_rice_broccoli", name="Горбуша, запечённая в сметане, с рисом и брокколи", meal="main",
         group="fish", tags=["fish", "light"], minutes=40,
         ing={"pink_salmon": 700, "sourcream": 100, "rice": 300, "broccoli": 400}),
    dict(key="salmon_foil_veg", name="Горбуша в фольге с кабачками, морковью и картофелем", meal="main",
         group="fish", tags=["fish", "light"], minutes=45,
         ing={"pink_salmon": 700, "zucchini": 400, "carrot": 150, "potato": 800, "sunoil": 20}),
    dict(key="ukha", name="Уха из горбуши с картофелем и пшеном", meal="main", group="soup",
         tags=["soup", "fish", "light"], minutes=40,
         ing={"pink_salmon": 400, "potato": 500, "carrot": 150, "onion": 100, "millet": 50, "bread": 200}),
    dict(key="cod_sourcream_rice", name="Треска в сметанном соусе с рисом", meal="main", group="fish",
         tags=["fish", "light"], minutes=35,
         ing={"cod": 700, "sourcream": 200, "onion": 100, "carrot": 150, "rice": 300}),
    dict(key="cod_cutlets_buckwheat", name="Котлеты из трески с гречкой и огурцами", meal="main", group="fish",
         tags=["fish", "light"], minutes=50,
         ing={"cod": 700, "onion": 100, "eggs": 1, "bread": 80, "buckwheat": 300, "cucumber": 300}),
    dict(key="tuna_pasta_tomato", name="Паста с тунцом в томатном соусе", meal="main", group="fish",
         tags=["fish"], minutes=25,
         ing={"tuna_can": 370, "pasta": 350, "ctomato": 400, "onion": 100, "garlic": 10, "cheese": 50}),
    dict(key="tuna_salad_potato", name="Тёплый салат с тунцом, картофелем, яйцом и айсбергом", meal="main",
         group="fish", tags=["nobatch", "fish", "light"], minutes=30,
         ing={"tuna_can": 370, "potato": 800, "eggs": 4, "iceberg": 1, "cucumber": 300, "sourcream": 100}),
    dict(key="mackerel_oven_potato", max_week=1, name="Скумбрия, запечённая с картофелем и луком", meal="main",
         group="fish", tags=["fish", "fatty"], minutes=50,
         ing={"mackerel": 1000, "potato": 1000, "onion": 100, "cucumber": 300, "sunoil": 10}),
    dict(key="tuna_toasts", name="Бутерброды с тунцом, яйцом и огурцом", meal="breakfast", tags=[], minutes=15,
         ing={"tuna_can": 185, "eggs": 4, "bread": 300, "cucumber": 200, "sourcream": 50}),

    # ---------- Добавлено: завтраки ----------
    dict(key="cottage_berries", name="Творог с ягодами и йогуртом", meal="breakfast", tags=["light", "fav"], minutes=10,
         ing={"cottage": 400, "yogurt": 300, "berries_frozen": 300, "sugar": 20}),
    dict(key="oatmeal_berries", name="Овсянка на молоке с ягодами", meal="breakfast", tags=["light"], minutes=15,
         ing={"oats": 250, "milk": 800, "berries_frozen": 250, "sugar": 20}),
    dict(key="lavash_omelet_roll", name="Ролл из лаваша с омлетом, сыром и помидорами", meal="breakfast", tags=["fav"],
         minutes=20, ing={"lavash": 250, "eggs": 6, "milk": 100, "cheese": 100, "tomato": 250, "butter": 10}),
    dict(key="corn_omelet", name="Омлет с кукурузой и горошком, мандарины", meal="breakfast", tags=["fav"], minutes=20,
         ing={"eggs": 8, "milk": 200, "corn_can": 200, "green_peas": 150, "bread": 150, "tangerine": 500}),
    dict(key="kefir_oats_berries", name="Ленивая овсянка на кефире с ягодами и бананом", meal="breakfast",
         tags=["light"], minutes=5, ing={"oats": 200, "kefir": 600, "berries_frozen": 200, "banana": 200}),
    dict(key="toasts_cottage_tomato", name="Тосты с творогом, чесноком и помидорами", meal="breakfast", tags=["light"],
         minutes=10, ing={"bread": 300, "cottage_light": 250, "sourcream": 50, "tomato": 300, "garlic": 5}),
    dict(key="egg_muffins", name="Яичные маффины с брокколи, перцем и сыром", meal="breakfast", tags=["fav", "light"],
         minutes=30, ing={"eggs": 8, "milk": 100, "broccoli": 150, "bell_pepper": 150, "cheese": 80, "sunoil": 5}),
    dict(key="baked_oatmeal", name="Запечённая овсянка с яблоком и ягодами", meal="breakfast", tags=["fav", "light"],
         minutes=40, ing={"oats": 250, "milk": 400, "eggs": 2, "apple": 200, "berries_frozen": 150, "sugar": 30,
                          "butter": 15}),

    # ---------- Добавлено: обеды и ужины ----------
    dict(key="turkey_meatballs_bulgur", name="Тефтели из индейки в томатном соусе с булгуром", fixed=["turkey_mince"], meal="main",
         group="mince", tags=["light", "fav"], minutes=50,
         ing={"turkey_mince": 600, "bulgur": 300, "onion": 150, "carrot": 100, "ctomato": 400, "eggs": 1, "sunoil": 20}),
    dict(key="bulgur_chicken_veg", name="Булгур с курицей, перцем и кабачком", meal="main", group="breast",
         tags=["light"], minutes=40,
         ing={"chicken_fillet": 600, "bulgur": 300, "bell_pepper": 200, "zucchini": 300, "onion": 100, "carrot": 100,
              "sunoil": 20}),
    dict(key="liver_buckwheat", name="Куриная печень в сметане с гречкой", fixed=["sourcream"], meal="main", group="liver",
         tags=["light"], minutes=35,
         ing={"chicken_liver": 600, "onion": 150, "sourcream": 150, "buckwheat": 300, "sunoil": 20}),
    dict(key="liver_mash", name="Куриная печень с луком и картофельным пюре", meal="main", group="liver",
         tags=["light"], minutes=45,
         ing={"chicken_liver": 600, "onion": 200, "carrot": 100, "potato": 1200, "milk": 150, "butter": 20, "sunoil": 20}),
    dict(key="drumsticks_oven_potato", name="Куриные голени в духовке с картофелем", fixed=["chicken_drumstick"], meal="main", group="thigh",
         tags=["fav"], minutes=60,
         ing={"chicken_drumstick": 1200, "potato": 1200, "carrot": 200, "garlic": 10, "sourcream": 100, "sunoil": 20}),
    dict(key="drumsticks_rice_peas", name="Голени, тушённые с рисом и горошком", fixed=["chicken_drumstick"], meal="main", group="thigh",
         tags=["fav"], minutes=55,
         ing={"chicken_drumstick": 1100, "rice": 300, "green_peas": 200, "onion": 100, "carrot": 150, "sunoil": 20}),
    dict(key="beef_goulash_buckwheat", name="Гуляш из говядины с гречкой", meal="main", group="beef", tags=[],
         minutes=100,
         ing={"beef_stew": 700, "onion": 150, "carrot": 150, "tomatopaste": 40, "flour": 20, "buckwheat": 300,
              "sunoil": 20}),
    dict(key="beef_stew_potato", name="Говядина, тушённая с картофелем и морковью", meal="main", group="beef",
         tags=[], minutes=110,
         ing={"beef_stew": 600, "potato": 1200, "carrot": 200, "onion": 150, "tomatopaste": 30, "sunoil": 20}),
    dict(key="pork_oven_veg", name="Свиная вырезка, запечённая с картофелем и овощами", meal="main", group="pork",
         tags=["light"], minutes=55,
         ing={"pork_tenderloin": 700, "potato": 1000, "bell_pepper": 200, "zucchini": 300, "garlic": 10, "sunoil": 20}),
    dict(key="pork_stroganoff", name="Свинина по-строгановски с макаронами", fixed=["sourcream"], meal="main", group="pork", tags=["fav"],
         minutes=40,
         ing={"pork_tenderloin": 600, "onion": 150, "sourcream": 200, "flour": 15, "pasta": 400, "sunoil": 20}),
    dict(key="cauliflower_chicken_bake", name="Запеканка из цветной капусты с курицей и сыром", meal="main",
         group="breast", tags=["light"], minutes=50,
         ing={"cauliflower": 800, "chicken_fillet": 500, "eggs": 3, "milk": 200, "cheese": 120}),
    dict(key="green_beans_chicken", name="Курица со стручковой фасолью и рисом", meal="main", group="breast",
         tags=["light"], minutes=35,
         ing={"chicken_fillet": 600, "green_beans": 500, "rice": 300, "onion": 100, "garlic": 10, "sunoil": 20}),
    dict(key="lavash_chicken_bake", name="Запечённые рулеты из лаваша с курицей и сыром, огурцы", meal="main",
         group="breast", tags=["nobatch", "fav"], minutes=35,
         ing={"lavash": 400, "chicken_fillet": 500, "cheese": 150, "tomato": 300, "sourcream": 100, "cucumber": 300}),
    dict(key="turkey_mince_pasta", name="Макароны с фаршем индейки в томатах", fixed=["turkey_mince"], meal="main",
         group="mince", tags=["light", "fav"], minutes=30,
         ing={"pasta_wg": 400, "turkey_mince": 600, "onion": 100, "carrot": 100, "ctomato": 400, "sunoil": 20}),
    dict(key="corn_chicken_soup", name="Суп с курицей, кукурузой и рисом", meal="main", group="soup",
         tags=["soup", "light", "fav"], minutes=45,
         ing={"chicken_fillet": 400, "corn_can": 300, "rice": 100, "potato": 400, "carrot": 150, "onion": 100}),
    dict(key="cauliflower_soup", name="Суп-пюре из цветной капусты", meal="main", group="soup",
         tags=["soup", "light"], minutes=35,
         ing={"cauliflower": 800, "potato": 400, "onion": 100, "carrot": 100, "milk": 300, "butter": 20, "bread": 200}),
    dict(key="fish_bulgur_veg", name="Белая рыба с булгуром, кабачком и перцем", meal="main", group="fish",
         tags=["fish", "light"], minutes=35,
         ing={"hake": 700, "bulgur": 300, "zucchini": 300, "bell_pepper": 150, "sunoil": 20}),
    dict(key="fish_cauliflower_bake", name="Белая рыба, запечённая с цветной капустой под сыром", meal="main",
         group="fish", tags=["fish", "light"], minutes=45,
         ing={"cod": 700, "cauliflower": 600, "cheese": 100, "sourcream": 150, "potato": 600}),
    dict(key="stuffed_zucchini", name="Кабачки, фаршированные индейкой и рисом", fixed=["turkey_mince"], meal="main", group="mince",
         tags=["light"], minutes=60,
         ing={"zucchini": 1200, "turkey_mince": 500, "rice": 120, "onion": 100, "ctomato": 300, "cheese": 80}),
    dict(key="potato_mince_bake", name="Картофельная запеканка с фаршем", meal="main", group="mince", tags=["fav"],
         minutes=70,
         ing={"potato": 1500, "mixed_mince": 600, "onion": 150, "milk": 150, "eggs": 2, "cheese": 100, "butter": 20}),
    dict(key="navy_pasta", name="Макароны по-флотски", meal="main", group="mince", tags=["fav"], minutes=30,
         ing={"pasta": 500, "mixed_mince": 600, "onion": 150, "carrot": 100, "cucumber": 300, "sunoil": 20}),
    dict(key="chicken_beans_stew", name="Курица, тушённая с фасолью, кукурузой и томатами", meal="main",
         group="thigh", tags=["fav"], minutes=50,
         ing={"chicken_thigh": 900, "beans_can": 800, "ctomato": 400, "onion": 150, "bell_pepper": 150, "corn_can": 200,
              "sunoil": 20}),
    dict(key="turkey_cutlets_cauliflower", name="Котлеты из индейки с пюре из цветной капусты и картофеля",
         fixed=["turkey_mince"], meal="main", group="mince", tags=["light", "fav"], minutes=45,
         ing={"turkey_mince": 700, "onion": 100, "eggs": 1, "bread": 60, "cauliflower": 500, "potato": 700, "milk": 150,
              "butter": 15}),
    dict(key="liver_cutlets_rice", name="Печёночные оладьи с рисом и огурцами", meal="main", group="liver", tags=[],
         minutes=40,
         ing={"chicken_liver": 600, "onion": 100, "eggs": 2, "flour": 80, "rice": 300, "cucumber": 300, "sunoil": 40}),
]

# Продукты, которые покупаются впрок и тратятся неделями: в стоимость недели идёт только
# израсходованная часть, а в список покупок — пометка «если закончилось».
PANTRY = {"sunoil", "salt", "sugar", "flour", "garlic", "tomatopaste"}

# Замены, если продукта нет в выбранном магазине
SUBSTITUTES = {"chicken_thigh": "chicken_fillet", "basmati": "rice", "feta": "cheese", "cherry": "tomato",
               "chicken_mince": "chicken_fillet", "turkey": "chicken_fillet"}

SUBSTITUTES.update({"cod": "hake", "hake": "pollock", "turkey_mince": "chicken_mince", "chicken_drumstick": "chicken_thigh",
                    "pasta_wg": "pasta", "cottage_light": "cottage", "bulgur": "buckwheat"})

# ---------------------------------------------------------------- взаимозаменяемые продукты
# Планировщик сам выбирает, чем готовить, в зависимости от цен в выбранном магазине и цели по питанию:
#   SAME    — равноценные: берём самый дешёвый (белая рыба, тёмное мясо курицы, нежирный фарш);
#   LIGHTER — более лёгкая замена: берём, когда в настройках выбрана цель по питанию и она стоит
#             не больше чем на LIGHTER_PRICE_TOLERANCE дороже (или если исходный продукт исключён).
# Количество в граммах сохраняется, кроме пар из SUB_RATIO (мясо на кости → филе).
SAME = [["pollock", "hake", "cod"], ["chicken_thigh", "chicken_drumstick"], ["chicken_mince", "turkey_mince"]]
LIGHTER = {"sourcream": ["yogurt"], "mixed_mince": ["turkey_mince", "beef_mince"], "beef_mince": ["turkey_mince"],
           "cottage": ["cottage_light"], "pasta": ["pasta_wg"], "chicken_thigh": ["chicken_fillet"],
           "chicken_drumstick": ["chicken_fillet"]}
LIGHTER_PRICE_TOLERANCE = 1.3
SUB_RATIO = {("chicken_thigh", "chicken_fillet"): 0.75, ("chicken_drumstick", "chicken_fillet"): 0.7}


# Название блюда, когда главный продукт заменён: {рецепт: {замена: название}}
ALT_NAMES = {'turkey_meatballs_bulgur': {'chicken_mince': 'Куриные тефтели в томатном соусе с булгуром'},
             'turkey_mince_pasta': {'chicken_mince': 'Макароны с куриным фаршем в томатах'},
             'stuffed_zucchini': {'chicken_mince': 'Кабачки, фаршированные курицей и рисом'},
             'turkey_cutlets_cauliflower': {'chicken_mince': 'Куриные котлеты с пюре из цветной капусты и картофеля'},
             'drumsticks_oven_potato': {'chicken_thigh': 'Куриные бёдра в духовке с картофелем'},
             'drumsticks_rice_peas': {'chicken_thigh': 'Бёдра, тушённые с рисом и горошком'},
             'meatballs_tomato_rice': {'turkey_mince': 'Тефтели из индейки в томатном соусе с басмати'},
             'meatballs_tomato_buckwheat': {'turkey_mince': 'Тефтели из индейки в томатном соусе с гречкой'},
             'pollock_oven': {'hake': 'Хек, запечённый с картофелем и морковью', 'cod': 'Треска, запечённая с картофелем и морковью'},
             'lazy_golubtsy': {'turkey_mince': 'Ленивые голубцы из фарша индейки'},
             'chicken_cutlets_mash': {'turkey_mince': 'Котлеты из индейки с картофельным пюре'},
             'beef_pasta_tomato': {'turkey_mince': 'Макароны с фаршем индейки и томатами'},
             'pollock_tomato_rice': {'hake': 'Хек в томатном соусе с рисом', 'cod': 'Треска в томатном соусе с рисом'},
             'fish_cutlets_mash': {'hake': 'Рыбные котлеты из хека с картофельным пюре', 'cod': 'Рыбные котлеты из трески с картофельным пюре'},
             'steam_cutlets_buckwheat': {'turkey_mince': 'Паровые котлеты из индейки с гречкой и огурцами'},
             'meatball_soup': {'turkey_mince': 'Суп с фрикадельками из индейки'},
             'hake_oven_veg': {'pollock': 'Минтай, запечённый с кабачками, перцем и картофелем', 'cod': 'Треска, запечённая с кабачками, перцем и картофелем'},
             'hake_mash': {'pollock': 'Минтай на пару с картофельным пюре', 'cod': 'Треска на пару с картофельным пюре'},
             'stuffed_peppers': {'turkey_mince': 'Перцы, фаршированные индейкой и рисом'},
             'cod_sourcream_rice': {'pollock': 'Минтай в сметанном соусе с рисом', 'hake': 'Хек в сметанном соусе с рисом'},
             'cod_cutlets_buckwheat': {'pollock': 'Котлеты из минтая с гречкой и огурцами', 'hake': 'Котлеты из хека с гречкой и огурцами'}}


def alt_allowed(rec: dict, orig: str, alt: str) -> bool:
    """Можно ли в этом рецепте заменить orig на alt. Йогурт вместо сметаны — только там, где сметану не греют
    (завтраки, к супу); остальное — везде, кроме блюд, где продукт — суть рецепта (rec["fixed"])."""
    if orig in rec.get("fixed", ()):
        return False
    if orig == "sourcream" and alt == "yogurt":
        return rec["meal"] == "breakfast" or "soup" in rec["tags"]
    return True

# Подсказка к замене в списке покупок
SUB_HINTS = {"chicken_mince": "сделать фарш: прокрутить или мелко порубить филе",
             "turkey": "в рецепте индейку заменить курицей"}

# Сколько разных обедов/ужинов одной основы допускается в неделю (по умолчанию 3)
GROUP_MAX = {"cottage_bf": 2, "mince": 3, "breast": 4, "cottage": 1, "eggs": 1, "wings": 1, "soup": 2, "turkey": 2,
             "beef": 1, "fish": 3, "thigh": 2, "liver": 1, "pork": 1}

# Режим цен «умный»: для этих продуктов марка почти не важна — берём эконом,
# для остальных (мясо, рыба, молочка, яйца, сыр, свежие овощи и фрукты) — стандарт.
BASIC = {"semolina", "millet", "green_peas", "broccoli", "buckwheat", "rice", "basmati", "pasta", "oats", "flour", "lentils", "sugar", "salt", "sunoil",
         "ctomato", "tomatopaste", "beans_can", "potato", "onion", "carrot", "cabbage", "beet", "garlic",
         "frozen_veg", "bulgur", "cauliflower", "green_beans", "corn_can"}

# Сколько раз за неделю можно есть блюда одной основы (приёмы пищи, а не разные блюда) —
# действует всегда, даже когда разных блюд мало и они повторяются
GROUP_SLOT_MAX = {"cottage": 2, "cottage_bf": 3, "wings": 1, "eggs": 2, "beef": 2, "fish": 4, "soup": 4, "mince": 4,
                  "turkey": 4, "breast": 6, "thigh": 3, "liver": 2, "pork": 2}


# Потолок продукта на 7 дней для семьи 2 взрослых + 2 детей (сырой вес, г).
# Чтобы меню не превращалось в «5 кг курицы» или «3 кг овощной смеси».
WEEK_CAPS = {
    "Курица": ({"chicken_fillet", "chicken_mince", "chicken_thigh", "chicken_wings", "chicken_drumstick"}, 3000),
    "Овощная смесь": ({"frozen_veg"}, 600),
    "Творог": ({"cottage", "cottage_light"}, 1500),
}
