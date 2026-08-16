"""Normalized intermediate representation of an extracted order."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator

from fakturama_itc.money import money, pct


class PaidStatus(str, Enum):
    PAID = "PAID"
    UNPAID = "UNPAID"
    UNKNOWN = "UNKNOWN"


class FieldConfidence(BaseModel):
    value: Any
    confidence: float = 1.0
    source: str = "unknown"
    notes: str = ""

    @field_validator("confidence")
    @classmethod
    def _clip(cls, value: float) -> float:
        return max(0.0, min(1.0, float(value)))


class Address(BaseModel):
    street: str = ""
    zip: str = ""
    city: str = ""
    country: str = ""
    district: str = ""
    address_spec: str = ""
    additional_name: str = ""
    email: str = ""
    telephone: str = ""


class Debtor(BaseModel):
    company: str
    first_name: str = ""
    last_name: str = ""
    alias: str = ""
    customer_number: str = ""
    billing: Address = Field(default_factory=Address)
    delivery: Address | None = None
    payment_method: str = ""
    email: str = ""
    telephone: str = ""

    @property
    def delivery_equals_billing(self) -> bool:
        if self.delivery is None:
            return True
        return self.delivery.model_dump() == self.billing.model_dump()


class LineItem(BaseModel):
    sku: str
    description: str
    quantity: Decimal
    unit_net: Decimal
    vat_pct: Decimal
    discount_pct: Decimal = Decimal("0")
    source_total: Decimal | None = None

    @field_validator("quantity", "unit_net", "vat_pct", "discount_pct", "source_total", mode="before")
    @classmethod
    def _decimal(cls, value: object, info):  # type: ignore[no-untyped-def]
        if value is None or value == "":
            return None if info.field_name == "source_total" else Decimal("0")
        if info.field_name in {"vat_pct", "discount_pct"}:
            return pct(value)
        return money(value)

    @property
    def expected_line_net(self) -> Decimal:
        from fakturama_itc.money import line_net

        return line_net(self.quantity, self.unit_net, self.discount_pct)

    @property
    def master_gross(self) -> Decimal:
        from fakturama_itc.money import gross_from_net

        return gross_from_net(self.unit_net, self.vat_pct)

    @property
    def vat_name(self) -> str:
        quantized = self.vat_pct.normalize()
        if quantized == quantized.to_integral():
            return f"VAT {int(quantized)}%"
        return f"VAT {quantized}%"


class ExtractedOrder(BaseModel):
    order_date: date
    external_reference: str
    debtor: Debtor
    items: list[LineItem]
    payment_method: str
    paid_status: PaidStatus = PaidStatus.UNPAID
    payment_date: date | None = None
    shipping_name: str = "Free of shipping costs"
    shipping_amount: Decimal = Decimal("0.00")
    order_discount_pct: Decimal = Decimal("0")
    source_total_net: Decimal | None = None
    source_vat: Decimal | None = None
    source_total: Decimal | None = None
    field_confidence: dict[str, FieldConfidence] = Field(default_factory=dict)
    ocr_text: str = ""
    source_image: str = ""

    @field_validator("order_date", "payment_date", mode="before")
    @classmethod
    def _date(cls, value: object) -> object:
        if value in (None, "", "null"):
            return None
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, datetime):
            return value.date()
        text = str(value).strip()
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y.%m.%d"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        raise ValueError(f"Unrecognised date: {value!r}")

    @field_validator(
        "shipping_amount",
        "order_discount_pct",
        "source_total_net",
        "source_vat",
        "source_total",
        mode="before",
    )
    @classmethod
    def _money_fields(cls, value: object, info):  # type: ignore[no-untyped-def]
        if value in (None, "", "null"):
            return None if info.field_name.startswith("source_") else Decimal("0")
        if info.field_name == "order_discount_pct":
            return pct(value)
        return money(value)

    @field_validator("paid_status", mode="before")
    @classmethod
    def _paid(cls, value: object) -> PaidStatus:
        if isinstance(value, PaidStatus):
            return value
        text = str(value or "").strip().upper()
        if text in {"PAID", "BEZAHLT", "YES", "TRUE", "1"}:
            return PaidStatus.PAID
        if text in {"UNPAID", "OPEN", "UNBEZAHLT", "NO", "FALSE", "0", ""}:
            return PaidStatus.UNPAID
        return PaidStatus.UNKNOWN

    @property
    def computed_total_net(self) -> Decimal:
        from fakturama_itc.money import money

        total = sum((item.expected_line_net for item in self.items), Decimal("0.00"))
        return money(total + self.shipping_amount)

    @property
    def computed_vat(self) -> Decimal:
        from fakturama_itc.money import money

        vat = Decimal("0.00")
        for item in self.items:
            vat += item.expected_line_net * (item.vat_pct / Decimal("100"))
        return money(vat)

    @property
    def computed_total(self) -> Decimal:
        from fakturama_itc.money import money

        return money(self.computed_total_net + self.computed_vat)


class AuditEvent(BaseModel):
    timestamp: datetime
    step: str
    action: str
    expected: str = ""
    observed: str = ""
    result: str
    screenshot: str = ""
    notes: str = ""


class TransactionRecord(BaseModel):
    extracted: ExtractedOrder
    events: list[AuditEvent] = Field(default_factory=list)
    order_number: str = ""
    invoice_number: str = ""
    debtor_created: bool = False
    products_created: list[str] = Field(default_factory=list)
    vats_created: list[str] = Field(default_factory=list)
    payments_created: list[str] = Field(default_factory=list)
    stopped_reason: str | None = None
    success: bool = False
