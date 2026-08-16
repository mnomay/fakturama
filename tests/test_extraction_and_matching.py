from decimal import Decimal

import pytest

from fakturama_itc.exceptions import ManualReviewRequired
from fakturama_itc.extract import parse_ocr_text, validate_arithmetic
from fakturama_itc.matching import classify_debtor_rows, product_sku_exact, vat_row_exact
from fakturama_itc.models import Address, Debtor, ExtractedOrder, LineItem, PaidStatus
from fakturama_itc.money import gross_from_net, line_net, money
from fakturama_itc.sample_image import SAMPLE


def test_line_net_and_gross_match_the_spec():
    assert line_net(Decimal("4"), Decimal("29.90"), Decimal("0")) == Decimal("119.60")
    assert line_net(Decimal("4"), Decimal("4.50"), Decimal("10")) == Decimal("16.20")
    assert gross_from_net(Decimal("29.90"), Decimal("19")) == Decimal("35.58")
    assert gross_from_net(Decimal("4.50"), Decimal("19")) == Decimal("5.36")


def test_sample_json_reconciles():
    order = ExtractedOrder.model_validate(SAMPLE)
    validate_arithmetic(order)
    assert order.computed_total_net == Decimal("135.80")
    assert order.computed_vat == Decimal("25.80")
    assert order.computed_total == Decimal("161.60")
    assert order.paid_status is PaidStatus.PAID
    assert order.items[0].vat_name == "VAT 19%"


def test_broken_total_stops_for_review():
    order = ExtractedOrder.model_validate(SAMPLE)
    order.source_total = money("999.00")
    with pytest.raises(ManualReviewRequired):
        validate_arithmetic(order)


def test_paid_without_date_stops():
    order = ExtractedOrder.model_validate(SAMPLE)
    order.payment_date = None
    with pytest.raises(ManualReviewRequired):
        validate_arithmetic(order)


def test_debtor_exact_match_requires_all_five_fields():
    debtor = Debtor(
        company="Nordlicht GmbH",
        first_name="Anna",
        last_name="Becker",
        billing=Address(zip="10115", city="Berlin"),
    )
    exact = {
        "company": "Nordlicht GmbH",
        "first_name": "Anna",
        "name": "Becker",
        "zip": "10115",
        "city": "Berlin",
    }
    assert classify_debtor_rows(debtor, [exact]) == "select"
    near = dict(exact, zip="10117")
    assert classify_debtor_rows(debtor, [near]) == "none"
    assert classify_debtor_rows(debtor, [exact, dict(exact)]) == "ambiguous"


def test_product_sku_and_vat_rules():
    item = LineItem(
        sku="LED-PANEL-60",
        description="LED Panel 60x60 40W",
        quantity="4",
        unit_net="29.90",
        vat_pct="19",
    )
    assert product_sku_exact(item, ["LED-PANEL-60"]) == "select"
    assert product_sku_exact(item, ["LED-PANEL-60", "LED-PANEL-60"]) == "ambiguous"
    assert product_sku_exact(item, ["OTHER"]) == "none"
    assert vat_row_exact(item, "VAT 19%", Decimal("19"), "S (Standard rate)")
    assert not vat_row_exact(item, "VAT 19%", Decimal("7"), "S (Standard rate)")
    assert not vat_row_exact(item, "VAT 19%", Decimal("19"), "Z")


OCR_SAMPLE = """
PURCHASE ORDER
PO Number: PO-2026-0847
Order Date: 12.03.2026
Payment Method: Bank Transfer
Paid Status: PAID
Payment Date: 20.03.2026

Bill To:
Company: Nordlicht GmbH
Contact: Anna Becker
Alias: Nordlicht
Street: Musterstraße 12
ZIP / City: 10115 Berlin
Country: Germany
E-Mail: anna.becker@nordlicht.example
Telephone: +49 30 1234567

SKU Description Qty Unit Net VAT % Discount % Line Total
LED-PANEL-60 LED Panel 60x60 40W 4 29.90 19 0 119.60
CABLE-3M Power Cable 3m 4 4.50 19 10 16.20

Subtotal (Net): 135.80
VAT 19%: 25.80
Total: 161.60
"""


def test_heuristic_ocr_parse_of_sample_layout():
    order = parse_ocr_text(OCR_SAMPLE)
    assert order is not None
    validate_arithmetic(order)
    assert order.external_reference == "PO-2026-0847"
    assert order.debtor.company == "Nordlicht GmbH"
    assert [item.sku for item in order.items] == ["LED-PANEL-60", "CABLE-3M"]


def test_offspace_and_menubar_windows_are_not_the_main_window():
    from fakturama_itc.uia.macos_ax import pick_fakturama_bounds

    # Live dump from a run where Fakturama was on another Space: capturing the
    # 1792×1120 (0,0) window photographed the wallpaper, not the app.
    offspace = [
        {"owner": "Fakturama", "layer": 0, "x": 0, "y": -44, "w": 1792, "h": 44},
        {"owner": "Fakturama", "layer": 102, "x": 100, "y": 100, "w": 1, "h": 1},
        {"owner": "Fakturama", "layer": 0, "x": 0, "y": 0, "w": 1792, "h": 24},
        {"owner": "Fakturama", "layer": 0, "x": 0, "y": 10000, "w": 299, "h": 810},
    ]
    assert pick_fakturama_bounds(offspace) is None

    onscreen = offspace + [
        {"owner": "Fakturama", "layer": 0, "x": 0, "y": 0, "w": 1792, "h": 1120},
        {"owner": "Fakturama", "layer": 0, "x": 29, "y": 68, "w": 1120, "h": 700},
    ]
    assert pick_fakturama_bounds(onscreen) == (29.0, 68.0, 1120.0, 700.0)


def test_ax_point_decoding_uses_none_value_ptr():
    import sys

    if sys.platform != "darwin":
        pytest.skip("macOS AXValue")
    from ApplicationServices import AXValueCreate, AXValueGetValue, kAXValueCGPointType
    from Quartz import CGPoint

    from fakturama_itc.uia.macos_ax import MacOSAXDriver

    value = AXValueCreate(kAXValueCGPointType, CGPoint(128.0, 64.5))
    x, y = MacOSAXDriver()._decode_geom(value, point=True)
    assert (x, y) == (128.0, 64.5)


def test_english_order_date_matches_fakturama_cdatetime():
    from datetime import date

    from fakturama_itc.flow import format_order_date

    assert format_order_date(date(2026, 3, 12)) == "12 Mar 2026"
    assert format_order_date(date(2026, 8, 15)) == "15 Aug 2026"
