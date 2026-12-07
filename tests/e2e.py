#!/usr/bin/env python3
"""Браузерный тест витрины и админки (Playwright + Chrome).
SHOP_URL=http://127.0.0.1:8099 ADMIN_EMAIL=.. ADMIN_PASSWORD=.. SHOT_DIR=/путь python3 tests/e2e.py"""
import os
import struct
import sys
import zlib

from playwright.sync_api import sync_playwright

BASE = os.environ.get("SHOP_URL", "http://127.0.0.1:8099")
SHOT = os.environ.get("SHOT_DIR", "/tmp")
EMAIL, PASSWORD = os.environ["ADMIN_EMAIL"], os.environ["ADMIN_PASSWORD"]


def make_png(path, w=900, h=700):
    rows = b"".join(b"\x00" + bytes([(x * 255 // w), (y * 255 // h), 160]) * 1 * 1 for y in range(h) for x in range(w)) if False else None
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            raw += bytes((x * 255 // w, y * 255 // h, 170))
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


passed = 0


def wait_count(page, sel, n, tries=60):
    for _ in range(tries):
        if page.locator(sel).count() == n:
            return
        page.wait_for_timeout(100)
    print(f"  ПРОВАЛ: ожидали {n} элементов {sel}, найдено {page.locator(sel).count()}")
    sys.exit(1)


def ok(cond, msg):
    global passed
    if not cond:
        print("  ПРОВАЛ:", msg)
        sys.exit(1)
    passed += 1
    print("  ok  ", msg)


make_png(f"{SHOT}/test-photo.png")
errors = []

with sync_playwright() as pw:
    br = pw.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"])
    ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="ru-RU")
    page = ctx.new_page()
    page.on("console", lambda m: errors.append(m.text) if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: errors.append(str(e)))

    # --- витрина
    page.goto(BASE + "/")
    page.wait_for_selector(".card")
    ok(page.locator(".card").count() == 8, "в сетке 8 карточек")
    card = page.locator(".card").first
    ok(card.locator("img").count() == 1, "в карточке есть фото")
    ok(card.locator(".card-title").inner_text().strip() != "", "в карточке есть название")
    ok("сум" in card.locator(".card-price").inner_text(), "в карточке есть цена")
    ok(card.locator(".desc, .lead").count() == 0, "в сетке нет описания и заголовка")
    page.screenshot(path=f"{SHOT}/01-grid-mobile.png")

    # --- поиск (кириллица, регистр)
    page.fill(".search input", "ЧАШКА")
    page.press(".search input", "Enter")
    wait_count(page, ".card", 1)
    ok(True, "поиск «ЧАШКА» находит одну карточку")
    page.click(".card")
    page.wait_for_selector(".product h1")
    ok(page.locator(".lead").inner_text().strip() != "", "на странице товара есть заголовок")
    ok(len(page.locator(".desc").inner_text()) > 20, "на странице товара есть подробное описание")
    ok(page.locator(".thumb").count() == 2, "есть галерея из двух фото")
    page.screenshot(path=f"{SHOT}/02-product-mobile.png", full_page=True)

    # --- корзина и заказ с оплатой картой
    page.click("[data-act=step][data-d='1']")
    page.click("[data-act=add]")
    page.wait_for_selector(".badge")
    ok(page.locator(".badge").inner_text() == "2", "в корзине 2 шт (бейдж в шапке)")
    page.click(".cart-btn")
    page.wait_for_selector(".line")
    page.screenshot(path=f"{SHOT}/03-cart-mobile.png")
    page.click("text=Оформить заказ")
    page.wait_for_selector("form[data-form=checkout]")
    page.fill("[name=name]", "Алишер")
    page.fill("[name=phone]", "+998 90 123 45 67")
    page.fill("[name=address]", "Самарканд, ул. Регистан, 1")
    page.screenshot(path=f"{SHOT}/04-checkout-mobile.png", full_page=True)
    page.click("button[type=submit]")
    page.wait_for_selector("form[data-form=pay]")
    ok(True, "после оформления — страница оплаты картой")
    page.fill("[name=number]", "4000 0000 0000 0002")
    page.fill("[name=exp]", "1230")
    page.fill("[name=cvc]", "123")
    page.click("form[data-form=pay] button[type=submit]")
    page.wait_for_selector(".err:not(:empty)")
    ok("отклон" in page.locator(".err").inner_text().lower(), "карта отказа показывает ошибку")
    page.fill("[name=number]", "4242424242424242")
    page.screenshot(path=f"{SHOT}/05-pay-mobile.png")
    page.click("form[data-form=pay] button[type=submit]")
    page.wait_for_selector("text=Спасибо за заказ")
    ok("Оплачен" in page.locator(".muted").first.inner_text() or "Оплачен" in page.content(), "оплата прошла, заказ оплачен")
    page.screenshot(path=f"{SHOT}/06-done-mobile.png")

    # --- админка: вход
    page.goto(BASE + "/#/login?next=/admin")
    page.fill("[name=email]", EMAIL)
    page.fill("[name=password]", PASSWORD)
    page.click("form[data-form=login] button[type=submit]")
    page.wait_for_selector(".stats")
    ok(True, "админ вошёл, открыт обзор")
    page.screenshot(path=f"{SHOT}/07-admin-home-mobile.png")

    # --- создание товара с фото
    page.goto(BASE + "/#/admin/product/new")
    page.wait_for_selector("form[data-form=admin-product]")
    page.fill("[name=title]", "Браузерный тест-товар")
    page.fill("[name=subtitle]", "Заголовок из браузера")
    page.fill("[name=description]", "Описание\nс переносом строки <b>и тегом</b>")
    page.fill("[name=price]", "123 000")
    page.fill("[name=stock]", "7")
    page.fill("[name=category]", "Тест")
    page.set_input_files("#p-files", f"{SHOT}/test-photo.png")
    page.click("form[data-form=admin-product] button[type=submit]")
    page.wait_for_selector(".imgbox")
    ok(page.locator(".imgbox").count() == 1, "фото загружено при создании товара")
    ok("/admin/product/" in page.url and "/new" not in page.url, "после создания открыта страница редактирования")
    page.screenshot(path=f"{SHOT}/08-admin-product-mobile.png", full_page=True)

    # --- созданный товар в магазине; HTML в описании экранируется
    page.goto(BASE + "/#/")
    page.wait_for_selector(".card")
    page.fill(".search input", "браузерный")
    page.press(".search input", "Enter")
    wait_count(page, ".card", 1)
    page.click(".card")
    page.wait_for_selector(".product h1")
    ok("<b>и тегом</b>" in page.locator(".desc").inner_text(), "HTML в описании показан как текст (XSS закрыт)")
    ok(page.locator(".desc b").count() == 0, "в описании нет реальных HTML-тегов")
    ok(page.locator(".gallery-main img").evaluate("i => i.naturalWidth") > 0, "загруженное фото отображается")

    # --- заказы в админке
    page.goto(BASE + "/#/admin/orders")
    page.wait_for_selector(".order")
    ok("Алишер" in page.locator(".order").first.inner_text(), "новый заказ виден в админке")
    page.screenshot(path=f"{SHOT}/09-admin-orders-mobile.png", full_page=True)
    page.select_option("select[data-change=admin-status]", "shipped")
    page.wait_for_selector(".st-shipped")
    ok(True, "статус заказа изменён на «Отправлен»")

    # --- десктоп
    d = br.new_context(viewport={"width": 1280, "height": 900}, locale="ru-RU").new_page()
    d.goto(BASE + "/")
    d.wait_for_selector(".card")
    d.screenshot(path=f"{SHOT}/10-grid-desktop.png")
    d.click(".card")
    d.wait_for_selector(".product h1")
    d.screenshot(path=f"{SHOT}/11-product-desktop.png")
    br.close()

# 402 — ожидаемый ответ на специально отклонённую тестовую карту
real = [e for e in errors if "favicon" not in e and "402" not in e]
ok(not real, "в консоли браузера нет ошибок" + (": " + "; ".join(real) if real else ""))
print(f"\nBrowser tests passed: {passed}")
