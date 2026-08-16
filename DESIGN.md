# Image-to-Fakturama Order Automation

This is the design the implementation follows. The runtime flow is **Order-first** (open a New Order, then use that Order’s Debtor and Product selectors as existence checks), because that is how Fakturama’s own document-linking works. The principles below still apply at every step.

## 1. Goal and Architecture

The system takes a single purchase/order image as its only input and turns it into a verified Fakturama transaction:

```
Order image → structured extraction → validation
  → open New Order
  → Debtor (select or create, then select from the Order)
  → Products/VAT (select or create, then complete each line)
  → save and verify Order
  → linked Invoice
  → Payment status
  → final verification
```

This is a **controlled desktop-agent workflow**, not a database writer. Fakturama is an Eclipse RCP desktop app; orders, invoices, products, VAT rates, payment methods, and paid/unpaid states all have application-level validation. Bypassing the UI would skip that validation and the Order→Invoice relationship.

**Key principle: verify after every mutation.** The agent never assumes that a click, selection, or save succeeded.

Every state-changing action follows:

```
Observe → Act → Save (if needed) → Re-observe → Compare → Continue
```

If the comparison fails or the UI state is ambiguous, the run **stops for human review**.

## 2. Image Extraction

The first stage converts the order image into a normalized intermediate representation with **per-field confidence**, not a single document score.

### Pipeline

1. **Preserve the original** for audit.
2. **Preprocess a working copy:** deskew/crop, contrast, light denoise. Do not invent pixels that change amounts.
3. **OCR / document understanding** to identify:
   - Order Date, External Reference
   - Debtor company, contact (first/last name), alias, addresses, email, telephone, payment data
   - Every item: SKU, description, quantity, unit net price, VAT %, discount, source line total
   - Payment method, paid status, payment date
   - Shipping, order-level discount, source totals
4. **Vision-language extraction** (when an API key is available) on the original image, merged with OCR. The LLM is better at layout; OCR is better at exact glyphs. Arithmetic, not the model, is the source of truth for money.
5. **Validate arithmetic** before any UI work:
   - line net = quantity × unit net × (1 − discount/100)
   - total net = sum of line nets (+ shipping − order discount)
   - VAT and grand total vs source totals

If line totals do not reconcile with the stated total, the workflow **stops**. Accounting data is not guessed.

## 3. Control Discovery and UI Grounding

Hybrid grounding. **No hard-coded screen coordinates.**

### Primary: accessibility / UI semantics

Inspect Fakturama’s accessibility tree (macOS `AXUIElement`, Windows UI Automation) and locate controls by stable properties:

- window / dialog title
- control role
- label / accessible name / description / help (tooltip)
- table column name
- menu path
- button text

Fakturama ships English and German i18n catalogs (`bundle.properties` / `bundle_de.properties`). Locators match **either** language. Tooltips are especially important for unlabeled toolbar icons (the existing-contact picker vs the green “+”).

Examples from the installed app (Fakturama 2.2.0):

| Intent | English | German |
| --- | --- | --- |
| New Order toolbar | Order | Auftrag |
| Address picker dialog | Select the address | Adresse auswählen |
| Address picker tooltip | Pick an address from the list of all contacts | Eine Adresse aus der Liste der Kontakte auswählen |
| Product picker | Select a product | Artikel auswählen |
| Follow-up area | Create a follow-up document | Folgedokument erzeugen |
| Terms of payment | terms of payment | Zahlungsarten |

### Secondary: visual grounding

When a control does not expose a useful accessible name (common for SWT tool items and NatTable cells):

1. Screenshot the **current Fakturama window** (not the whole screen).
2. OCR / template-match inside that bitmap.
3. Click a point **relative to the current window**, never a stored screen (x, y).

For the Order item table (Eclipse NatTable, often poorly exposed), column headers (`Qty.`, `U.Price`, `VAT`, `Discount`, `Price`) are found visually relative to the `Items` label, then cells are addressed by row index × header x-offset.

### Recovery

Before each interaction, confirm the expected window/dialog/tab is frontmost. If not:

1. Re-observe the tree and the window screenshot.
2. Relocate the control.
3. Retry only if the state is unambiguous.
4. Otherwise stop for human intervention.

## 4. Debtor Resolution (from the open Order)

The Order tab stays open. Existence is checked **through the Order’s address selector**, not by browsing Data → Debtors first.

