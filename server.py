#!/usr/bin/env python3
"""Интернет-магазин: бэкенд + раздача витрины. Только стандартная библиотека Python 3.9+.

Запуск:  python3 server.py        (по умолчанию http://127.0.0.1:8080)
"""
import base64
import collections
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import payments

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("SHOP_DATA", BASE / "data")).resolve()
UPLOADS = DATA / "uploads"
DB_PATH = DATA / "shop.db"
STATIC = BASE / "static"

SHOP_NAME = os.environ.get("SHOP_NAME", "Мой магазин")
CURRENCY_SYMBOL = os.environ.get("SHOP_CURRENCY_SYMBOL", "сум")
DECIMALS = int(os.environ.get("SHOP_DECIMALS", "0"))
SECURE_COOKIES = os.environ.get("SHOP_SECURE_COOKIES", "0") == "1"
TRUST_PROXY = os.environ.get("SHOP_TRUST_PROXY", "0") == "1"
ENABLE_COD = os.environ.get("SHOP_ENABLE_COD", "1") == "1"
PROVIDER = payments.get_provider()

SESSION_TTL = 30 * 86400
UNPAID_TTL = 30 * 60
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_IMAGES_PER_PRODUCT = 12
ORDER_STATUSES = ["awaiting_payment", "new", "processing", "shipped", "done", "cancelled"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '', pw_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL, last_seen INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '', price INTEGER NOT NULL, category TEXT NOT NULL DEFAULT '',
  stock INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS product_images(
  id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  filename TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_images_product ON product_images(product_id, position);
CREATE TABLE IF NOT EXISTS cart_items(
  session_token TEXT NOT NULL REFERENCES sessions(token) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  qty INTEGER NOT NULL, PRIMARY KEY(session_token, product_id));
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  token TEXT NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', total INTEGER NOT NULL,
  status TEXT NOT NULL, payment_method TEXT NOT NULL, payment_status TEXT NOT NULL,
  payment_ref TEXT NOT NULL DEFAULT '', pay_attempts INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS order_items(
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
  title TEXT NOT NULL, price INTEGER NOT NULL, qty INTEGER NOT NULL);
"""


# ---------------------------------------------------------------- база данных
def db():
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.create_function("ulower", 1, lambda s: (s or "").lower())
    return conn


def init_db():
    DATA.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    conn = db()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    conn.close()


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


DUMMY_HASH = hash_pw("dummy-password")


def ensure_admin(reset=False):
    conn = db()
    email = os.environ.get("ADMIN_EMAIL", "admin@shop.local").strip().lower()
    row = conn.execute("SELECT id FROM users WHERE is_admin=1 ORDER BY id LIMIT 1").fetchone()
    if row and not reset:
        conn.close()
        return
    pw = os.environ.get("ADMIN_PASSWORD") or secrets.token_urlsafe(9)
    if row:
        conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(pw), row["id"]))
        em = conn.execute("SELECT email FROM users WHERE id=?", (row["id"],)).fetchone()["email"]
    else:
        conn.execute("INSERT INTO users(email,name,pw_hash,is_admin,created_at) VALUES(?,?,?,1,?)",
                     (email, "Администратор", hash_pw(pw), int(time.time())))
        em = email
    conn.close()
    print("=" * 60)
    print("  Администратор магазина")
    print(f"  Логин (email): {em}")
    print(f"  Пароль:        {pw}")
    print("  Войдите на сайте и откройте раздел «Админка». Свой пароль можно задать")
    print("  переменной ADMIN_PASSWORD и командой: python3 server.py --reset-admin-password")
    print("=" * 60)


# ---------------------------------------------------------------- утилиты
class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


_rate = collections.defaultdict(collections.deque)
_rate_lock = threading.Lock()


def rate_limit(key, limit, window):
    now = time.time()
    with _rate_lock:
        dq = _rate[key]
        while dq and dq[0] < now - window:
            dq.popleft()
        if len(dq) >= limit:
            raise ApiError(429, "Слишком много попыток. Попробуйте позже.")
        dq.append(now)


def text(body, key, maxlen, required=False, label=None):
    v = body.get(key, "")
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ApiError(400, f"Поле «{label or key}» заполнено неверно")
    v = v.strip()
    if required and not v:
        raise ApiError(400, f"Заполните поле «{label or key}»")
    if len(v) > maxlen:
        raise ApiError(400, f"Поле «{label or key}» слишком длинное (максимум {maxlen} символов)")
    return v


def integer(body, key, lo, hi, label=None):
    v = body.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
        raise ApiError(400, f"Поле «{label or key}» должно быть целым числом")
    v = int(v)
    if not lo <= v <= hi:
        raise ApiError(400, f"Поле «{label or key}» вне допустимых пределов")
    return v


EMAIL_RX = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


def sniff_image(raw):
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw.startswith(b"GIF87a") or raw.startswith(b"GIF89a"):
        return ".gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


def user_dict(u):
    return {"id": u["id"], "email": u["email"], "name": u["name"], "phone": u["phone"], "is_admin": bool(u["is_admin"])}


COVER_SQL = "(SELECT filename FROM product_images WHERE product_id=p.id ORDER BY position, id LIMIT 1)"


def img_url(fn):
    return "/uploads/" + fn if fn else None


def restock(conn, order_id):
    conn.execute("""UPDATE products SET stock = stock + (SELECT COALESCE(SUM(qty),0) FROM order_items
                    WHERE order_id=? AND product_id=products.id)
                    WHERE id IN (SELECT product_id FROM order_items WHERE order_id=? AND product_id IS NOT NULL)""",
                 (order_id, order_id))


def expire_unpaid():
    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM orders WHERE status='awaiting_payment' AND created_at < ?", (int(time.time()) - UNPAID_TTL,))]
        for oid in ids:
            restock(conn, oid)
            conn.execute("UPDATE orders SET status='cancelled', payment_status='expired' WHERE id=?", (oid,))
        conn.execute("COMMIT")
    except Exception:
        traceback.print_exc()
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
    finally:
        conn.close()


def janitor():
    while True:
        time.sleep(60)
        try:
            expire_unpaid()
            conn = db()
            conn.execute("DELETE FROM sessions WHERE last_seen < ?", (int(time.time()) - SESSION_TTL,))
            conn.close()
        except Exception:
            traceback.print_exc()


# ---------------------------------------------------------------- маршруты
ROUTES = []


def route(method, pattern):
    rx = re.compile("^" + pattern + "$")

    def deco(fn):
        ROUTES.append((method, rx, fn))
        return fn
    return deco


def payment_methods():
    m = []
    if PROVIDER:
        m.append("card")
    if ENABLE_COD:
        m.append("cod")
    return m


@route("GET", r"/api/bootstrap")
def bootstrap(h):
    u = h.user()
    return {
        "config": {"shop_name": SHOP_NAME, "currency_symbol": CURRENCY_SYMBOL, "decimals": DECIMALS,
                   "payment_methods": payment_methods(),
                   "demo_payments": bool(PROVIDER and PROVIDER.name == "demo")},
        "user": user_dict(u) if u else None,
        "cart": cart_payload(h),
    }


# ---- каталог
@route("GET", r"/api/products")
def products_list(h):
    q = h.query.get("q", "").strip().lower()[:100]
    cat = h.query.get("category", "").strip()[:100]
    sort = h.query.get("sort", "new")
    where, args = ["p.active=1"], []
    if q:
        like = "%" + re.sub(r"([%_\\])", r"\\\1", q) + "%"
        where.append("(ulower(p.title) LIKE ? ESCAPE '\\' OR ulower(p.subtitle) LIKE ? ESCAPE '\\' "
                     "OR ulower(p.category) LIKE ? ESCAPE '\\')")
        args += [like, like, like]
    if cat:
        where.append("p.category=?")
        args.append(cat)
    order = {"price_asc": "p.price ASC, p.id DESC", "price_desc": "p.price DESC, p.id DESC"}.get(sort, "p.id DESC")
    try:
        limit = max(1, min(int(h.query.get("limit", 24)), 60))
        offset = max(0, int(h.query.get("offset", 0)))
    except ValueError:
        raise ApiError(400, "Некорректные параметры")
    w = " AND ".join(where)
    total = h.conn.execute(f"SELECT COUNT(*) c FROM products p WHERE {w}", args).fetchone()["c"]
    rows = h.conn.execute(
        f"SELECT p.id, p.title, p.price, p.stock, {COVER_SQL} AS cover FROM products p WHERE {w} "
        f"ORDER BY {order} LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    # В сетке — только фото, название и цена.
    return {"total": total, "items": [
        {"id": r["id"], "title": r["title"], "price": r["price"], "in_stock": r["stock"] > 0, "image": img_url(r["cover"])}
        for r in rows]}


@route("GET", r"/api/categories")
def categories(h):
    rows = h.conn.execute("SELECT DISTINCT category FROM products WHERE active=1 AND category<>'' ORDER BY category")
    return {"items": [r["category"] for r in rows]}


def full_product(conn, pid, admin=False):
    p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if not p or (not admin and not p["active"]):
        raise ApiError(404, "Товар не найден")
    imgs = conn.execute("SELECT id, filename FROM product_images WHERE product_id=? ORDER BY position, id", (pid,)).fetchall()
    d = {"id": p["id"], "title": p["title"], "subtitle": p["subtitle"], "description": p["description"],
         "price": p["price"], "category": p["category"], "stock": p["stock"],
         "images": [{"id": i["id"], "url": img_url(i["filename"])} for i in imgs]}
    if admin:
        d["active"] = bool(p["active"])
    return d


@route("GET", r"/api/products/(\d+)")
def product_get(h, pid):
    return full_product(h.conn, int(pid))


# ---- аккаунты
@route("POST", r"/api/register")
def register(h):
    rate_limit(("reg", h.ip()), 10, 3600)
    b = h.json()
    email = text(b, "email", 254, True, "Email").lower()
    if not EMAIL_RX.match(email):
        raise ApiError(400, "Укажите корректный email")
    pw = b.get("password")
    if not isinstance(pw, str) or len(pw) < 8 or len(pw) > 200:
        raise ApiError(400, "Пароль должен быть не короче 8 символов")
    name = text(b, "name", 100, True, "Имя")
    phone = text(b, "phone", 30, False, "Телефон")
    try:
        cur = h.conn.execute("INSERT INTO users(email,name,phone,pw_hash,created_at) VALUES(?,?,?,?,?)",
                             (email, name, phone, hash_pw(pw), int(time.time())))
    except sqlite3.IntegrityError:
        raise ApiError(409, "Пользователь с таким email уже существует")
    h.start_session(cur.lastrowid)
    return {"user": user_dict(h.user()), "cart": cart_payload(h)}


@route("POST", r"/api/login")
def login(h):
    b = h.json()
    email = text(b, "email", 254, True, "Email").lower()
    pw = b.get("password") if isinstance(b.get("password"), str) else ""
    rate_limit(("login-ip", h.ip()), 20, 600)
    rate_limit(("login-email", email), 8, 600)
    u = h.conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    ok = check_pw(pw, u["pw_hash"] if u else DUMMY_HASH)
    if not u or not ok:
        raise ApiError(401, "Неверный email или пароль")
    h.start_session(u["id"])
    return {"user": user_dict(u), "cart": cart_payload(h)}


@route("POST", r"/api/logout")
def logout(h):
    h.end_session()
    return {"ok": True}


# ---- корзина
def cart_payload(h):
    sess = h.session()
    if not sess:
        return {"items": [], "total": 0, "count": 0, "adjusted": False}
    rows = h.conn.execute(
        f"SELECT c.product_id, c.qty, p.title, p.price, p.stock, p.active, {COVER_SQL} AS cover "
        "FROM cart_items c JOIN products p ON p.id=c.product_id WHERE c.session_token=? ORDER BY c.rowid",
        (sess["token"],)).fetchall()
    items, adjusted = [], False
    for r in rows:
        qty = r["qty"]
        if not r["active"] or r["stock"] <= 0:
            h.conn.execute("DELETE FROM cart_items WHERE session_token=? AND product_id=?", (sess["token"], r["product_id"]))
            adjusted = True
            continue
        if qty > r["stock"]:
            qty, adjusted = r["stock"], True
            h.conn.execute("UPDATE cart_items SET qty=? WHERE session_token=? AND product_id=?",
                           (qty, sess["token"], r["product_id"]))
        items.append({"product_id": r["product_id"], "title": r["title"], "price": r["price"], "qty": qty,
                      "stock": r["stock"], "image": img_url(r["cover"]), "line_total": r["price"] * qty})
    return {"items": items, "total": sum(i["line_total"] for i in items),
            "count": sum(i["qty"] for i in items), "adjusted": adjusted}


def set_cart_qty(h, pid, qty):
    p = h.conn.execute("SELECT id, stock, active FROM products WHERE id=?", (pid,)).fetchone()
    if not p or not p["active"]:
        raise ApiError(404, "Товар не найден")
    sess = h.session(create=True)
    if qty <= 0:
        h.conn.execute("DELETE FROM cart_items WHERE session_token=? AND product_id=?", (sess["token"], pid))
        return
    if p["stock"] <= 0:
        raise ApiError(409, "Товара нет в наличии")
    qty = min(qty, p["stock"], 99)
    h.conn.execute("INSERT INTO cart_items(session_token,product_id,qty) VALUES(?,?,?) "
                   "ON CONFLICT(session_token,product_id) DO UPDATE SET qty=excluded.qty", (sess["token"], pid, qty))


@route("GET", r"/api/cart")
def cart_get(h):
    return cart_payload(h)


@route("POST", r"/api/cart/add")
def cart_add(h):
    b = h.json()
    pid = integer(b, "product_id", 1, 10 ** 12, "Товар")
    qty = integer(b, "qty", 1, 99, "Количество") if "qty" in b else 1
    sess = h.session(create=True)
    cur = h.conn.execute("SELECT qty FROM cart_items WHERE session_token=? AND product_id=?", (sess["token"], pid)).fetchone()
    set_cart_qty(h, pid, (cur["qty"] if cur else 0) + qty)
    return cart_payload(h)


@route("POST", r"/api/cart/set")
def cart_set(h):
    b = h.json()
    set_cart_qty(h, integer(b, "product_id", 1, 10 ** 12, "Товар"), integer(b, "qty", 0, 99, "Количество"))
    return cart_payload(h)


# ---- заказы
def order_dict(conn, o, with_token=False):
    items = conn.execute("SELECT title, price, qty FROM order_items WHERE order_id=? ORDER BY id", (o["id"],)).fetchall()
    d = {"id": o["id"], "status": o["status"], "payment_status": o["payment_status"],
         "payment_method": o["payment_method"], "total": o["total"], "name": o["name"], "phone": o["phone"],
         "email": o["email"], "address": o["address"], "note": o["note"], "created_at": o["created_at"],
         "items": [{"title": i["title"], "price": i["price"], "qty": i["qty"]} for i in items]}
    if with_token:
        d["token"] = o["token"]
    return d


@route("POST", r"/api/checkout")
def checkout(h):
    b = h.json()
    name = text(b, "name", 100, True, "Имя")
    phone = text(b, "phone", 30, True, "Телефон")
    if len(re.sub(r"\D", "", phone)) < 7:
        raise ApiError(400, "Укажите корректный телефон")
    email = text(b, "email", 254, False, "Email").lower()
    if email and not EMAIL_RX.match(email):
        raise ApiError(400, "Укажите корректный email")
    address = text(b, "address", 500, True, "Адрес доставки")
    note = text(b, "note", 1000, False, "Комментарий")
    method = b.get("payment_method")
    if method not in payment_methods():
        raise ApiError(400, "Выберите способ оплаты")
    sess = h.session()
    if not sess:
        raise ApiError(400, "Корзина пуста")
    rate_limit(("checkout", h.ip()), 20, 3600)
    user = h.user()
    conn = h.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            "SELECT c.product_id, c.qty, p.title, p.price, p.stock, p.active FROM cart_items c "
            "JOIN products p ON p.id=c.product_id WHERE c.session_token=? ORDER BY c.rowid", (sess["token"],)).fetchall()
        if not rows:
            raise ApiError(400, "Корзина пуста")
        total = 0
        for r in rows:
            if not r["active"] or r["stock"] < r["qty"]:
                raise ApiError(409, f"Товара «{r['title']}» недостаточно в наличии. Обновите корзину.")
            total += r["price"] * r["qty"]
        pay_status, status = ("cod", "new") if method == "cod" else ("pending", "awaiting_payment")
        token = secrets.token_urlsafe(16)
        cur = conn.execute(
            "INSERT INTO orders(user_id,token,name,phone,email,address,note,total,status,payment_method,payment_status,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (user["id"] if user else None, token, name, phone, email, address, note, total, status, method, pay_status, int(time.time())))
        oid = cur.lastrowid
        for r in rows:
            conn.execute("INSERT INTO order_items(order_id,product_id,title,price,qty) VALUES(?,?,?,?,?)",
                         (oid, r["product_id"], r["title"], r["price"], r["qty"]))
            conn.execute("UPDATE products SET stock=stock-? WHERE id=?", (r["qty"], r["product_id"]))
        conn.execute("DELETE FROM cart_items WHERE session_token=?", (sess["token"],))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    o = conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    return order_dict(conn, o, with_token=True)


def load_order_for(h, oid, token=None):
    o = h.conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not o:
        raise ApiError(404, "Заказ не найден")
    u = h.user()
    allowed = (u and (u["is_admin"] or o["user_id"] == u["id"])) or \
              (token and hmac.compare_digest(str(token), o["token"]))
    if not allowed:
        raise ApiError(404, "Заказ не найден")
    return o


@route("GET", r"/api/orders")
def my_orders(h):
    u = h.require_user()
    rows = h.conn.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 100", (u["id"],)).fetchall()
    return {"items": [order_dict(h.conn, o) for o in rows]}


@route("GET", r"/api/orders/(\d+)")
def order_get(h, oid):
    return order_dict(h.conn, load_order_for(h, int(oid), h.query.get("token")))


@route("POST", r"/api/orders/(\d+)/pay")
def order_pay(h, oid):
    if not PROVIDER:
        raise ApiError(400, "Онлайн-оплата отключена")
    b = h.json()
    o = load_order_for(h, int(oid), b.get("token"))
    if o["status"] != "awaiting_payment" or o["payment_method"] != "card":
        raise ApiError(409, "Этот заказ не ожидает оплаты (возможно, время на оплату истекло)")
    if o["created_at"] < int(time.time()) - UNPAID_TTL:
        expire_unpaid()
        raise ApiError(409, "Время на оплату истекло, заказ отменён. Оформите заказ заново.")
    if o["pay_attempts"] >= 8:
        raise ApiError(429, "Слишком много неудачных попыток оплаты")
    card = b.get("card")
    if not isinstance(card, dict):
        raise ApiError(400, "Введите данные карты")
    h.conn.execute("UPDATE orders SET pay_attempts=pay_attempts+1 WHERE id=?", (o["id"],))
    res = PROVIDER.charge(o["total"], CURRENCY_SYMBOL, card, o["id"])  # данные карты не сохраняются
    if not res.get("ok"):
        raise ApiError(402, res.get("error", "Оплата не прошла"))
    h.conn.execute("UPDATE orders SET status='new', payment_status='paid', payment_ref=? WHERE id=? AND status='awaiting_payment'",
                   (res.get("reference", ""), o["id"]))
    return order_dict(h.conn, h.conn.execute("SELECT * FROM orders WHERE id=?", (o["id"],)).fetchone())


# ---- админка
def product_fields(b):
    return {
        "title": text(b, "title", 200, True, "Название"),
        "subtitle": text(b, "subtitle", 300, False, "Заголовок"),
        "description": text(b, "description", 10000, False, "Описание"),
        "price": integer(b, "price", 0, 10 ** 12, "Цена"),
        "category": text(b, "category", 100, False, "Категория"),
        "stock": integer(b, "stock", 0, 10 ** 6, "Остаток"),
        "active": 1 if b.get("active", True) else 0,
    }


@route("GET", r"/api/admin/stats")
def admin_stats(h):
    h.require_admin()
    expire_unpaid()
    c = h.conn
    by = {r["status"]: r["c"] for r in c.execute("SELECT status, COUNT(*) c FROM orders GROUP BY status")}
    paid = c.execute("SELECT COALESCE(SUM(total),0) s FROM orders WHERE payment_status='paid'").fetchone()["s"]
    week = c.execute("SELECT COALESCE(SUM(total),0) s FROM orders WHERE payment_status='paid' AND created_at>?",
                     (int(time.time()) - 7 * 86400,)).fetchone()["s"]
    return {"products": c.execute("SELECT COUNT(*) c FROM products").fetchone()["c"],
            "users": c.execute("SELECT COUNT(*) c FROM users WHERE is_admin=0").fetchone()["c"],
            "orders_by_status": by, "revenue_paid": paid, "revenue_paid_7d": week}


@route("GET", r"/api/admin/products")
def admin_products(h):
    h.require_admin()
    rows = h.conn.execute(
        f"SELECT p.id, p.title, p.price, p.stock, p.active, p.category, {COVER_SQL} AS cover FROM products p ORDER BY p.id DESC").fetchall()
    return {"items": [{"id": r["id"], "title": r["title"], "price": r["price"], "stock": r["stock"],
                       "active": bool(r["active"]), "category": r["category"], "image": img_url(r["cover"])} for r in rows]}


@route("GET", r"/api/admin/products/(\d+)")
def admin_product_get(h, pid):
    h.require_admin()
    return full_product(h.conn, int(pid), admin=True)


@route("POST", r"/api/admin/products")
def admin_product_create(h):
    h.require_admin()
    f = product_fields(h.json())
    now = int(time.time())
    cur = h.conn.execute(
        "INSERT INTO products(title,subtitle,description,price,category,stock,active,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (f["title"], f["subtitle"], f["description"], f["price"], f["category"], f["stock"], f["active"], now, now))
    return full_product(h.conn, cur.lastrowid, admin=True)


@route("PUT", r"/api/admin/products/(\d+)")
def admin_product_update(h, pid):
    h.require_admin()
    pid = int(pid)
    full_product(h.conn, pid, admin=True)
    f = product_fields(h.json())
    h.conn.execute(
        "UPDATE products SET title=?,subtitle=?,description=?,price=?,category=?,stock=?,active=?,updated_at=? WHERE id=?",
        (f["title"], f["subtitle"], f["description"], f["price"], f["category"], f["stock"], f["active"], int(time.time()), pid))
    return full_product(h.conn, pid, admin=True)


def remove_files(names):
    for n in names:
        try:
            (UPLOADS / n).unlink()
        except OSError:
            pass


@route("DELETE", r"/api/admin/products/(\d+)")
def admin_product_delete(h, pid):
    h.require_admin()
    pid = int(pid)
    names = [r["filename"] for r in h.conn.execute("SELECT filename FROM product_images WHERE product_id=?", (pid,))]
    h.conn.execute("DELETE FROM products WHERE id=?", (pid,))
    remove_files(names)
    return {"ok": True}


@route("POST", r"/api/admin/products/(\d+)/images")
def admin_image_add(h, pid):
    h.require_admin()
    pid = int(pid)
    full_product(h.conn, pid, admin=True)
    data = h.json(limit=int(MAX_IMAGE_BYTES * 1.4) + 4096).get("data", "")
    if not isinstance(data, str):
        raise ApiError(400, "Некорректный файл")
    if data.startswith("data:"):
        data = data.split(",", 1)[-1]
    try:
        raw = base64.b64decode(data, validate=True)
    except Exception:
        raise ApiError(400, "Некорректный файл изображения")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ApiError(413, "Изображение слишком большое (максимум 6 МБ)")
    ext = sniff_image(raw)
    if not ext:
        raise ApiError(400, "Допустимы только изображения JPG, PNG, WebP, GIF")
    cnt = h.conn.execute("SELECT COUNT(*) c, COALESCE(MAX(position),-1) m FROM product_images WHERE product_id=?", (pid,)).fetchone()
    if cnt["c"] >= MAX_IMAGES_PER_PRODUCT:
        raise ApiError(409, f"Максимум {MAX_IMAGES_PER_PRODUCT} фото на товар")
    name = secrets.token_hex(16) + ext
    (UPLOADS / name).write_bytes(raw)
    h.conn.execute("INSERT INTO product_images(product_id,filename,position) VALUES(?,?,?)", (pid, name, cnt["m"] + 1))
    return full_product(h.conn, pid, admin=True)


@route("DELETE", r"/api/admin/images/(\d+)")
def admin_image_delete(h, iid):
    h.require_admin()
    r = h.conn.execute("SELECT product_id, filename FROM product_images WHERE id=?", (int(iid),)).fetchone()
    if not r:
        raise ApiError(404, "Фото не найдено")
    h.conn.execute("DELETE FROM product_images WHERE id=?", (int(iid),))
    remove_files([r["filename"]])
    return full_product(h.conn, r["product_id"], admin=True)


@route("POST", r"/api/admin/products/(\d+)/images/order")
def admin_image_order(h, pid):
    h.require_admin()
    pid = int(pid)
    ids = h.json().get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
        raise ApiError(400, "Некорректный порядок")
    for pos, iid in enumerate(ids):
        h.conn.execute("UPDATE product_images SET position=? WHERE id=? AND product_id=?", (pos, iid, pid))
    return full_product(h.conn, pid, admin=True)


@route("GET", r"/api/admin/orders")
def admin_orders(h):
    h.require_admin()
    expire_unpaid()
    st = h.query.get("status", "")
    if st and st not in ORDER_STATUSES:
        raise ApiError(400, "Неизвестный статус")
    rows = h.conn.execute("SELECT * FROM orders" + (" WHERE status=?" if st else "") + " ORDER BY id DESC LIMIT 300",
                          (st,) if st else ()).fetchall()
    return {"items": [order_dict(h.conn, o) for o in rows]}


@route("PUT", r"/api/admin/orders/(\d+)")
def admin_order_update(h, oid):
    h.require_admin()
    status = h.json().get("status")
    if status not in ORDER_STATUSES or status == "awaiting_payment":
        raise ApiError(400, "Недопустимый статус")
    conn = h.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        o = conn.execute("SELECT * FROM orders WHERE id=?", (int(oid),)).fetchone()
        if not o:
            raise ApiError(404, "Заказ не найден")
        if o["status"] == "cancelled" and status != "cancelled":
            raise ApiError(409, "Отменённый заказ нельзя вернуть в работу — оформите новый")
        if o["status"] == "awaiting_payment" and status != "cancelled":
            raise ApiError(409, "Заказ ещё не оплачен: можно только отменить")
        if status == "cancelled" and o["status"] != "cancelled":
            restock(conn, o["id"])
            pay = "refund_needed" if o["payment_status"] == "paid" else o["payment_status"]
            conn.execute("UPDATE orders SET status=?, payment_status=? WHERE id=?", (status, pay, o["id"]))
        else:
            pay = "paid" if (status == "done" and o["payment_status"] == "cod") else o["payment_status"]
            conn.execute("UPDATE orders SET status=?, payment_status=? WHERE id=?", (status, pay, o["id"]))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return order_dict(conn, conn.execute("SELECT * FROM orders WHERE id=?", (int(oid),)).fetchone())


# ---------------------------------------------------------------- HTTP
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
        ".ico": "image/x-icon", ".json": "application/json"}
UPLOAD_RX = re.compile(r"^[a-f0-9]{32}\.(jpg|png|gif|webp|svg)$")
CSP_PAGE = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Handler(BaseHTTPRequestHandler):
    server_version = "Shop"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def ip(self):
        if TRUST_PROXY:
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return self.client_address[0]

    # ---- сессии
    def session(self, create=False):
        if self._sess is not None:
            return self._sess
        token = None
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid":
                token = v
        now = int(time.time())
        if token:
            r = self.conn.execute("SELECT * FROM sessions WHERE token=? AND last_seen>?", (token, now - SESSION_TTL)).fetchone()
            if r:
                if now - r["last_seen"] > 3600:
                    self.conn.execute("UPDATE sessions SET last_seen=? WHERE token=?", (now, token))
                self._sess = {"token": r["token"], "user_id": r["user_id"]}
                return self._sess
        if create:
            return self._new_session(None)
        return None

    def _new_session(self, user_id):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        self.conn.execute("INSERT INTO sessions(token,user_id,created_at,last_seen) VALUES(?,?,?,?)", (token, user_id, now, now))
        self._sess = {"token": token, "user_id": user_id}
        self._set_cookie(token, SESSION_TTL)
        return self._sess

    def _set_cookie(self, value, max_age):
        c = f"sid={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        if SECURE_COOKIES:
            c += "; Secure"
        self._cookies.append(c)

    def start_session(self, user_id):
        old = self.session()
        guest_cart = []
        if old and not old["user_id"]:
            guest_cart = self.conn.execute("SELECT product_id, qty FROM cart_items WHERE session_token=?", (old["token"],)).fetchall()
        if old:
            self.conn.execute("DELETE FROM sessions WHERE token=?", (old["token"],))
        self._sess = None
        new = self._new_session(user_id)
        for r in guest_cart:
            self.conn.execute("INSERT OR IGNORE INTO cart_items(session_token,product_id,qty) VALUES(?,?,?)",
                              (new["token"], r["product_id"], r["qty"]))

    def end_session(self):
        s = self.session()
        if s:
            self.conn.execute("DELETE FROM sessions WHERE token=?", (s["token"],))
        self._sess = None
        self._set_cookie("", 0)

    def user(self):
        s = self.session()
        if not s or not s["user_id"]:
            return None
        return self.conn.execute("SELECT * FROM users WHERE id=?", (s["user_id"],)).fetchone()

    def require_user(self):
        u = self.user()
        if not u:
            raise ApiError(401, "Войдите в аккаунт")
        return u

    def require_admin(self):
        u = self.user()
        if not u:
            raise ApiError(401, "Войдите в аккаунт")
        if not u["is_admin"]:
            raise ApiError(403, "Недостаточно прав")
        return u

    # ---- тело запроса
    def json(self, limit=65536):
        if self._body is None:
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ApiError(413, "Слишком большой запрос")
            raw = self.rfile.read(n) if n else b""
            try:
                self._body = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                raise ApiError(400, "Некорректный JSON")
            if not isinstance(self._body, dict):
                raise ApiError(400, "Некорректный запрос")
        return self._body

    # ---- ответы
    def _headers(self, status, ctype, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        for c in self._cookies:
            self.send_header("Set-Cookie", c)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body), {"Cache-Control": "no-store"})
        self.wfile.write(body)

    def serve_file(self, path, ctype, extra):
        data = path.read_bytes()
        self._headers(200, ctype, len(data), extra)
        self.wfile.write(data)

    def serve_static(self, p):
        if p.startswith("/uploads/"):
            name = p[len("/uploads/"):]
            f = UPLOADS / name
            if not UPLOAD_RX.match(name) or not f.is_file():
                raise ApiError(404, "Не найдено")
            return self.serve_file(f, MIME[f.suffix], {
                "Cache-Control": "public, max-age=31536000, immutable",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})
        rel = "index.html" if p in ("", "/") else p.lstrip("/")
        f = (STATIC / rel).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            raise ApiError(404, "Не найдено")
        ctype = MIME.get(f.suffix, mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        extra = {"Cache-Control": "no-cache"}
        if f.suffix == ".html":
            extra["Content-Security-Policy"] = CSP_PAGE
        self.serve_file(f, ctype, extra)

    # ---- диспетчер
    def do_GET(self): self.handle_any("GET")
    def do_POST(self): self.handle_any("POST")
    def do_PUT(self): self.handle_any("PUT")
    def do_DELETE(self): self.handle_any("DELETE")

    def handle_any(self, method):
        u = urlparse(self.path)
        self.query = {k: v[0] for k, v in parse_qs(u.query).items()}
        self._cookies, self._sess, self._body, self.conn = [], None, None, None
        try:
            if u.path.startswith("/api/"):
                self.conn = db()
                try:
                    self.dispatch_api(method, u.path)
                finally:
                    self.conn.close()
            elif method == "GET":
                self.serve_static(u.path)
            else:
                raise ApiError(405, "Метод не поддерживается")
        except ApiError as e:
            self.send_json(e.status, {"error": e.msg})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self.send_json(500, {"error": "Внутренняя ошибка сервера"})
            except Exception:
                pass

    def dispatch_api(self, method, path):
        if method != "GET":
            if self.headers.get("X-Requested-With") != "shop":
                raise ApiError(403, "Запрос отклонён")
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                raise ApiError(403, "Запрос отклонён")
        allowed = False
        for m, rx, fn in ROUTES:
            mt = rx.match(path)
            if mt:
                allowed = True
                if m == method:
                    return self.send_json(200, fn(self, *mt.groups()))
        raise ApiError(405 if allowed else 404, "Не найдено")


def main():
    init_db()
    if "--reset-admin-password" in sys.argv:
        ensure_admin(reset=True)
        return
    ensure_admin()
    host = os.environ.get("SHOP_HOST", "127.0.0.1")
    port = int(os.environ.get("SHOP_PORT", "8080"))
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=janitor, daemon=True).start()
    print(f"Магазин запущен: http://{host}:{port}  (данные: {DATA})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")


if __name__ == "__main__":
    main()
