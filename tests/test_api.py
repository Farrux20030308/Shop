#!/usr/bin/env python3
"""Сквозной тест API. Запуск: SHOP_URL=http://127.0.0.1:8099 ADMIN_EMAIL=... ADMIN_PASSWORD=... python3 tests/test_api.py"""
import base64
import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("SHOP_URL", "http://127.0.0.1:8099")
ADMIN_EMAIL = os.environ["ADMIN_EMAIL"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]

PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5f645400000000049454e44ae426082"
)).decode()


class Client:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None, headers=None, expect=None):
        h = {"X-Requested-With": "shop"}
        h.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
        try:
            r = self.op.open(req)
            status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        try:
            out = json.loads(raw)
        except Exception:
            out = raw
        if expect is not None:
            assert status == expect, f"{method} {path}: ожидали {expect}, получили {status}: {out}"
        return status, out


ok_count = 0


def check(cond, msg):
    global ok_count
    assert cond, "ПРОВАЛ: " + msg
    ok_count += 1
    print("  ok  ", msg)


admin, guest, user = Client(), Client(), Client()

# --- безопасность
s, _ = guest.call("POST", "/api/cart/add", {"product_id": 1}, headers={"X-Requested-With": ""})
check(s == 403, "POST без заголовка X-Requested-With отклоняется (CSRF)")
s, _ = guest.call("POST", "/api/cart/add", {"product_id": 1}, headers={"Origin": "http://evil.example"})
check(s == 403, "POST с чужим Origin отклоняется")
s, _ = guest.call("GET", "/api/admin/products")
check(s == 401, "админ-API без входа даёт 401")
s, _ = guest.call("GET", "/uploads/../server.py")
check(s == 404, "обход каталога в /uploads закрыт")
s, _ = guest.call("GET", "/..%2fserver.py")
check(s == 404, "обход каталога в статике закрыт")

# --- админ
s, _ = admin.call("POST", "/api/login", {"email": ADMIN_EMAIL, "password": "wrong-password"})
check(s == 401, "неверный пароль админа отвергнут")
_, r = admin.call("POST", "/api/login", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, expect=200)
check(r["user"]["is_admin"], "админ вошёл")

_, p = admin.call("POST", "/api/admin/products", {
    "title": "Тест-товар", "subtitle": "Заголовок", "description": "Подробное описание", "price": 150000,
    "category": "Тест", "stock": 5, "active": True}, expect=200)
pid = p["id"]
check(p["title"] == "Тест-товар" and p["stock"] == 5, "товар создан")
s, _ = admin.call("POST", f"/api/admin/products/{pid}/images", {"data": base64.b64encode(b"<html>evil").decode()})
check(s == 400, "не-изображение отклонено")
_, p = admin.call("POST", f"/api/admin/products/{pid}/images", {"data": "data:image/png;base64," + PNG}, expect=200)
check(len(p["images"]) == 1, "картинка загружена")
img_url = p["images"][0]["url"]
st, raw = guest.call("GET", img_url)
check(st == 200, "картинка отдаётся публично")
_, p = admin.call("PUT", f"/api/admin/products/{pid}", {
    "title": "Тест-товар 2", "subtitle": "Заголовок", "description": "Описание", "price": 150000,
    "category": "Тест", "stock": 5, "active": True}, expect=200)
check(p["title"] == "Тест-товар 2", "товар обновлён")

# --- витрина: в сетке нет описания
_, lst = guest.call("GET", "/api/products?q=" + urllib.parse.quote("ТЕСТ-ТОВАР"), expect=200)
check(any(i["id"] == pid for i in lst["items"]), "поиск находит товар независимо от регистра (кириллица)")
item = next(i for i in lst["items"] if i["id"] == pid)
check(set(item) == {"id", "title", "price", "in_stock", "image"}, "в сетке только фото, название, цена (без описания)")
_, d = guest.call("GET", f"/api/products/{pid}", expect=200)
check(d["description"] == "Описание" and d["subtitle"] == "Заголовок", "в карточке товара есть заголовок и описание")

# --- корзина и заказ (гость, наложенный платёж)
_, c = guest.call("POST", "/api/cart/add", {"product_id": pid, "qty": 2}, expect=200)
check(c["count"] == 2 and c["total"] == 300000, "гость добавил 2 шт в корзину")
_, c = guest.call("POST", "/api/cart/add", {"product_id": pid, "qty": 50}, expect=200)
check(c["count"] == 5, "количество ограничено остатком на складе")
_, c = guest.call("POST", "/api/cart/set", {"product_id": pid, "qty": 1}, expect=200)
check(c["count"] == 1, "количество изменено")
s, _ = guest.call("POST", "/api/checkout", {"name": "Гость", "phone": "12", "address": "Самарканд", "payment_method": "cod"})
check(s == 400, "короткий телефон отвергнут")
_, o = guest.call("POST", "/api/checkout", {"name": "Гость", "phone": "+998 90 123 45 67", "address": "Самарканд, ул. Регистан 1",
                                            "payment_method": "cod"}, expect=200)
check(o["status"] == "new" and o["payment_status"] == "cod" and o["total"] == 150000, "заказ с оплатой при получении создан")
_, d = guest.call("GET", f"/api/products/{pid}")
check(d["stock"] == 4, "остаток уменьшился")
_, c = guest.call("GET", "/api/cart")
check(c["count"] == 0, "корзина очищена после заказа")
s, _ = Client().call("GET", f"/api/orders/{o['id']}")
check(s == 404, "чужой заказ без токена не виден")
_, oo = Client().call("GET", f"/api/orders/{o['id']}?token={o['token']}", expect=200)
check(oo["id"] == o["id"], "заказ виден по токену")