1. Click the **upper** existing-contact control beside `Addresses` (tooltip = select-address). Do **not** click the lower green `+` (that starts a new Debtor).
2. In `Select the address`, search Company or customer name; wait for the list to stabilize.
3. **Exact match only** when visible Company, First Name, Name, ZIP, and City all match the extract. One exact row → select + OK. Conflicting rows → stop. No exact row → Cancel and create.
4. If an existing Debtor is selected, confirm Invoice and Delivery addresses against the image, then continue.
5. Creation: keep the Order tab open → `New Contact` in the left New panel → leave Customer ID unchanged → fill company/name/address/roles/alias/discount/net → Payment Method (create under Data → terms of payment if missing) → Save once → return to the Order → search and select the new Debtor. Successful selection **is** the save verification.

**Invariant:** exactly one verified debtor is associated with the Order before any product line is committed.

## 5. Product and VAT Resolution (from the open Order)

Each extracted line is processed independently, in source order.

1. Click the **upper** product-selection icon beside the Items table (not the green `+`).
2. Search the exact SKU. One exact Product → OK. Conflict → stop. None → Cancel and create.
3. Before `New product`, open Data → VATs. Reuse a VAT row only when Name is `VAT {n}%`, Value is that percentage, and VAT code (E-Invoice) is `S (Standard rate)`. Missing → create and Save once. Conflicting definition → stop. **Do not guess VAT.**
4. Create the Product with Item Number = SKU, Name and Description = item description, Price (gross) = unit net × (1 + VAT/100) rounded to 2 decimals (**do not** bake the line discount into the master price), cost price 0.00, Stock 0.00. Save once.
5. Return to the Order, select the SKU, then set Qty., confirm U.Price and VAT, set line Discount, confirm line Price = qty × unit net × (1 − discount/100).

**Invariant:** every order line references a verified Product and verified VAT before the Order is saved.

## 6. Order Completion

Keep overall Discount at 0% and Shipping at “Free of shipping costs” / 0.00 unless the image supplies order-level values. Confirm Total Net, VAT, and Total against the extract. Save once. Open Data → Documents and confirm one Order row: generated number, Date, Cust.Ref., open state, Total.

## 7. Invoice Generation

Only after the Order passes verification. Create the linked Invoice from the saved Order’s **Create a follow-up document** area (`Invoice`). Do **not** use the top-toolbar Invoice button — that would not preserve the Order relationship.

Leave proposed Invoice No., Invoice Date, and Service date unchanged. Confirm Cust.Ref., addresses, Order Date, VAT mode, lines, and totals were copied. Save is not evidence; reread the Invoice from the UI.

## 8. Payment Status

Handled separately because it changes accounting state.

- If Paid Status is `PAID`: select paid, set payment date to the extracted Payment Date, set Value to the full Invoice Total.
- Otherwise leave paid clear; do not invent a date or value.
- If the source has a partial payment or a date the UI cannot represent, **stop** rather than substituting today or the full amount.
- Required payment method missing on the Invoice → stop.

## 9. Verification and Safety

An internal transaction record stores:

- extracted source values and per-field confidence
- selected Fakturama records
- actions performed
- verification results
- screenshots after each mutation
- unresolved discrepancies

The workflow stops rather than guesses when:

- OCR confidence is low on a money/identity field
- debtor or product matching is ambiguous
- VAT is unknown or conflicting
- totals do not reconcile
- a save cannot be verified by re-observation
- the UI differs from the expected state
- payment information cannot be represented accurately

**No direct database writes.** Reading the HSQLDB file for a *post-hoc* audit is optional and read-only; it is never the actuation path.

## 10. Key Tradeoffs

| Choice | Why |
| --- | --- |
| UI automation vs database/API | Slower and more fragile, but respects Fakturama validation and document linking. Correctness over throughput. |
| OCR + vision-language vs OCR-only | OCR for glyphs; a VLM for layout/relationships; arithmetic for money. |
| Full automation vs human-in-the-loop | High-confidence cases run through; ambiguous cases escalate. Accounting errors are expensive. |
| Semantic vs coordinate UI | Accessibility first. Visual clicks are window-relative fallbacks only. |
| Speed vs verification | Observe → Act → Re-observe on every mutation. |

### Success criterion

A run succeeds only when the final Fakturama state matches the extract across Debtor → Products/VAT → Order → linked Invoice → Payment status, with every state transition independently verified.
