"""Deterministic sample purchase order used for extraction tests and dry-runs."""

from __future__ import annotations

import json
from pathlib import Path

SAMPLE = {
    "order_date": "2026-03-12",
    "external_reference": "PO-2026-0847",
    "debtor": {
        "company": "Nordlicht GmbH",
        "first_name": "Anna",
        "last_name": "Becker",
        "alias": "Nordlicht",
        "billing": {
            "street": "Musterstraße 12",
            "zip": "10115",
            "city": "Berlin",
            "country": "Germany",
            "email": "anna.becker@nordlicht.example",
            "telephone": "+49 30 1234567",
            "district": "",
            "address_spec": "",
            "additional_name": "",
        },
        "delivery": None,
        "payment_method": "Bank Transfer",
        "email": "anna.becker@nordlicht.example",
        "telephone": "+49 30 1234567",
    },
    "items": [
        {
            "sku": "LED-PANEL-60",
            "description": "LED Panel 60x60 40W",
            "quantity": "4.00",
            "unit_net": "29.90",
            "vat_pct": "19",
            "discount_pct": "0",
            "source_total": "119.60",
        },
        {
            "sku": "CABLE-3M",
            "description": "Power Cable 3m",
            "quantity": "4.00",
            "unit_net": "4.50",
            "vat_pct": "19",
            "discount_pct": "10",
            "source_total": "16.20",
        },
    ],
    "payment_method": "Bank Transfer",
    "paid_status": "PAID",
    "payment_date": "2026-03-20",
    "shipping_name": "Free of shipping costs",
    "shipping_amount": "0.00",
    "order_discount_pct": "0",
    "source_total_net": "135.80",
    "source_vat": "25.80",
    "source_total": "161.60",
}


def write_sample(directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "sample_order.json"
    json_path.write_text(json.dumps(SAMPLE, indent=2) + "\n", encoding="utf-8")
    png_path = directory / "sample_order.png"
    _draw(png_path)
    return png_path, json_path


def _draw(path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    width, height = 1240, 1754
    img = Image.new("RGB", (width, height), "#f7f4ee")
    draw = ImageDraw.Draw(img)
    try:
        title_font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 36)
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 22)
        small = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 18)
    except OSError:
        title_font = font = small = ImageFont.load_default()

    draw.rectangle((0, 0, width, 110), fill="#1f3d5a")
    draw.text((48, 36), "PURCHASE ORDER", fill="white", font=title_font)

    y = 140
    meta = [
        "PO Number: PO-2026-0847",
        "Order Date: 12.03.2026",
        "Payment Method: Bank Transfer",
        "Paid Status: PAID",
        "Payment Date: 20.03.2026",
    ]
    for line in meta:
        draw.text((48, y), line, fill="#1f3d5a", font=font)
        y += 34

    y += 16
    draw.text((48, y), "Bill To / Debtor", fill="#1f3d5a", font=title_font)
    y += 48
    for line in [
        "Company: Nordlicht GmbH",
        "Contact: Anna Becker",
        "Alias: Nordlicht",
        "Street: Musterstraße 12",
        "ZIP / City: 10115 Berlin",
        "Country: Germany",
        "E-Mail: anna.becker@nordlicht.example",
        "Telephone: +49 30 1234567",
    ]:
        draw.text((48, y), line, fill="#222", font=font)
        y += 32

    y += 24
    draw.text((48, y), "Items", fill="#1f3d5a", font=title_font)
    y += 48
    headers = ["SKU", "Description", "Qty", "Unit Net", "VAT %", "Discount %", "Line Total"]
    xs = [48, 230, 560, 650, 800, 920, 1080]
    for x, h in zip(xs, headers):
        draw.text((x, y), h, fill="#1f3d5a", font=small)
    y += 36
    draw.line((48, y, 1190, y), fill="#1f3d5a", width=2)
    y += 16
    rows = [
        ("LED-PANEL-60", "LED Panel 60x60 40W", "4", "29.90", "19", "0", "119.60"),
        ("CABLE-3M", "Power Cable 3m", "4", "4.50", "19", "10", "16.20"),
    ]
    for row in rows:
        for x, cell in zip(xs, row):
            draw.text((x, y), cell, fill="#222", font=small)
        y += 36

    y += 36
    for line in [
        "Subtotal (Net): 135.80",
        "VAT 19%: 25.80",
        "Shipping: 0.00",
        "Total: 161.60",
    ]:
        draw.text((800, y), line, fill="#1f3d5a", font=font)
        y += 34

    draw.text((48, 1680), "Source document for Fakturama Image-to-Cash automation", fill="#666", font=small)
    img.save(path)
