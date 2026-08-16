# Fakturama Image-to-Cash

One purchase-order image → extracted fields → a saved Fakturama **Order** and a **linked Invoice**, with Debtor / Product / VAT / payment-method resolved through the UI.

This is a desktop agent, not a database writer. It never writes HSQLDB and never uses hardcoded screen coordinates. Every mutation is **observe → act → re-observe → compare**. Ambiguous matches stop the run.

Design: [DESIGN.md](DESIGN.md). Locator map: [docs/control-map.md](docs/control-map.md). Annotated Fakturama screenshots: [docs/screenshots](docs/screenshots).

## Status

| Stage | Status |
| --- | --- |
| Sample PO image + JSON | Done |
| Extract + arithmetic validation (stop if totals disagree) | Done |
| macOS Accessibility driver (`AXUIElement` + hit-test) | Done |
| Windows UIA driver (`pywinauto`, `backend="uia"`) | Done (not exercised on this Mac) |
| Visual / window-relative OCR fallback | Done (unreliable if Screen Recording is off) |
| Order-first flow (New Order → Debtor → lines → save → follow-up Invoice → PAID) | Implemented |
| Unit tests (no Fakturama) | Done (`pytest -q`) |
| Live end-to-end against a running Fakturama window | **Partial.** Header fields (Date, Cust.Ref.) and Debtor create/select have been driven live. Product lines, Order save, follow-up Invoice, and PAID were not proven in one clean run — SWT editors often omit fields from `AXChildren`, and guessed clicks can hit the toolbar **Delivery** button. |

## Requirements

- macOS 13+ (this repo was built here) or Windows
- [Fakturama 2.2.x](https://www.fakturama.info/download/) already installed and opened on its workspace
  - This machine: `/Applications/Fakturama/Fakturama2.app`, workspace = this repo
- Python 3.11+
- **Accessibility** permission for the process that runs the CLI (Terminal, iTerm, or Cursor) — System Settings → Privacy & Security → Accessibility
- **Screen Recording** permission for the same process if you want visual OCR (otherwise `screencapture` may return the desktop wallpaper)
- Keep Fakturama on the **same Space** as the terminal
- Optional: `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` for vision-language extraction
- Optional: `tesseract` if Apple Vision is unavailable

Microsoft UI Automation is Windows-only. On macOS the same semantic locators run on the accessibility tree.

## Setup

```bash
git clone https://github.com/mnomay/fakturama.git
cd fakturama
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[macos,dev]"      # Windows: pip install -e ".[windows,dev]"
```

Generate (or regenerate) the sample purchase order:

```bash
python -m fakturama_itc generate-sample
```

Unit tests (no Fakturama):

```bash
pytest -q
```

## How to run against Fakturama

1. Open Fakturama 2.2 on this workspace. English UI is what the live runs used.
2. Grant Accessibility (and Screen Recording, if you want OCR screenshots) to the terminal that will run the CLI.
3. Leave Fakturama in the foreground on the same Space.

**Extract only** (no clicks):

```bash
python -m fakturama_itc extract samples/sample_order.png
python -m fakturama_itc extract samples/sample_order.png --from-json samples/sample_order.json
```

**Dry-run** (extract + audit JSON, do not click Fakturama):

```bash
python -m fakturama_itc run samples/sample_order.png --from-json samples/sample_order.json --dry-run
```

**Full Order-first automation:**

```bash
python -m fakturama_itc run samples/sample_order.png --from-json samples/sample_order.json
```

`--from-json` skips OCR and uses the known-good sample. Omit it to OCR/LLM the image. If line totals do not reconcile with the stated total, the process **stops** instead of posting bad accounting data.

Dump the live accessibility tree (useful when locators miss):

```bash
python -m fakturama_itc dump-ui -o screenshots/ax-tree.txt
```

A live run writes numbered captures under `screenshots/` and a transaction record under `audit/`. Those runtime files are gitignored.

## Sample order

[samples/sample_order.png](samples/sample_order.png)

| Field | Value |
| --- | --- |
| Debtor | Nordlicht GmbH / Anna Becker, Musterstraße 12, 10115 Berlin |
| Cust.Ref. | PO-2026-0847 |
| Date | 12 Mar 2026 |
| Lines | `LED-PANEL-60` × 4; `CABLE-3M` × 4 with 10% discount |
| Payment | Bank Transfer, **PAID**, 20 Mar 2026 |
| Totals | 135.80 net / 25.80 VAT / **161.60** |

## Layout

```
DESIGN.md                 Grounding, extraction, verify-after-mutation
docs/control-map.md       Semantic locators (EN + DE)
docs/screenshots/         Annotated live Fakturama frames (address picker, New Debtor, New Order)
src/fakturama_itc/
  extract.py              Preprocess, OCR, LLM, arithmetic validation
  matching.py             Exact Debtor / SKU / VAT rules
  catalog.py              EN+DE strings from the 2.2.0 RCP bundle
  uia/macos_ax.py         macOS AX driver (hit-test, tooltip icons)
  uia/windows_uia.py      Microsoft UIA via pywinauto
  uia/visual.py           Window-relative OCR clicks
  flow.py                 Order-first Observe→Act→Re-observe loop
samples/                  Sample PO image + JSON
tests/                    Matching / money / extract tests
```

## How it finds controls (no pixel layouts)

1. **Accessibility first.** Role + title / description / tooltip. The Debtor picker is the control whose description is *Pick an address from the list of all contacts*, near `Addresses`, **upper** hit — never the green + (*add a new address*).
2. **Hit-test** (`AXUIElementCopyElementAtPosition`) for SWT editor fields that are not in `AXChildren`.
3. **Menus** when a toolbar icon has no name: `Data → Documents`, `Data → VATs`, `New → New Order`.
4. **Visual fallback** only inside the Fakturama window. Never a hard-coded screen `(x, y)`.

English and German UI strings are both accepted.

**Do click:** address/product **list** icons (tooltip contains `list of all`). Follow-up **Invoice** after the Order is saved.

**Do not click:** green +, left **New** panel, toolbar **Delivery** / **Invoice** / **Product** (except the intentional New Order at start), **Main address** (it collapses Street).

## Exact-match policy

- **Debtor:** Company, First Name, Name, ZIP, City. One row → select. Several → stop. None → create, then select from the still-open Order.
- **Product:** exact SKU only. Search field + table row must not count as two products.
- **VAT:** Name `VAT {n}%`, Value `{n}`, E-Invoice code `S (Standard rate)`.
- **Payment method:** exact name. Bank Transfer → UN/EDIFACT `Credit transfer`.

## Written question

**If you had 3 more hours, what would you do for this task?**

Spend them on a **clean live proof**, not more architecture.

1. **Finish the remaining Order path on a real window.** After Invoice address is filled, click only *Pick an item from the list of all products*, complete Qty / Discount on the two lines, set shipping to *Free of shipping costs*, save, then follow-up **Invoice** (not the toolbar) and set PAID + payment date 20 Mar 2026. That is the gap between “implemented” and “demonstrated.”