# --- регистрация, оплата картой
_, r = user.call("POST", "/api/register", {"email": "buyer@example.com", "password": "password123", "name": "Покупатель", "phone": "+998901112233"})
if "error" in (r if isinstance(r, dict) else {}):
    user.call("POST", "/api/login", {"email": "buyer@example.com", "password": "password123"}, expect=200)
s, _ = user.call("POST", "/api/register", {"email": "buyer@example.com", "password": "password123", "name": "X"})
check(s == 409, "повторная регистрация отклонена")
user.call("POST", "/api/cart/add", {"product_id": pid, "qty": 3}, expect=200)
_, o2 = user.call("POST", "/api/checkout", {"name": "Покупатель", "phone": "+998901112233", "address": "Ташкент",
                                           "payment_method": "card"}, expect=200)
check(o2["status"] == "awaiting_payment" and o2["payment_status"] == "pending", "заказ ожидает оплаты картой")
_, d = guest.call("GET", f"/api/products/{pid}")
check(d["stock"] == 1, "товар зарезервирован под неоплаченный заказ")
s, e = user.call("POST", f"/api/orders/{o2['id']}/pay", {"card": {"number": "4000 0000 0000 0002", "exp": "12/30", "cvc": "123"}})
check(s == 402, "тестовая карта отказа даёт 402")
s, e = user.call("POST", f"/api/orders/{o2['id']}/pay", {"card": {"number": "1234 5678 9012 3456", "exp": "12/30", "cvc": "123"}})
check(s == 402, "карта с неверным номером (Luhn) отвергнута")
s, e = user.call("POST", f"/api/orders/{o2['id']}/pay", {"card": {"number": "4242 4242 4242 4242", "exp": "01/20", "cvc": "123"}})
check(s == 402, "просроченная карта отвергнута")
s, paid = user.call("POST", f"/api/orders/{o2['id']}/pay", {"card": {"number": "4242 4242 4242 4242", "exp": "12/30", "cvc": "123"}})
check(s == 200 and paid["payment_status"] == "paid" and paid["status"] == "new", "успешная оплата тестовой картой")
s, _ = user.call("POST", f"/api/orders/{o2['id']}/pay", {"card": {"number": "4242 4242 4242 4242", "exp": "12/30", "cvc": "123"}})
check(s == 409, "повторная оплата невозможна")
_, mine = user.call("GET", "/api/orders", expect=200)
check(any(x["id"] == o2["id"] for x in mine["items"]), "заказ виден в истории покупателя")

# --- нехватка товара
_, c = user.call("POST", "/api/cart/add", {"product_id": pid, "qty": 5}, expect=200)
check(c["count"] == 1, "в корзину можно добавить только остаток (1 шт)")
s, _ = guest.call("POST", "/api/cart/add", {"product_id": pid, "qty": 1})
_, o3 = guest.call("POST", "/api/checkout", {"name": "Г", "phone": "+998901234567", "address": "адрес", "payment_method": "cod"}, expect=200)
s, e = user.call("POST", "/api/checkout", {"name": "Покупатель", "phone": "+998901112233", "address": "Ташкент", "payment_method": "cod"})
check(s in (400, 409), "нельзя оформить заказ на товар, который уже раскупили (нет oversell)")

# --- админ: заказы и статусы
_, ol = admin.call("GET", "/api/admin/orders", expect=200)
check(len(ol["items"]) >= 3, "админ видит все заказы")
s, _ = user.call("GET", "/api/admin/orders")
check(s == 403, "покупатель не имеет доступа к админ-API")
_, x = admin.call("PUT", f"/api/admin/orders/{o3['id']}", {"status": "cancelled"}, expect=200)
_, d = guest.call("GET", f"/api/products/{pid}")
check(x["status"] == "cancelled" and d["stock"] == 1, "отмена заказа возвращает товар на склад")
s, _ = admin.call("PUT", f"/api/admin/orders/{o3['id']}", {"status": "shipped"})
check(s == 409, "отменённый заказ нельзя оживить")
_, x = admin.call("PUT", f"/api/admin/orders/{o['id']}", {"status": "done"}, expect=200)
check(x["payment_status"] == "paid", "выполненный заказ с оплатой при получении помечается оплаченным")
_, st = admin.call("GET", "/api/admin/stats", expect=200)
check(st["revenue_paid"] >= 300000, "статистика выручки считается")

# --- скрытый товар и удаление
admin.call("PUT", f"/api/admin/products/{pid}", {"title": "Тест-товар 2", "price": 150000, "stock": 1, "active": False}, expect=200)
s, _ = guest.call("GET", f"/api/products/{pid}")
check(s == 404, "скрытый товар не виден покупателям")
admin.call("DELETE", f"/api/admin/products/{pid}", expect=200)
_, oo = Client().call("GET", f"/api/orders/{o['id']}?token={o['token']}", expect=200)
check(oo["items"][0]["title"] == "Тест-товар 2", "история заказа сохраняется после удаления товара")
st, _ = guest.call("GET", img_url)
check(st == 404, "файл картинки удалён вместе с товаром")

print(f"\nВсе проверки пройдены: {ok_count}")
