"""Money helpers. Arithmetic is the source of truth for prices and totals."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

TWOPLACES = Decimal("0.01")


def money(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value.quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    if value is None or value == "":
        return Decimal("0.00")
    text = str(value).strip().replace(" ", "").replace("€", "").replace("$", "")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        if len(parts[-1]) in {1, 2}:
            text = text.replace(",", ".")
        else:
            text = text.replace(",", "")
    return Decimal(text).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def pct(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().replace("%", "").replace(",", ".")
    return Decimal(text)


def line_net(quantity: Decimal, unit_net: Decimal, discount_pct: Decimal) -> Decimal:
    factor = (Decimal("100") - discount_pct) / Decimal("100")
    return money(quantity * unit_net * factor)


def gross_from_net(unit_net: Decimal, vat_pct: Decimal) -> Decimal:
    return money(unit_net * (Decimal("1") + vat_pct / Decimal("100")))


def nearly_equal(left: Decimal, right: Decimal, tolerance: Decimal = Decimal("0.02")) -> bool:
    return abs(money(left) - money(right)) <= tolerance
