"""Exact-match rules from the Order-first spec. Ambiguity → manual review."""

from __future__ import annotations

from decimal import Decimal

from fakturama_itc.models import Debtor, LineItem


def _n(text: object) -> str:
    return " ".join(str(text or "").split()).casefold()


def debtor_row_exact(debtor: Debtor, row: dict[str, str]) -> bool:
    """Exact only when Company, First Name, Name, ZIP, and City all match."""
    checks = {
        "company": debtor.company,
        "first_name": debtor.first_name,
        "name": debtor.last_name,
        "zip": debtor.billing.zip,
        "city": debtor.billing.city,
    }
    for key, expected in checks.items():
        if not expected:
            continue
        if _n(row.get(key)) != _n(expected):
            return False
    return True


def classify_debtor_rows(debtor: Debtor, rows: list[dict[str, str]]) -> str:
    exact = [row for row in rows if debtor_row_exact(debtor, row)]
    if len(exact) == 1:
        return "select"
    if len(exact) > 1:
        return "ambiguous"
    if rows:
        return "none"
    return "none"


def product_sku_exact(item: LineItem, visible_skus: list[str]) -> str:
    hits = [sku for sku in visible_skus if _n(sku) == _n(item.sku)]
    if len(hits) == 1:
        return "select"
    if len(hits) > 1:
        return "ambiguous"
    return "none"


def vat_row_exact(item: LineItem, name: str, value: Decimal, e_invoice_code: str) -> bool:
    return (
        _n(name) == _n(item.vat_name)
        and value == item.vat_pct
        and e_invoice_code.strip().upper().startswith("S")
    )
