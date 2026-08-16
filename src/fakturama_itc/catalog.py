"""Fakturama UI strings (English + German) used as semantic locators.

Values come from the installed 2.2.0 RCP bundle:
com.sebulli.fakturama.rcp_2.2.0.202605290905.jar / OSGI-INF/l10n/bundle*.properties
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Label:
    en: str
    de: str

    @property
    def all(self) -> tuple[str, ...]:
        if self.en == self.de:
            return (self.en,)
        return (self.en, self.de)


# Toolbar / menus
ORDER_TOOLBAR = Label("Order", "Auftrag")
NEW_ORDER_MENU = Label("New Order", "Neuer Auftrag")
NEW_MENU = Label("New", "Neu erzeugen")
DATA_MENU = Label("Data", "Daten")
DOCUMENTS = Label("Documents", "Dokumente")
VATS = Label("VATs", "Steuersätze")
PAYMENTS = Label("terms of payment", "Zahlungsarten")
NEW_CONTACT = Label("New Contact", "Neuer Kontakt")
NEW_DEBTOR = Label("New Debtor", "Neuer Debitor")
NEW_PRODUCT = Label("New product", "Neues Produkt")
NEW_PAYMENT = Label("New Term of Payment", "Neue Zahlungsart")
SAVE = Label("Save", "Speichern")
SAVE_CHANGES = Label("Save changes", "Änderungen speichern")
FILE_MENU = Label("File", "Datei")
CLOSE = Label("Close", "Schließen")
YES = Label("Yes", "Ja")

# Order editor
CUST_REF = Label("Cust.Ref.", "Kundenreferenz")
DATE = Label("Date", "Datum")
NO = Label("No.", "Nr.")
ADDRESSES = Label("Addresses", "Adressen")
INVOICE_ADDRESS = Label("Invoice address", "Rechnungsanschrift")
DELIVERY_ADDRESS = Label("Delivery address", "Lieferanschrift")
ITEMS = Label("Items", "Artikel")
NET = Label("Net", "Netto")
GROSS = Label("Gross", "Brutto")
WITH_VAT = Label("With VAT", "Mit MwSt.")
QTY = Label("Qty.", "Menge")
UNIT_PRICE = Label("U.Price", "E-Preis")
VAT = Label("VAT", "MwSt.")
DISCOUNT = Label("Discount", "Rabatt")
PRICE = Label("Price", "Preis")
TOTAL_NET = Label("Total Net", "Summe Netto")
TOTAL = Label("Total", "Gesamt")
SHIPPING = Label("Shipping", "Versand")
FREE_SHIPPING = Label("Free of shipping costs", "Lieferung frei Haus")
FOLLOW_UP = Label("Create a follow-up document", "Folgedokument erzeugen")
INVOICE = Label("Invoice", "Rechnung")
PAID = Label("paid", "bezahlt")
PAYMENT_DATE = Label("Date of the payment", "Datum der Bezahlung")
PAID_VALUE = Label("The paid value", "Zahlbetrag")
VALUE = Label("Value", "Wert")
ORDER_DATE = Label("Order Date", "Auftragsdatum")

# Selectors
SELECT_ADDRESS_TITLE = Label("Select the address", "Adresse auswählen")
SELECT_ADDRESS_TOOLTIP = Label(
    "Pick an address from the list of all contacts",
    "Eine Adresse aus der Liste der Kontakte auswählen",
)
SELECT_PRODUCT_TITLE = Label("Select a product", "Artikel auswählen")
SELECT_PRODUCT_TOOLTIP = Label(
    "Pick an item from the list of all products",
    "Einen Artikel aus der Liste aller Produkte auswählen",
)
ADD_ADDRESS_TOOLTIP = Label(
    "add a new address for this contact",
    "eine neue Adresse für diesen Kontakt erstellen",
)
ADD_ITEM_TOOLTIP = Label(
    "Add a new item with default name and quantity '1'",
    "Eine neue Position mit Standardname und Menge '1' hinzufügen",
)
SEARCH = Label("Search:", "Suchen:")
OK = Label("OK", "OK")
CANCEL = Label("Cancel", "Abbrechen")

# Debtor editor
CUSTOMER_ID = Label("Customer ID", "Kundennummer")
COMPANY = Label("Company", "Firma")
FIRST_NAME = Label("First Name", "Vorname")
LAST_NAME = Label("Last Name", "Nachname")
SALUTATION = Label("Salutation", "Anrede")
MAIN_ADDRESS = Label("Main address", "Hauptadresse")
STREET = Label("Street", "Straße")
ZIP = Label("ZIP", "PLZ")
CITY = Label("City", "Stadt")
COUNTRY = Label("Country", "Land")
EMAIL = Label("E-Mail", "E-Mail")
TELEPHONE = Label("Telephone", "Telefon")
MISCELLANEOUS = Label("Miscellaneous", "Sonstiges")
ALIAS = Label("Alias name", "Alias-Name")
NET_OR_GROSS = Label("Net or Gross", "Netto oder Brutto")
PAYMENT = Label("Payment", "Zahlungsart")
ADDRESS_TYPE = Label("address type", "Adresstyp")
FIRST_LAST_NAME = Label("First Name Last Name", "Vorname Nachname")
ZIP_CITY = Label("ZIP - City", "PLZ - Ort")
ADDITIONAL_NAME = Label("additional name", "Namenszusatz")
ADDRESS_SPEC = Label("Address specification", "Adresszusatz")

# Payment editor
ACCOUNT = Label("Account", "Konto")
CASH_DISCOUNT = Label("Cash discount", "Skonto")
DISCOUNT_DAYS = Label("Discount Days", "Tage Skonto")
NET_DAYS = Label("Net Days", "Tage Netto")
TEXT_UNPAID = Label("Text 'unpaid'", "Text 'unbezahlt'")
TEXT_DEPOSIT = Label("Text 'deposit'", "Text 'angezahlt'")
TEXT_PAID = Label("Text 'paid'", "Text 'bezahlt'")
SET_AS_STANDARD = Label("Set as standard", "Zum Standard machen")
NAME = Label("Name", "Name")
DESCRIPTION = Label("Description", "Beschreibung")

PAYMENT_CODE = {
    "Bank Transfer": "Credit transfer",
    "Credit Card": "Credit card",
    "SEPA Direct Debit": "SEPA direct debit",
}

# VAT / product
VAT_E_INVOICE_CODE = Label("VAT code (E-Invoice)", "Steuercode (E-Rechnung)")
STANDARD_RATE = Label("S (Standard rate)", "S (Standardsteuersatz)")
ITEM_NUMBER = Label("Item No.", "Artikelnummer")
ITEM_NUMBER_ALT = Label("Item Number", "Artikelnummer")
PRICE_GROSS = Label("Price (gross)", "Preis (brutto)")
COST_PRICE_NET = Label("cost price (net)", "Einkaufspreis (netto)")
STOCK = Label("Stock", "Lagerbestand")
NEW_PANEL = Label("New", "Neu")

# Document list / states
OPEN_STATE = Label("open", "offen")


def matches(observed: str | None, label: Label | str | tuple[str, ...]) -> bool:
    if not observed:
        return False
    needle = " ".join(observed.split()).casefold()
    if isinstance(label, Label):
        variants = label.all
    elif isinstance(label, str):
        variants = (label,)
    else:
        variants = label
    return any(" ".join(v.split()).casefold() == needle or " ".join(v.split()).casefold() in needle for v in variants)


def contains(observed: str | None, label: Label | str) -> bool:
    if not observed:
        return False
    hay = " ".join(observed.split()).casefold()
    variants = label.all if isinstance(label, Label) else (label,)
    return any(" ".join(v.split()).casefold() in hay for v in variants)
