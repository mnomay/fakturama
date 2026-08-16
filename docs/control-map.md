# UI control map (annotated)

These are the semantic locators used instead of the original figures’ pixel layouts. English and German both match. Live annotated frames: [screenshots/](screenshots/).

## Figure 1 — Address selector (from the open Order)

- **Do click:** control whose description is `Pick an address from the list of all contacts` / `Eine Adresse aus der Liste der Kontakte auswählen`, near label `Addresses` / `Adressen`, **upper** hit.
- **Do not click:** description `add a new address for this contact` (green +).
- Dialog title: `Select the address` / `Adresse auswählen`.
- Search field: `Search:` / `Suchen:`.
- Exact row: Company, First Name, Name, ZIP, City. One hit → `OK`. Several → stop. None → `Cancel` and create.

## Figure 2 — Main address + Invoice role

- Tab: `Main address` / `Hauptadresse`.
- Fields: Street, ZIP, City, Country, E-Mail, Telephone (only fill extra name / address spec / district when the image has them).
- Roles: `Invoice address` / `Rechnungsanschrift`. If billing == delivery, also `Delivery address` / `Lieferanschrift`. Do not create a second address.

## Figure 4 — Conditional payment method

- Debtor `Payment` combo first.
- If missing: `Data` → `terms of payment` / `Zahlungsarten`. Green + only when no exact Name row.
- Name = Description = extracted method. Account blank.
- Code: Bank Transfer → `Credit transfer`; Credit Card → `Credit card`; SEPA Direct Debit → `SEPA direct debit`.
- Cash discount / Discount Days / Net Days = 0. Leave unpaid/deposit/paid texts blank. Do not `Set as standard`.
- Save once, return to the Debtor editor, select it.

## Figure 5 — Product selector (from the open Order)

- **Do click:** description `Pick an item from the list of all products`, near `Items`, upper hit.
- **Do not click:** `Add a new item with default name and quantity '1'`.
- Search exact SKU. One → OK. Conflict → stop. None → Cancel and create.

## Figure 6 — Conditional VAT

- `Data` → `VATs` / `Steuersätze`.
- Reuse only if Name is `VAT {n}%`, Value is `{n}`, VAT code (E-Invoice) is `S (Standard rate)` / `S (Standardsteuersatz)`.
- Else green +, Name and Description `VAT {n}%`, code S, Value `{n}`, leave Standard VAT unchanged, Save once.

## Figure 7 — Conditional Product

- `New product` only after the VAT exists.
- Item Number = SKU. Name and Description = item description.
- Price (gross) = unit net × (1 + VAT/100), 2 decimals. **Do not** apply the line discount here.
- cost price (net) 0.00, VAT selected, Stock 0.00. Leave category/GTIN/supplier/allowance/picture/UDF blank.
- Save once, return to Order, select SKU.

## Figure 8 — Saved Order in Documents

- `Data` → `Documents`. One Order: generated No., Date, Cust.Ref., open, Total.
- Follow-up: `Create a follow-up document` → `Invoice` (not the top-toolbar Invoice).

## Figure 9 — Linked Invoice

- Leave Invoice No., Invoice Date, Service date unchanged.
- Confirm Cust.Ref., addresses, Order Date, VAT mode, lines, totals copied from the Order.

## Figure 10 — Final Documents

- Invoice row: expected paid/unpaid state and Total.
- Source Order still open, same Cust.Ref. and Total.
- Stop. No Delivery, Correction, or Dunning.
