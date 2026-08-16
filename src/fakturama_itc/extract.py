"""Image → structured ExtractedOrder.

Combines preprocessing, OCR, optional vision-language extraction, and
arithmetic validation. Money fields are accepted only when they reconcile.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from fakturama_itc.exceptions import ExtractionError, ManualReviewRequired
from fakturama_itc.models import (
    Address,
    Debtor,
    ExtractedOrder,
    FieldConfidence,
    LineItem,
    PaidStatus,
)
from fakturama_itc.money import line_net, money, nearly_equal


LOW_CONFIDENCE = 0.55


def extract_order(image_path: Path, *, extracted_json: Path | None = None) -> ExtractedOrder:
    image_path = image_path.expanduser().resolve()
    if extracted_json:
        order = ExtractedOrder.model_validate_json(extracted_json.read_text(encoding="utf-8"))
        order.source_image = str(image_path)
        validate_arithmetic(order)
        return order

    original = image_path
    working = preprocess(image_path)
    ocr_text, ocr_blocks = run_ocr(working)
    llm_payload = run_llm_extract(original)
    merged = merge_sources(ocr_text, ocr_blocks, llm_payload, original)
    validate_arithmetic(merged)
    reject_low_confidence_identity(merged)
    return merged


def preprocess(image_path: Path) -> Path:
    """Deskew/contrast a working copy. The original file is never overwritten."""
    try:
        from PIL import Image, ImageFilter, ImageOps
    except ImportError:
        return image_path

    image = Image.open(image_path).convert("RGB")
    image = ImageOps.autocontrast(image, cutoff=1)
    image = image.filter(ImageFilter.MedianFilter(size=3))
    out = image_path.parent / f"{image_path.stem}.preprocessed.png"
    image.save(out)
    return out


def run_ocr(image_path: Path) -> tuple[str, list[dict[str, Any]]]:
    text, blocks = _apple_vision_ocr(image_path)
    if text.strip():
        return text, blocks
    text, blocks = _tesseract_ocr(image_path)
    return text, blocks


def _apple_vision_ocr(image_path: Path) -> tuple[str, list[dict[str, Any]]]:
    try:
        import Vision
        from Foundation import NSURL
        from Quartz import CIImage
    except ImportError:
        return "", []

    url = NSURL.fileURLWithPath_(str(image_path))
    ci_image = CIImage.imageWithContentsOfURL_(url)
    if ci_image is None:
        return "", []

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    handler = Vision.VNImageRequestHandler.alloc().initWithCIImage_options_(ci_image, None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        return "", []

    blocks: list[dict[str, Any]] = []
    lines: list[str] = []
    observations = request.results() or []
    for obs in observations:
        candidate = obs.topCandidates_(1)[0]
        box = obs.boundingBox()
        blocks.append(
            {
                "text": str(candidate.string()),
                "confidence": float(candidate.confidence()),
                "box": (box.origin.x, box.origin.y, box.size.width, box.size.height),
            }
        )
        lines.append(str(candidate.string()))
    return "\n".join(lines), blocks


def _tesseract_ocr(image_path: Path) -> tuple[str, list[dict[str, Any]]]:
    import shutil
    import subprocess

    if not shutil.which("tesseract"):
        return "", []
    proc = subprocess.run(
        ["tesseract", str(image_path), "stdout", "-l", "eng+deu"],
        capture_output=True,
        text=True,
        check=False,
    )
    text = proc.stdout or ""
    blocks = [{"text": line, "confidence": 0.7, "box": None} for line in text.splitlines() if line.strip()]
    return text, blocks


def run_llm_extract(image_path: Path) -> dict[str, Any] | None:
    import os

    if os.environ.get("OPENAI_API_KEY"):
        return _openai_extract(image_path)
    if os.environ.get("ANTHROPIC_API_KEY"):
        return _anthropic_extract(image_path)
    return None


SCHEMA_HINT = """
Return JSON only, matching this shape:
{
  "order_date": "YYYY-MM-DD",
  "external_reference": "string",
  "debtor": {
    "company": "string",
    "first_name": "string",
    "last_name": "string",
    "alias": "string",
    "billing": {
      "street": "string", "zip": "string", "city": "string",
      "country": "string", "email": "string", "telephone": "string",
      "district": "", "address_spec": "", "additional_name": ""
    },
    "delivery": null,
    "payment_method": "Bank Transfer|Credit Card|SEPA Direct Debit|...",
    "email": "string",
    "telephone": "string"
  },
  "items": [
    {
      "sku": "string",
      "description": "string",
      "quantity": "4.00",
      "unit_net": "29.90",
      "vat_pct": "19",
      "discount_pct": "0",
      "source_total": "119.60"
    }
  ],
  "payment_method": "Bank Transfer",
  "paid_status": "PAID|UNPAID",
  "payment_date": "YYYY-MM-DD or null",
  "shipping_amount": "0.00",
  "order_discount_pct": "0",
  "source_total_net": "135.80",
  "source_vat": "25.80",
  "source_total": "161.60",
  "field_confidence": {"order_date": 0.9, "items": 0.8}
}
Use exact printed values. Do not invent SKUs, VAT rates, or payment dates.
If billing and delivery are the same, set delivery to null.
"""


def _openai_extract(image_path: Path) -> dict[str, Any] | None:
    import base64
    import os
    import urllib.request

    raw = base64.b64encode(image_path.read_bytes()).decode("ascii")
    body = {
        "model": os.environ.get("OPENAI_VISION_MODEL", "gpt-4o"),
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": "You extract purchase-order fields for Fakturama. " + SCHEMA_HINT,
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Extract the order from this image."},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{raw}"}},
                ],
            },
        ],
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        content = payload["choices"][0]["message"]["content"]
        return json.loads(content)
    except Exception:
        return None


def _anthropic_extract(image_path: Path) -> dict[str, Any] | None:
    import base64
    import os
    import urllib.request

    media = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
    raw = base64.b64encode(image_path.read_bytes()).decode("ascii")
    body = {
        "model": os.environ.get("ANTHROPIC_VISION_MODEL", "claude-sonnet-4-5"),
        "max_tokens": 2000,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": media, "data": raw},
                    },
                    {"type": "text", "text": "Extract the purchase order. " + SCHEMA_HINT},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"],
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = "".join(block.get("text", "") for block in payload.get("content", []))
        return json.loads(_strip_fence(text))
    except Exception:
        return None


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    return text


def merge_sources(
    ocr_text: str,
    ocr_blocks: list[dict[str, Any]],
    llm_payload: dict[str, Any] | None,
    image_path: Path,
) -> ExtractedOrder:
    heuristic = parse_ocr_text(ocr_text)
    if llm_payload:
        try:
            order = ExtractedOrder.model_validate(_normalize_payload(llm_payload))
        except Exception:
            if heuristic is None:
                raise ExtractionError("LLM payload was not valid and OCR parse failed.")
            order = heuristic
        else:
            if heuristic is not None:
                order = _prefer_ocr_money(order, heuristic)
    elif heuristic is not None:
        order = heuristic
    else:
        raise ExtractionError(
            "Could not extract a structured order. Provide --from-json or an OPENAI_API_KEY / ANTHROPIC_API_KEY."
        )

    order.ocr_text = ocr_text
    order.source_image = str(image_path)
    if ocr_blocks:
        mean_conf = sum(float(b.get("confidence") or 0) for b in ocr_blocks) / max(len(ocr_blocks), 1)
        order.field_confidence.setdefault(
            "ocr", FieldConfidence(value="blocks", confidence=mean_conf, source="ocr")
        )
    return order


def _normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    debtor = payload.get("debtor") or {}
    billing = debtor.get("billing") or {}
    if not debtor.get("email"):
        debtor["email"] = billing.get("email") or ""
    if not debtor.get("telephone"):
        debtor["telephone"] = billing.get("telephone") or ""
    if not debtor.get("payment_method"):
        debtor["payment_method"] = payload.get("payment_method") or ""
    payload["debtor"] = debtor
    if not payload.get("payment_method"):
        payload["payment_method"] = debtor.get("payment_method") or ""
    conf = payload.pop("field_confidence", None)
    if isinstance(conf, dict):
        payload["field_confidence"] = {
            key: FieldConfidence(value=payload.get(key), confidence=float(val), source="llm")
            if not isinstance(val, dict)
            else FieldConfidence(**val)
            for key, val in conf.items()
        }
    return payload


def _prefer_ocr_money(llm_order: ExtractedOrder, ocr_order: ExtractedOrder) -> ExtractedOrder:
    """Keep LLM layout (names, addresses) but trust OCR digits when they parse cleanly."""
    if ocr_order.items and len(ocr_order.items) == len(llm_order.items):
        merged_items = []
        for llm_item, ocr_item in zip(llm_order.items, ocr_order.items):
            if ocr_item.sku:
                llm_item.sku = ocr_item.sku
            llm_item.quantity = ocr_item.quantity or llm_item.quantity
            llm_item.unit_net = ocr_item.unit_net or llm_item.unit_net
            llm_item.vat_pct = ocr_item.vat_pct or llm_item.vat_pct
            llm_item.discount_pct = ocr_item.discount_pct
            llm_item.source_total = ocr_item.source_total or llm_item.source_total
            merged_items.append(llm_item)
        llm_order.items = merged_items
    for attr in ("source_total_net", "source_vat", "source_total", "external_reference", "order_date"):
        ocr_val = getattr(ocr_order, attr)
        if ocr_val not in (None, "", []):
            setattr(llm_order, attr, ocr_val)
    return llm_order


def parse_ocr_text(text: str) -> ExtractedOrder | None:
    if not text.strip():
        return None
    try:
        return _heuristic_parse(text)
    except Exception:
        return None


def _heuristic_parse(text: str) -> ExtractedOrder:
    def grab(*patterns: str) -> str:
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
            if match:
                return match.group(1).strip()
        return ""

    external = grab(
        r"(?:PO\s*(?:Number|No\.?|#)|External\s*Ref(?:erence)?|Kundenreferenz|Bestell(?:nr|nummer))\s*[:#]?\s*([A-Z0-9][\w\-./]+)",
        r"\b(PO[-_]\d{4}[-_]\d+)\b",
    )
    order_date = grab(
        r"(?:Order\s*Date|Datum|Bestelldatum)\s*[:#]?\s*([0-9]{1,4}[./-][0-9]{1,2}[./-][0-9]{2,4})",
    )
    company = grab(
        r"(?:^|\n)\s*Company\s*[:#]\s*(.+)",
        r"(?:^|\n)\s*Firma\s*[:#]\s*(.+)",
        r"(?:Bill(?:ing)?\s*To|Rechnungsempfänger)\s*[:#]?\s*\n\s*(.+)",
    )
    company = re.sub(r"^(?:Company|Firma)\s*[:#]\s*", "", company, flags=re.IGNORECASE).strip()
    first = last = ""
    contact = grab(r"(?:Contact|Ansprechpartner)\s*[:#]?\s*(.+)")
    if contact:
        parts = contact.split()
        first, last = (parts[0], " ".join(parts[1:])) if len(parts) >= 2 else (contact, "")
    alias = grab(r"(?:Alias)\s*[:#]?\s*(.+)")
    street = grab(r"(?:Street|Straße|Strasse)\s*[:#]?\s*(.+)")
    zip_code = grab(r"\b([0-9]{5})\b")
    city = grab(r"(?:City|Stadt|Ort)\s*[:#]?\s*([A-Za-zÄÖÜäöüß \-]+)")
    country = grab(r"(?:Country|Land)\s*[:#]?\s*(.+)") or "Germany"
    email = grab(r"([A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,})")
    phone = grab(r"(?:Tel(?:ephone)?|Phone|Telefon)\s*[:#]?\s*([+0-9][0-9 \-/]+)")
    payment = grab(r"(?:Payment(?:\s*Method)?|Zahlungsart)\s*[:#]?\s*(.+)") or "Bank Transfer"
    paid_raw = grab(r"(?:Paid\s*Status|Status|Zahlstatus)\s*[:#]?\s*(.+)")
    payment_date = grab(r"(?:Payment\s*Date|Zahldatum|Datum der Bezahlung)\s*[:#]?\s*([0-9]{1,4}[./-][0-9]{1,2}[./-][0-9]{2,4})")
    total_net = grab(r"(?:Total\s*Net|Subtotal(?:\s*\(Net\))?|Summe Netto|Netto)\s*[:#]?\s*([0-9][0-9.,]*)")
    vat_total = grab(r"(?:VAT(?:\s*19%)?|MwSt\.?)\s*[:#]?\s*([0-9][0-9.,]*)")
    grand = grab(r"(?:Grand\s*)?Total\s*[:#]?\s*([0-9][0-9.,]*)")

    items = _parse_item_rows(text)
    if not items:
        raise ExtractionError("No item rows found in OCR text.")
    if not company:
        # First non-empty line after Bill To
        bill = re.search(r"Bill(?:ing)?\s*To:?\s*\n(.+)", text, re.IGNORECASE)
        if bill:
            company = bill.group(1).strip()
    if not company or not external or not order_date:
        raise ExtractionError("OCR text is missing company, PO number, or order date.")

    zip_value, city_value = zip_code, city
    zip_city_match = re.search(r"\b(\d{5})\s+([A-Za-zÄÖÜäöüß\- ]+)", text)
    if zip_city_match and not city:
        zip_value, city_value = zip_city_match.group(1), zip_city_match.group(2).strip()

    billing = Address(
        street=street,
        zip=zip_value,
        city=city_value.split(",")[0].strip() if city_value else "",
        country=country.split("\n")[0].strip(),
        email=email,
        telephone=phone.strip(),
    )
    debtor = Debtor(
        company=company.split("\n")[0].strip(),
        first_name=first,
        last_name=last,
        alias=alias,
        billing=billing,
        payment_method=payment.split("\n")[0].strip(),
        email=email,
        telephone=phone.strip(),
    )
    return ExtractedOrder(
        order_date=order_date,
        external_reference=external,
        debtor=debtor,
        items=items,
        payment_method=debtor.payment_method,
        paid_status=paid_raw or "UNPAID",
        payment_date=payment_date or None,
        source_total_net=total_net or None,
        source_vat=vat_total or None,
        source_total=grand or None,
        ocr_text=text,
        field_confidence={
            "order_date": FieldConfidence(value=order_date, confidence=0.75, source="ocr"),
            "external_reference": FieldConfidence(value=external, confidence=0.8, source="ocr"),
        },
    )


def _parse_item_rows(text: str) -> list[LineItem]:
    items: list[LineItem] = []
    row_re = re.compile(
        r"(?P<sku>[A-Z][A-Z0-9._\-]*\d[A-Z0-9._\-]*)\s+"
        r"(?P<desc>.+?)\s+"
        r"(?P<qty>\d+(?:[.,]\d+)?)\s+"
        r"(?P<unit>\d+[.,]\d{2})\s+"
        r"(?P<vat>\d+(?:[.,]\d+)?)\s*%?\s+"
        r"(?P<disc>\d+(?:[.,]\d+)?)?\s*%?\s+"
        r"(?P<total>\d+[.,]\d{2})",
        re.IGNORECASE,
    )
    for match in row_re.finditer(text):
        desc = re.sub(r"\s+", " ", match.group("desc")).strip(" |-")
        if desc.lower() in {"description", "bezeichnung", "sku"}:
            continue
        items.append(
            LineItem(
                sku=match.group("sku"),
                description=desc,
                quantity=match.group("qty"),
                unit_net=match.group("unit"),
                vat_pct=match.group("vat"),
                discount_pct=match.group("disc") or "0",
                source_total=match.group("total"),
            )
        )
    return items


def validate_arithmetic(order: ExtractedOrder) -> None:
    if not order.items:
        raise ManualReviewRequired("Extracted order has no line items.")
    for item in order.items:
        expected = item.expected_line_net
        if item.source_total is not None and not nearly_equal(expected, item.source_total):
            raise ManualReviewRequired(
                f"Line {item.sku}: qty×unit×(1-disc/100)={expected} but source total={item.source_total}."
            )
        if not item.sku or not item.description:
            raise ManualReviewRequired(f"Line missing SKU or description: {item!r}")
        if item.vat_pct is None:
            raise ManualReviewRequired(f"VAT missing for {item.sku}; refusing to guess.")

    computed_net = order.computed_total_net
    computed_vat = order.computed_vat
    computed_total = order.computed_total
    if order.source_total_net is not None and not nearly_equal(computed_net, order.source_total_net):
        raise ManualReviewRequired(
            f"Total net {computed_net} does not match source {order.source_total_net}."
        )
    if order.source_vat is not None and not nearly_equal(computed_vat, order.source_vat):
        raise ManualReviewRequired(f"VAT {computed_vat} does not match source {order.source_vat}.")
    if order.source_total is not None and not nearly_equal(computed_total, order.source_total):
        raise ManualReviewRequired(
            f"Grand total {computed_total} does not match source {order.source_total}."
        )
    if order.paid_status is PaidStatus.PAID and order.payment_date is None:
        raise ManualReviewRequired("Paid status is PAID but no payment date was extracted.")
    if order.paid_status is PaidStatus.UNKNOWN:
        raise ManualReviewRequired("Paid status is unknown; refusing to invent paid/unpaid.")


def reject_low_confidence_identity(order: ExtractedOrder) -> None:
    for key in ("external_reference", "debtor.company"):
        conf = order.field_confidence.get(key)
        if conf and conf.confidence < LOW_CONFIDENCE:
            raise ManualReviewRequired(f"Low confidence on {key} ({conf.confidence:.2f}).")
