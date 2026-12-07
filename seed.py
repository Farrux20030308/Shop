#!/usr/bin/env python3
"""Заполняет магазин демо-товарами (с картинками-заглушками). Запускать один раз: python3 seed.py"""
import secrets
import time

import server

PALETTES = [("#f6d7c3", "#e08e6b", "#8f3b1f"), ("#d8e6d2", "#8fb58a", "#35603a"), ("#d9dff0", "#8a9bd1", "#2f3f87"),
            ("#f3e2b8", "#e0b457", "#7a5710"), ("#ead6e8", "#b985b4", "#6a2f64"), ("#d3e8ea", "#6fb2b9", "#1e5b63")]


def svg(i, variant):
    c1, c2, c3 = PALETTES[i % len(PALETTES)]
    if variant:
        c1, c2 = c2, c1
    shapes = [
        f'<circle cx="400" cy="400" r="190" fill="{c3}" opacity=".9"/><circle cx="470" cy="340" r="70" fill="{c1}" opacity=".6"/>',
        f'<rect x="210" y="210" width="380" height="380" rx="60" fill="{c3}" opacity=".9" transform="rotate(12 400 400)"/>',
        f'<path d="M200 600 L400 180 L600 600 Z" fill="{c3}" opacity=".9"/><circle cx="400" cy="470" r="60" fill="{c1}"/>',
        f'<rect x="230" y="300" width="340" height="260" rx="30" fill="{c3}"/><path d="M570 350 h60 a50 50 0 0 1 0 110 h-60" fill="none" stroke="{c3}" stroke-width="30"/>',
    ]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 800"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient></defs>'
            f'<rect width="800" height="800" fill="url(#g)"/>{shapes[(i + variant) % len(shapes)]}</svg>')


PRODUCTS = [
    ("Керамическая чашка", "Ручная работа, глазурь «пепел»", "Чашка объёмом 300 мл, слепленная и расписанная вручную. Подходит для горячих напитков, "
     "можно мыть в посудомоечной машине. Каждая чашка уникальна — оттенок глазури может слегка отличаться.", 89000, "Посуда", 14),
    ("Льняная сумка-шоппер", "Плотный лён, внутренний карман", "Вместительная сумка из 100% льна с прочными ручками и карманом на молнии. "
     "Выдерживает до 10 кг. Размер 38×42 см.", 129000, "Аксессуары", 25),
    ("Свеча «Лес»", "Соевый воск, аромат хвои и кедра", "Ароматическая свеча в стеклянной банке. Время горения около 40 часов. "
     "Натуральный хлопковый фитиль, без парафина.", 99000, "Дом", 30),
    ("Разделочная доска из дуба", "Массив дуба, пропитка маслом", "Доска 40×25 см, толщина 2 см. Обработана пищевым маслом, "
     "не впитывает запахи. Уход: протирать влажной тканью, периодически смазывать маслом.", 189000, "Кухня", 9),
    ("Шерстяной плед", "Мериносовая шерсть, 130×180 см", "Мягкий тёплый плед из мериносовой шерсти. Не колется, хорошо держит тепло. "
     "Деликатная стирка при 30°C.", 459000, "Дом", 6),
    ("Кожаный кошелёк", "Натуральная кожа, ручная прошивка", "Компактный кошелёк на 6 карт с отделением для купюр и монет. "
     "Кожа растительного дубления, со временем приобретает благородную патину.", 249000, "Аксессуары", 12),
    ("Настольная лампа «Арка»", "Тёплый свет, металл и дерево", "Лампа с регулируемым плафоном и тёплым светом 2700K. "
     "Цоколь E14, шнур 1,8 м с выключателем. Лампочка в комплекте.", 329000, "Дом", 0),
    ("Набор чая «Утро»", "5 сортов в подарочной коробке", "Подборка листовых чаёв: чёрный, зелёный, улун, травяной и фруктовый. "
     "По 50 г каждого. Отличный подарок.", 159000, "Кухня", 40),
]


def main():
    server.init_db()
    conn = server.db()
    if conn.execute("SELECT COUNT(*) c FROM products").fetchone()["c"]:
        print("В магазине уже есть товары — демо-данные не добавлены.")
        return
    now = int(time.time())
    scale = 10 ** server.DECIMALS
    for i, (title, sub, desc, price, cat, stock) in enumerate(PRODUCTS):
        cur = conn.execute(
            "INSERT INTO products(title,subtitle,description,price,category,stock,active,created_at,updated_at) VALUES(?,?,?,?,?,?,1,?,?)",
            (title, sub, desc, price * scale, cat, stock, now, now))
        for pos in range(2):
            name = secrets.token_hex(16) + ".svg"
            (server.UPLOADS / name).write_text(svg(i, pos), encoding="utf-8")
            conn.execute("INSERT INTO product_images(product_id,filename,position) VALUES(?,?,?)", (cur.lastrowid, name, pos))
    print(f"Добавлено демо-товаров: {len(PRODUCTS)}")


if __name__ == "__main__":
    main()
