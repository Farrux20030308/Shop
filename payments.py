"""Платёжный модуль.

Сейчас подключён ТЕСТОВЫЙ провайдер (demo): он проверяет данные карты, но реальные
деньги НЕ списывает. Данные карты нигде не сохраняются и не пишутся в логи.

Чтобы принимать настоящие платежи, добавьте свой класс-провайдер (Payme, Click, Stripe и т. д.)
с методом charge(...) и зарегистрируйте его в PROVIDERS. Для боевой работы рекомендуется
не принимать карту на своём сервере, а перенаправлять покупателя на страницу оплаты
провайдера (hosted checkout) и подтверждать оплату по webhook — так вы не попадаете
под требования PCI DSS к хранению и передаче данных карт. См. README.md.
"""
import os
import re
import secrets
import time


def luhn_ok(number: str) -> bool:
    total, alt = 0, False
    for ch in reversed(number):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


class DemoProvider:
    name = "demo"
    DECLINE_NUMBER = "4000000000000002"

    def charge(self, amount: int, currency: str, card: dict, order_id: int) -> dict:
        number = re.sub(r"\D", "", str(card.get("number", "")))
        if not (13 <= len(number) <= 19) or not luhn_ok(number):
            return {"ok": False, "error": "Неверный номер карты"}

        m = re.fullmatch(r"\s*(\d{1,2})\s*/\s*(\d{2}|\d{4})\s*", str(card.get("exp", "")))
        if not m:
            return {"ok": False, "error": "Срок действия укажите в формате ММ/ГГ"}
        month, year = int(m.group(1)), int(m.group(2))
        if year < 100:
            year += 2000
        if not 1 <= month <= 12:
            return {"ok": False, "error": "Неверный месяц в сроке действия"}
        now = time.gmtime()
        if (year, month) < (now.tm_year, now.tm_mon):
            return {"ok": False, "error": "Срок действия карты истёк"}

        if not re.fullmatch(r"\d{3,4}", str(card.get("cvc", ""))):
            return {"ok": False, "error": "Неверный CVC"}

        if number == self.DECLINE_NUMBER:
            return {"ok": False, "error": "Банк отклонил операцию (тестовая карта отказа)"}

        return {"ok": True, "reference": "demo_" + secrets.token_hex(8)}


PROVIDERS = {"demo": DemoProvider}


def get_provider():
    name = os.environ.get("SHOP_PAYMENT_PROVIDER", "demo").strip().lower()
    if name in ("", "none", "off"):
        return None
    cls = PROVIDERS.get(name)
    if cls is None:
        raise SystemExit(f"Неизвестный платёжный провайдер: {name!r}. Доступно: {', '.join(PROVIDERS)} или none")
    return cls()
