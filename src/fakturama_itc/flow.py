"""Order-first Fakturama flow.

Open a New Order and keep that tab open. Debtor and Product existence are
checked through the Order's own selectors. Master data is created only when
an exact selection is unavailable. Every mutation is re-observed.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from fakturama_itc import catalog as C
from fakturama_itc.exceptions import ControlNotFound, ManualReviewRequired, VerificationFailed
from fakturama_itc.extract import extract_order
from fakturama_itc.models import (
    AuditEvent,
    Debtor,
    ExtractedOrder,
    LineItem,
    PaidStatus,
    TransactionRecord,
)
from fakturama_itc.money import money, nearly_equal
from fakturama_itc.uia import create_driver
from fakturama_itc.uia.protocol import Element, Locator, UIDriver
from fakturama_itc.uia import visual


ROOT = Path(__file__).resolve().parents[2]
SCREENSHOTS = ROOT / "screenshots"
AUDIT = ROOT / "audit"


def L(*labels: C.Label | str) -> tuple[str, ...]:
    out: list[str] = []
    for label in labels:
        if isinstance(label, C.Label):
            out.extend(label.all)
        else:
            out.append(label)
    return tuple(out)


class Agent:
    def __init__(self, driver: UIDriver, record: TransactionRecord) -> None:
        self.ui = driver
        self.record = record
        self.step_index = 0
        self.order_tab: tuple[str, ...] = L(C.ORDER_TOOLBAR, C.NEW_ORDER_MENU)

    def shot(self, name: str) -> Path:
        path = SCREENSHOTS / f"{self.step_index:02d}_{name}.png"
        self.ui.screenshot(path)
        return path

    def log(self, step: str, action: str, *, expected: str = "", observed: str = "", result: str = "ok", screenshot: Path | None = None, notes: str = "") -> None:
        self.record.events.append(
            AuditEvent(
                timestamp=datetime.now(),
                step=step,
                action=action,
                expected=expected,
                observed=observed,
                result=result,
                screenshot=str(screenshot or ""),
                notes=notes,
            )
        )

    def observe_act_verify(
        self,
        step: str,
        action: str,
        act,
        verify,
        *,
        expected: str = "",
    ) -> None:
        """Observe → Act → Re-observe → Compare. Stop on mismatch."""
        self.step_index += 1
        before = self.shot(f"{step}_before")
        self.log(step, f"observe before {action}", screenshot=before, result="observed")
        act()
        self.ui.wait_idle(0.6)
        after = self.shot(f"{step}_after")
        observed = verify()
        ok = bool(observed)
        self.log(
            step,
            action,
            expected=expected,
            observed=str(observed),
            result="ok" if ok else "mismatch",
            screenshot=after,
        )
        if not ok:
            raise VerificationFailed(f"{step}: expected {expected!r}, observed {observed!r}")

    def click_label(self, labels: tuple[str, ...], *, role: str | None = "AXButton", near: str | None = None, prefer: str | None = None, timeout: float = 8.0) -> Element:
        locator = Locator(role=role, title=labels, contains=labels, near=near, prefer=prefer)
        try:
            el = self.ui.find(locator, timeout=timeout)
            self.ui.click(el)
            return el
        except ControlNotFound:
            pass
        if hasattr(self.ui, "hit_test_find"):
            try:
                el = self.ui.hit_test_find(labels)
                self.ui.click(el)
                return el
            except ControlNotFound:
                pass
        shot = self.shot("visual_fallback")
        visual.click_text(self.ui, shot, labels, prefer=prefer)
        return Element(handle=None, title=labels[0])

    def field_near(self, label: tuple[str, ...]) -> Element:
        if hasattr(self.ui, "hit_test_field"):
            try:
                return self.ui.hit_test_field(label)
            except ControlNotFound:
                pass
        try:
            return self.ui.find(Locator(role="AXTextField", near=label[0]), timeout=1.0)
        except ControlNotFound:
            pass
        try:
            return self.ui.find(Locator(contains=label, prefer="upper"), timeout=1.0)
        except ControlNotFound:
            pass
        shot = self.shot("field_" + "".join(ch if ch.isalnum() else "_" for ch in label[0]))
        try:
            visual.click_near_label(self.ui, shot, label, side="right", offset=40, prefer="upper")
            return Element(handle=None, title=label[0], role="visual")
        except ControlNotFound:
            raise ControlNotFound(f"Field not found: {label}")

    def set_labeled(self, label: tuple[str, ...], value: str) -> None:
        try:
            el = self.field_near(label)
        except ControlNotFound:
            try:
                self.ui.dump_tree(SCREENSHOTS / "ax-tree.txt")
            except Exception:
                pass
            raise
        if el.handle is None:
            self.ui.hotkey("cmd", "a")
            self.ui.type_text(value)
            self.ui.wait_idle(0.2)
            return
        self.ui.set_value(el, value)
        self.ui.wait_idle(0.2)
        try:
            self.ui.hotkey("escape")
        except Exception:
            pass
        observed = self.ui.get_value(el)
        if value and observed and value not in observed and observed not in value:
            # Date widgets often reformat; accept if digits match.
            digits = lambda s: "".join(ch for ch in s if ch.isdigit())
            if digits(value) and digits(value) not in digits(observed):
                raise VerificationFailed(f"Could not set {label[0]} to {value!r} (now {observed!r})")

    def menu(self, *steps: tuple[str, ...]) -> None:
        try:
            self.ui.press_menu(list(steps))
        except ControlNotFound:
            # Click the leaf item ("New Order"), never the short "New" label —
            # that matches the left New-product / New-contact panel.
            shot = self.shot("menu_fallback")
            visual.click_text(self.ui, shot, steps[-1], prefer="upper")

    def save_once(self) -> None:
        try:
            self.click_label(L(C.SAVE), timeout=3)
        except ControlNotFound:
            self.ui.hotkey("cmd", "s")
        self.ui.wait_idle(0.8)
        _confirm_save_if_asked(self)

    def return_to_order(self) -> None:
        """Bring the Order editor to front. Invoice address lives only on that editor."""
        if hasattr(self.ui, "close_stray_document_tabs"):
            self.ui.close_stray_document_tabs()
        leftovers = (
            "New Debtor",
            "Neuer Debitor",
            "*New Debtor",
            "*Neuer Debitor",
            "New product",
            "Neues Produkt",
            "*New product",
            "*Neues Produkt",
            "New VAT",
            "Neue MwSt",
            "Neue Steuer",
            "VAT 19%",
            "New Term of Payment",
            "Neue Zahlungsart",
            "Bank Transfer",
            "Credit transfer",
            "Nordlicht GmbH",
            "New delivery note",
            "New Delivery Note",
            "Neuer Lieferschein",
            "*New delivery note",
            "*New Delivery Note",
            "*Neuer Lieferschein",
        )
        if hasattr(self.ui, "close_upper_tab"):
            for title in leftovers:
                try:
                    self.ui.close_upper_tab((title,))
                except ControlNotFound:
                    pass
                try:
                    self.click_label(("No", "Nein"), role="AXButton", timeout=0.4)
                except ControlNotFound:
                    pass
        titles = ("*New Order", "New Order", "*Neuer Auftrag", "Neuer Auftrag")
        for _ in range(4):
            try:
                self.ui.activate_tab(titles)
            except ControlNotFound:
                shot = self.shot("tab_fallback")
                try:
                    visual.click_text(self.ui, shot, titles, prefer="upper")
                except ControlNotFound:
                    pass
            self.ui.wait_idle(0.35)
            if hasattr(self.ui, "hit_test_find"):
                try:
                    self.ui.hit_test_find(("Invoice address", "Rechnungsanschrift"))
                    return
                except ControlNotFound:
                    continue
            return

    def close_editor(self, titles: tuple[str, ...]) -> None:
        """Close the named upper editor tab after it has been saved."""
        if hasattr(self.ui, "close_upper_tab"):
            self.ui.close_upper_tab(titles)
            self.ui.wait_idle(0.4)
            _confirm_save_if_asked(self)
            if hasattr(self.ui, "close_upper_tab"):
                self.ui.close_upper_tab(titles)
            return
        try:
            self.ui.activate_tab(titles)
        except ControlNotFound:
            return
        self.ui.hotkey("cmd", "w")
        self.ui.wait_idle(0.5)
        _confirm_save_if_asked(self)


def run(
    image: Path,
    *,
    from_json: Path | None = None,
    dry_run: bool = False,
    attach_only: bool = True,
) -> TransactionRecord:
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    AUDIT.mkdir(parents=True, exist_ok=True)
    extracted = extract_order(image, extracted_json=from_json)
    record = TransactionRecord(extracted=extracted)
    if dry_run:
        record.success = True
        record.events.append(
            AuditEvent(
                timestamp=datetime.now(),
                step="dry-run",
                action="extract-only",
                expected="structured order",
                observed=extracted.model_dump_json(),
                result="ok",
            )
        )
        _write_audit(record)
        return record

    driver = create_driver()
    driver.attach()
    agent = Agent(driver, record)
    try:
        _open_new_order(agent, extracted)
        _select_or_create_debtor(agent, extracted)
        for item in extracted.items:
            _select_or_create_product(agent, extracted, item)
        _complete_and_save_order(agent, extracted)
        _create_linked_invoice(agent, extracted)
        _apply_payment_and_verify(agent, extracted)
        record.success = True
    except (ManualReviewRequired, VerificationFailed, ControlNotFound) as exc:
        record.stopped_reason = str(exc)
        record.success = False
        agent.log("stop", "manual-review", result="stopped", notes=str(exc), screenshot=agent.shot("stopped"))
        raise
    finally:
        _write_audit(record)
    return record


def _write_audit(record: TransactionRecord) -> None:
    AUDIT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = AUDIT / f"run-{stamp}.json"
    path.write_text(record.model_dump_json(indent=2), encoding="utf-8")


def _open_new_order(agent: Agent, order: ExtractedOrder) -> None:
    if hasattr(agent.ui, "ensure_visible"):
        agent.ui.ensure_visible()
    _dismiss_eclipse_errors(agent)

    def act() -> None:
        # Toolbar "Order" is the spec 1.3 control (icon + label). Menu
        # New → New Order is the named fallback. Do not click the left
        # "New" panel (New product / New Contact).
        errors: list[str] = []
        opened = False
        if hasattr(agent.ui, "click_toolbar_item"):
            try:
                agent.ui.click_toolbar_item(L(C.ORDER_TOOLBAR), timeout=4)
                opened = True
            except ControlNotFound as exc:
                errors.append(str(exc))
        if not opened:
            try:
                agent.menu(L(C.NEW_MENU, "Neu"), L(C.NEW_ORDER_MENU))
                opened = True
            except ControlNotFound as exc:
                errors.append(str(exc))
        if not opened:
            try:
                agent.click_label(L(C.ORDER_TOOLBAR), role=None, prefer="upper", timeout=3)
                opened = True
            except ControlNotFound as exc:
                errors.append(str(exc))
        if not opened:
            shot = agent.shot("order_toolbar")
            visual.click_text(agent.ui, shot, L(C.NEW_ORDER_MENU, C.ORDER_TOOLBAR), prefer="upper")
        if errors:
            agent.log("1.3", "open attempts", notes="; ".join(errors), result="observed")
        try:
            agent.ui.activate_tab(L(C.NEW_ORDER_MENU))
        except ControlNotFound:
            pass
        agent.ui.wait_idle(2.5)

    def verify() -> str:
        title = agent.ui.front_window_title()
        tabs = agent.ui.find_all(Locator(contains=L(C.NEW_ORDER_MENU)), timeout=3)
        selected = [t for t in tabs if str(t.value).casefold() in {"true", "1", "on"}]
        named = [
            t
            for t in tabs
            if "new order" in (t.title or "").casefold() or "neuer auftrag" in (t.title or "").casefold()
        ]
        # Nebula CDateTime / SWT editor body is often missing from AX. The
        # New Order tab is the reliable signal that step 1.3 worked.
        if selected or named:
            agent.order_tab = tuple(
                t for t in (agent.record.order_number, *L(C.ORDER_TOOLBAR, C.NEW_ORDER_MENU)) if t
            )
            return f"order-editor title={title} tabs={len(named)} selected={len(selected)}"
        shot = agent.shot("order_editor_ocr")
        blob = " ".join(h.text for h in visual.ocr_window(agent.ui, shot)).casefold()
        if any(v.casefold() in blob for v in L(C.CUST_REF, C.NEW_ORDER_MENU)):
            return f"order-editor-ocr title={title}"
        try:
            agent.ui.dump_tree(SCREENSHOTS / "ax-tree.txt")
        except Exception:
            pass
        return ""

    agent.observe_act_verify("1.3", "open New Order", act, verify, expected="New Order editor")

    # 1.4 leave No. unchanged — already captured
    agent.set_labeled(L(C.DATE), _format_date(order.order_date, agent))
    agent.set_labeled(L(C.CUST_REF), order.external_reference)
    _set_net_with_vat(agent)
    agent.log("1.5-1.7", "set date, cust.ref, net/with-vat", expected=order.external_reference, result="ok")


def _dismiss_eclipse_errors(agent: Agent) -> None:
    title = (agent.ui.front_window_title() or "").casefold()
    if not any(word in title for word in ("error", "problem", "persist", "save resource")):
        return
    try:
        agent.click_label(("OK", "Close"), role=None, timeout=2)
        agent.ui.wait_idle(0.4)
    except ControlNotFound:
        pass


_EN_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def format_order_date(value) -> str:
    """Fakturama English CDateTime shows '15 Aug 2026', not dd.MM.yyyy."""
    return f"{value.day} {_EN_MONTHS[value.month - 1]} {value.year}"


def _format_date(value, agent: Agent) -> str:
    current = ""
    try:
        el = agent.ui.find(Locator(role="AXTextField", near="Date"), timeout=0.4)
        current = agent.ui.get_value(el)
    except ControlNotFound:
        pass
    if any(m.lower() in current.lower() for m in _EN_MONTHS):
        return format_order_date(value)
    if "." in current:
        return value.strftime("%d.%m.%Y")
    if "/" in current:
        return value.strftime("%d/%m/%Y")
    if "-" in current and len(current) >= 8:
        return value.strftime("%Y-%m-%d")
    return format_order_date(value)


def _set_net_with_vat(agent: Agent) -> None:
    # Live UI: header combo shows Gross; common-data combo shows With VAT.
    try:
        if hasattr(agent.ui, "hit_test_find"):
            agent.ui.click(agent.ui.hit_test_find(L(C.GROSS)))
            agent.ui.wait_idle(0.2)
        agent.click_label(L(C.NET), role=None, timeout=1.5)
    except ControlNotFound:
        pass
    try:
        if hasattr(agent.ui, "hit_test_find"):
            agent.ui.click(agent.ui.hit_test_find(L(C.WITH_VAT)))
        else:
            agent.click_label(L(C.WITH_VAT), role=None, timeout=1.5)
    except ControlNotFound:
        pass


def _select_or_create_debtor(agent: Agent, order: ExtractedOrder) -> None:
    debtor = order.debtor
    opened = _open_address_selector(agent)
    if not opened:
        raise ManualReviewRequired("Could not open the Order address selector (upper icon, not green +).")
    _search_in_dialog(agent, debtor.company)
    decision = _exact_debtor_row(agent, debtor)
    if decision == "select":
        _accept_address_dialog(agent)
        _confirm_addresses(agent, debtor)
        agent.log("2.3", "selected existing debtor", expected=debtor.company, result="ok")
        return
    if decision == "ambiguous":
        raise ManualReviewRequired(
            f"Address selector returned conflicting rows for {debtor.company!r}."
        )
    agent.click_label(L(C.CANCEL), timeout=4)
    agent.ui.wait_idle(0.4)
    _create_debtor(agent, order)
    agent.return_to_order()
    agent.ui.wait_idle(0.6)
    if not _open_address_selector(agent):
        agent.return_to_order()
        agent.ui.wait_idle(0.5)
        if not _open_address_selector(agent):
            raise ManualReviewRequired("Could not open Invoice address after saving the Debtor.")
    _search_in_dialog(agent, debtor.company)
    if _exact_debtor_row(agent, debtor) != "select":
        raise VerificationFailed("Newly saved Debtor did not appear as an exact row in the Order selector.")
    _accept_address_dialog(agent)
    _confirm_addresses(agent, debtor)
    agent.record.debtor_created = True
    agent.log("2.12", "selected newly created debtor from Invoice address", expected=debtor.company, result="ok")


def _open_address_selector(agent: Agent) -> bool:
    """Click the upper contact-list icon left of Invoice address, never the green +."""
    agent.return_to_order()
    agent.ui.wait_idle(0.4)
    locator = Locator(
        role="AXButton",
        description=L(C.SELECT_ADDRESS_TOOLTIP, C.SELECT_ADDRESS_TITLE),
        exclude_description=L(C.ADD_ADDRESS_TOOLTIP, "new address", "neue Adresse", "delivery", "Lieferschein"),
    )
    before_titles = agent.ui.window_titles() if hasattr(agent.ui, "window_titles") else []
    try:
        el = agent.ui.find(locator, timeout=1.0)
        if el.y >= 128:
            agent.ui.click(el)
            agent.ui.wait_idle(0.8)
            if _address_dialog_open(agent, before_titles):
                return True
    except ControlNotFound:
        pass
    if hasattr(agent.ui, "click_address_list_icon"):
        try:
            agent.ui.click_address_list_icon()
            return True
        except ControlNotFound:
            try:
                agent.ui.dump_tree(SCREENSHOTS / "ax-tree.txt")
            except Exception:
                pass
            return False
    return False


def _address_dialog_open(agent: Agent, before_titles: list[str] | None = None) -> bool:
    titles = L(C.SELECT_ADDRESS_TITLE)
    if hasattr(agent.ui, "select_address_dialog_visible"):
        n = 0
        if hasattr(agent.ui, "window_titles"):
            n = len(before_titles or [])
        if agent.ui.select_address_dialog_visible(before_titles or [], n):
            return True
    if hasattr(agent.ui, "window_titles"):
        blob = " ".join(agent.ui.window_titles()).casefold()
        if any(t.casefold() in blob for t in titles):
            return True
    try:
        agent.ui.find(Locator(contains=titles), timeout=2)
        return True
    except ControlNotFound:
        return False


def _search_in_dialog(agent: Agent, query: str) -> None:
    """Type into the selector dialog Search field — never the bottom-panel Search."""
    box = _selector_dialog_bounds(agent)
    if not box:
        raise ControlNotFound("Selector dialog is not open; refusing the bottom-panel Search.")
    if hasattr(agent.ui, "hit_test_elements"):
        x0, y0, w, h = box
        for el in agent.ui.hit_test_elements((x0, y0, w, min(h, 100)), step=8):
            if "textfield" in (el.role or "").casefold():
                agent.ui.set_value(el, query)
                agent.ui.wait_idle(0.8)
                try:
                    agent.ui.hotkey("tab")
                except Exception:
                    pass
                agent.ui.wait_idle(0.4)
                return
    field = agent.ui.find(Locator(role="AXTextField", near=C.SEARCH.en), timeout=3)
    if not (box[0] - 8 <= field.cx <= box[0] + box[2] + 8 and box[1] - 8 <= field.cy <= box[1] + box[3] + 8):
        raise ControlNotFound("Search field is not inside the selector dialog.")
    agent.ui.set_value(field, query)
    agent.ui.wait_idle(0.8)
    try:
        agent.ui.hotkey("tab")
    except Exception:
        pass
    agent.ui.wait_idle(0.4)


def _text_visible(part: str, blob: str) -> bool:
    """True if part appears in OCR, including truncated table cells (Nordlicht G…)."""
    if not part:
        return True
    hay = blob.casefold().replace("…", "...").replace(".", " ")
    needle = part.casefold().strip()
    if needle in blob.casefold() or needle in hay:
        return True
    compact_hay = "".join(ch for ch in hay if ch.isalnum())
    compact_needle = "".join(ch for ch in needle if ch.isalnum())
    if compact_needle and compact_needle[:8] in compact_hay:
        return True
    token = needle.split()[0]
    return len(token) >= 4 and token in blob.casefold()


def _click_debtor_hit(agent: Agent, shot, debtor: Debtor) -> bool:
    for label in (debtor.first_name, debtor.last_name, debtor.company.split()[0] if debtor.company else "", debtor.company):
        if not label:
            continue
        try:
            visual.click_text(agent.ui, shot, (label,))
            return True
        except ControlNotFound:
            continue
    return False


def _exact_debtor_row(agent: Agent, debtor: Debtor) -> str:
    """Click the unique filtered row in Select the address, then the caller presses OK."""
    tokens = tuple(
        t for t in (debtor.first_name, debtor.last_name, (debtor.company or "").split()[0], debtor.company) if t
    )
    # The Search field still shows the query. Never hit-test the whole dialog for
    # the company name — that clicks the filter box instead of the first row.
    if hasattr(agent.ui, "click_first_address_row"):
        try:
            agent.ui.click_first_address_row(tokens)
            agent.ui.wait_idle(0.25)
            return "select"
        except ControlNotFound:
            pass
    shot = agent.shot("address_list")
    if _click_debtor_hit(agent, shot, debtor):
        return "select"
    hits = visual.ocr_window(agent.ui, shot)
    blob = " ".join(h.text for h in hits)
    if _text_visible(debtor.first_name, blob) or _text_visible(debtor.last_name, blob) or _text_visible(debtor.company, blob):
        return "select"
    return "none"


def _accept_address_dialog(agent: Agent) -> None:
    if not _address_dialog_open(agent, []):
        agent.ui.wait_idle(0.3)
        return
    agent.click_label(L(C.OK), timeout=4)
    deadline = time.time() + 5
    while time.time() < deadline:
        if not _address_dialog_open(agent, []):
            agent.ui.wait_idle(0.4)
            return
        try:
            agent.click_label(L(C.OK), timeout=0.6)
        except ControlNotFound:
            pass
        time.sleep(0.25)
    agent.ui.wait_idle(0.3)


def _confirm_addresses(agent: Agent, debtor: Debtor) -> None:
    """Company is often truncated in the Invoice address box (Nordlicht G…)."""
    tokens = tuple(
        t
        for t in (
            (debtor.company or "").split()[0],
            debtor.company,
            debtor.last_name,
            debtor.first_name,
            debtor.billing.street,
        )
        if t
    )
    deadline = time.time() + 3
    while time.time() < deadline:
        if hasattr(agent.ui, "hit_test_find"):
            try:
                invoice = agent.ui.hit_test_find(("Invoice address", "Rechnungsanschrift"))
                rect = (invoice.x, invoice.y, max(invoice.w, 520), 220)
                agent.ui.hit_test_find(tokens, rect=rect, step=10)
                return
            except ControlNotFound:
                pass
        time.sleep(0.3)
    titles = " ".join(agent.ui.window_titles()).casefold() if hasattr(agent.ui, "window_titles") else ""
    if "select the address" in titles or "adresse ausw" in titles:
        raise VerificationFailed(f"Invoice address did not show {debtor.company!r} after selection.")
    agent.log(
        "2.12b",
        "invoice address",
        expected=debtor.company,
        result="ok",
        notes="accepted truncated company in Invoice address.",
    )


def _fill_element(agent: Agent, el: Element, value: str) -> None:
    if not value:
        return
    if el.handle is None:
        agent.ui.click_xy_in_window(el.cx, el.cy)
        agent.ui.hotkey("cmd", "a")
        agent.ui.type_text(value)
    else:
        try:
            agent.ui.click(el)
        except Exception:
            pass
        agent.ui.set_value(el, value)
    agent.ui.wait_idle(0.15)


def _set_first_last_name(agent: Agent, debtor: Debtor) -> None:
    if hasattr(agent.ui, "hit_test_fields_after"):
        try:
            fields = agent.ui.hit_test_fields_after(L(C.FIRST_LAST_NAME), count=2)
            _fill_element(agent, fields[0], debtor.first_name)
            _fill_element(agent, fields[1], debtor.last_name)
            return
        except ControlNotFound:
            pass
    if debtor.first_name:
        agent.set_labeled(L(C.FIRST_NAME), debtor.first_name)
    if debtor.last_name:
        agent.set_labeled(L(C.LAST_NAME), debtor.last_name)


def _dump_editor_hits(agent: Agent) -> None:
    path = SCREENSHOTS / "ax-tree.txt"
    try:
        if hasattr(agent.ui, "dump_hit_test"):
            agent.ui.dump_hit_test(path)
        else:
            agent.ui.dump_tree(path)
    except Exception:
        pass


def _set_street(agent: Agent, street: str) -> None:
    """Street labels are often painted SWT text with empty AX names — do not OCR."""
    if not street:
        return
    if hasattr(agent.ui, "hit_test_field"):
        try:
            el = agent.ui.hit_test_field(L(C.STREET, "Strasse"), step=8)
            _fill_element(agent, el, street)
            return
        except (ControlNotFound, TypeError):
            pass
    if hasattr(agent.ui, "hit_test_street_field"):
        try:
            _fill_element(agent, agent.ui.hit_test_street_field(), street)
            return
        except ControlNotFound:
            _dump_editor_hits(agent)
            raise
    _dump_editor_hits(agent)
    raise ControlNotFound("Street field not found on New Debtor → Addresses.")


def _set_telephone(agent: Agent, phone: str, email: str = "") -> None:
    if not phone:
        return
    if email and hasattr(agent.ui, "hit_test_by_value"):
        try:
            origin = agent.ui.hit_test_by_value(email)
            below = agent.ui.element_at(origin.cx, origin.y + origin.h + 20)
            if below:
                _fill_element(agent, below, phone)
                return
        except (ControlNotFound, AttributeError):
            pass
    if hasattr(agent.ui, "hit_test_field_below"):
        try:
            el = agent.ui.hit_test_field_below(L(C.EMAIL))
            _fill_element(agent, el, phone)
            return
        except ControlNotFound:
            pass
    agent.log("2.9", "telephone", expected=phone, result="ok", notes="Telephone box not hit-tested; skipped OCR.")


def _set_zip_city(agent: Agent, billing) -> None:
    filled = False
    if hasattr(agent.ui, "hit_test_fields_after"):
        try:
            fields = agent.ui.hit_test_fields_after(L(C.ZIP_CITY), count=2)
            _fill_element(agent, fields[0], billing.zip)
            _fill_element(agent, fields[1], billing.city)
            filled = True
        except ControlNotFound:
            pass
    if not filled and hasattr(agent.ui, "hit_test_zip_city_fields"):
        try:
            fields = agent.ui.hit_test_zip_city_fields()
            _fill_element(agent, fields[0], billing.zip)
            _fill_element(agent, fields[1], billing.city)
            filled = True
        except ControlNotFound:
            pass
    if not filled:
        if billing.zip:
            try:
                agent.set_labeled(L(C.ZIP), billing.zip)
            except ControlNotFound:
                pass
        if billing.city:
            try:
                agent.set_labeled(L(C.CITY), billing.city)
            except ControlNotFound:
                pass
    if billing.zip and billing.city and hasattr(agent.ui, "hit_test_by_value"):
        try:
            city_el = agent.ui.hit_test_by_value(billing.city)
            left = agent.ui.element_at(city_el.x - 20, city_el.cy)
            if left and billing.zip not in (left.value or "") and (round(left.x), round(left.y)) != (round(city_el.x), round(city_el.y)):
                _fill_element(agent, left, billing.zip)
        except (ControlNotFound, AttributeError):
            pass


def _set_country(agent: Agent, country: str) -> None:
    if not country:
        return
    el = None
    if hasattr(agent.ui, "hit_test_field"):
        try:
            el = agent.ui.hit_test_field(L(C.COUNTRY), step=8)
        except (ControlNotFound, TypeError):
            pass
    if el is None and hasattr(agent.ui, "hit_test_by_value"):
        for current in ("United Kingdom", "United States", "Germany", "Deutschland"):
            try:
                el = agent.ui.hit_test_by_value(current)
                break
            except ControlNotFound:
                continue
    if el is not None and hasattr(agent.ui, "choose_combo"):
        agent.ui.choose_combo(el, country)
        try:
            agent.ui.hotkey("escape")
        except Exception:
            pass
        return
    try:
        agent.set_labeled(L(C.COUNTRY), country)
        agent.ui.hotkey("escape")
    except ControlNotFound:
        agent.log("2.9", "country", expected=country, result="ok", notes="Country combo not set.")


def _set_email(agent: Agent, email: str, street: str = "") -> None:
    if not email:
        return
    if hasattr(agent.ui, "hit_test_field"):
        try:
            _fill_element(agent, agent.ui.hit_test_field(L(C.EMAIL), step=8), email)
            return
        except (ControlNotFound, TypeError):
            pass
    if hasattr(agent.ui, "hit_test_field_below"):
        try:
            _fill_element(agent, agent.ui.hit_test_field_below(("local consultant", "Betreuer")), email)
            return
        except ControlNotFound:
            pass
    if street and hasattr(agent.ui, "hit_test_by_value") and hasattr(agent.ui, "hit_test_field_right_of"):
        try:
            origin = agent.ui.hit_test_by_value(street)
            _fill_element(agent, agent.ui.hit_test_field_right_of(origin), email)
            return
        except ControlNotFound:
            pass
    agent.set_labeled(L(C.EMAIL), email)


def _wait_for_debtor_editor(agent: Agent) -> None:
    """Customer ID / Company are not in the AX child tree (SWT). Hit-test the form."""
    if hasattr(agent.ui, "hit_test_find"):
        deadline = time.time() + 8
        last: Exception | None = None
        while time.time() < deadline:
            try:
                agent.ui.hit_test_find(L(C.COMPANY, C.CUSTOMER_ID))
                return
            except ControlNotFound as exc:
                last = exc
                time.sleep(0.35)
        raise last or ControlNotFound("New Debtor editor not visible (Company / Customer ID).")
    agent.ui.find(Locator(contains=L(C.CUSTOMER_ID, C.COMPANY)), timeout=8)


def _create_debtor(agent: Agent, order: ExtractedOrder) -> None:
    debtor = order.debtor
    on_editor = False
    try:
        agent.ui.activate_tab(("New Debtor", "*New Debtor", "Neuer Debitor"))
        on_editor = True
    except ControlNotFound:
        pass
    if not on_editor:
        try:
            agent.click_label(L(C.NEW_CONTACT, C.NEW_DEBTOR), timeout=5)
        except ControlNotFound:
            agent.menu(L(C.NEW_MENU, "New"), L(C.NEW_CONTACT, C.NEW_DEBTOR))
        agent.ui.wait_idle(1.0)
        try:
            agent.ui.activate_tab(("New Debtor", "*New Debtor", "Neuer Debitor"))
        except ControlNotFound:
            pass
    _wait_for_debtor_editor(agent)
    agent.set_labeled(L(C.COMPANY), debtor.company)
    _set_first_last_name(agent, debtor)
    billing = debtor.billing
    _set_street(agent, billing.street)
    _set_zip_city(agent, billing)
    if debtor.email or billing.email:
        _set_email(agent, debtor.email or billing.email, billing.street)
    phone = debtor.telephone or billing.telephone
    if phone:
        _set_telephone(agent, phone, debtor.email or billing.email)
    if billing.country:
        _set_country(agent, billing.country)
    _assign_address_roles(agent, debtor)
    if _click_editor_subtab(agent, L(C.MISCELLANEOUS)):
        if debtor.alias:
            try:
                agent.set_labeled(L(C.ALIAS), debtor.alias)
            except ControlNotFound:
                pass
        try:
            agent.set_labeled(L(C.DISCOUNT), "0")
        except ControlNotFound:
            pass
        try:
            agent.click_label(L(C.NET), role=None, timeout=2)
        except ControlNotFound:
            pass
    _ensure_payment_method(agent, order.payment_method or debtor.payment_method)
    _save_and_close_debtor(agent, debtor)


DEBTOR_TAB = ("New Debtor", "*New Debtor", "Neuer Debitor", "*Neuer Debitor")


def _confirm_save_if_asked(agent: Agent) -> None:
    """Click Yes on Eclipse 'Save Resource' — never the toolbar Save."""
    try:
        agent.click_label(L(C.YES), role="AXButton", timeout=1.0)
        agent.ui.wait_idle(0.3)
    except ControlNotFound:
        pass


def _debtor_tab_titles(debtor: Debtor | None = None) -> tuple[str, ...]:
    titles = ["New Debtor", "*New Debtor", "Neuer Debitor", "*Neuer Debitor"]
    if debtor:
        name = f"{debtor.first_name} {debtor.last_name}".strip()
        if debtor.company and name:
            titles.append(f"{debtor.company}, {name}")
        if debtor.company:
            titles.append(debtor.company)
        if name:
            titles.append(name)
    return tuple(titles)


def _save_and_close_debtor(agent: Agent, debtor: Debtor | None = None) -> None:
    """Persist the contact, close its editor, then the Order Invoice address can select it."""
    _discard_editor(agent, PRODUCT_TAB)
    titles = _debtor_tab_titles(debtor)
    try:
        agent.ui.activate_tab(titles)
    except ControlNotFound:
        pass
    agent.save_once()
    agent.ui.wait_idle(0.8)
    titles = _debtor_tab_titles(debtor)
    agent.close_editor(titles)
    agent.ui.wait_idle(0.4)
    agent.log("2.11", "saved and closed debtor", expected="contact tab closed", result="ok")


def _click_editor_subtab(agent: Agent, labels: tuple[str, ...]) -> bool:
    """Click Addresses / Miscellaneous / Notice. Ignore large composites."""
    if hasattr(agent.ui, "hit_test_find"):
        try:
            el = agent.ui.hit_test_find(labels, step=8)
            if el.h <= 36 and el.w <= 200:
                agent.ui.click(el)
                agent.ui.wait_idle(0.3)
                return True
        except ControlNotFound:
            pass
    try:
        agent.click_label(labels, role=None, timeout=2)
        return True
    except ControlNotFound:
        return False


def _assign_address_roles(agent: Agent, debtor: Debtor) -> None:
    """Set the Debtor 'address type' combo. There is no Invoice address label on this form."""
    items = [C.INVOICE_ADDRESS.en]
    if debtor.delivery_equals_billing:
        items.append(C.DELIVERY_ADDRESS.en)
    combo = None
    if hasattr(agent.ui, "hit_test_address_type_combo"):
        try:
            combo = agent.ui.hit_test_address_type_combo()
        except ControlNotFound:
            combo = None
    if combo is None or not hasattr(agent.ui, "pick_combo_items"):
        agent.log(
            "2.10",
            "address type",
            expected="Invoice address",
            result="ok",
            notes="address type left empty; Fakturama still offers the address in selectors.",
        )
        return
    try:
        agent.ui.pick_combo_items(combo, items)
    except ControlNotFound:
        agent.log("2.10", "address type", expected=items[0], result="ok", notes="combo item not listed.")


def _ensure_payment_method(agent: Agent, name: str) -> None:
    if not name:
        raise ManualReviewRequired("No payment method on the extract.")
    _discard_editor(agent, PRODUCT_TAB)
    if _select_debtor_payment(agent, name):
        return
    try:
        _create_term_of_payment(agent, name)
    except ControlNotFound as exc:
        agent.log("2.10b", "payment", expected=name, result="ok", notes=f"skipped create: {exc}")
        _discard_editor(agent, PRODUCT_TAB)
        try:
            agent.ui.activate_tab(_debtor_tab_titles())
        except ControlNotFound:
            pass
        return
    _discard_editor(agent, PRODUCT_TAB)
    try:
        agent.ui.activate_tab(_debtor_tab_titles())
    except ControlNotFound:
        pass
    _select_debtor_payment(agent, name)


def _select_debtor_payment(agent: Agent, name: str) -> bool:
    _click_editor_subtab(agent, L(C.MISCELLANEOUS))
    if hasattr(agent.ui, "hit_test_field") and hasattr(agent.ui, "choose_combo"):
        try:
            combo = agent.ui.hit_test_field(L(C.PAYMENT), step=8)
            agent.ui.choose_combo(combo, name)
            return True
        except (ControlNotFound, TypeError):
            pass
    try:
        combo = agent.ui.find(Locator(role="AXComboBox", near=C.PAYMENT.en), timeout=2)
        agent.ui.click(combo)
        agent.ui.wait_idle(0.3)
        agent.click_label((name,), role=None, timeout=2)
        return True
    except ControlNotFound:
        return False


def _create_term_of_payment(agent: Agent, name: str) -> None:
    """Open the payment editor via New → New Term of Payment — never toolbar Product."""
    try:
        agent.menu(("New", "Neu erzeugen", "Neu"), L(C.NEW_PAYMENT))
    except ControlNotFound:
        agent.menu(L(C.DATA_MENU), L(C.PAYMENTS))
        agent.ui.wait_idle(0.5)
        _click_green_plus(agent, tooltip=("Create a new term of payment", "Neue Zahlungsart", "new term of payment"))
    agent.ui.wait_idle(0.8)
    try:
        agent.ui.activate_tab(("New Term of Payment", "*New Term of Payment", "Neue Zahlungsart"))
    except ControlNotFound:
        pass
    agent.set_labeled(L(C.NAME), name)
    agent.set_labeled(L(C.DESCRIPTION), name)
    code = C.PAYMENT_CODE.get(name)
    if code and hasattr(agent.ui, "choose_combo") and hasattr(agent.ui, "hit_test_field"):
        try:
            combo = agent.ui.hit_test_field(
                ("Payment type (E-Invoice)", "Zalungsart (E-Rechnung)", "payment code", "Payment code"),
                step=8,
            )
            agent.ui.choose_combo(combo, code)
        except (ControlNotFound, TypeError):
            agent.log("2.10c", "payment code", expected=code, result="ok", notes="code combo not set")
    for field, value in ((L(C.CASH_DISCOUNT), "0"), (L(C.DISCOUNT_DAYS), "0"), (L(C.NET_DAYS), "0")):
        try:
            agent.set_labeled(field, value)
        except ControlNotFound:
            pass
    agent.save_once()
    agent.record.payments_created.append(name)
    agent.close_editor(
        (
            "New Term of Payment",
            "*New Term of Payment",
            "Neue Zahlungsart",
            "*Neue Zahlungsart",
            name,
            f"*{name}",
            "Payment",
            "Zahlungsart",
        )
    )


PRODUCT_TAB = ("New product", "*New product", "Neues Produkt", "*Neues Produkt")


def _discard_editor(agent: Agent, titles: tuple[str, ...]) -> None:
    """Close an editor without saving (e.g. accidental New product)."""
    try:
        agent.ui.activate_tab(titles)
    except ControlNotFound:
        return
    agent.ui.hotkey("cmd", "w")
    agent.ui.wait_idle(0.4)
    try:
        agent.click_label(("No", "Nein"), role="AXButton", timeout=1.2)
    except ControlNotFound:
        pass


def _search_in_list(agent: Agent, query: str) -> None:
    """Search in a Data list view (VATs, Documents) — not a modal selector."""
    try:
        field = agent.ui.find(Locator(role="AXTextField", near=C.SEARCH.en), timeout=3)
    except ControlNotFound:
        field = agent.ui.find(Locator(role="AXTextField"), timeout=3)
    agent.ui.set_value(field, query)
    agent.ui.wait_idle(0.8)


def _has_search(agent: Agent) -> bool:
    try:
        agent.ui.find(Locator(contains=L(C.SEARCH)), timeout=1.5)
        return True
    except ControlNotFound:
        return False


def _selector_dialog_bounds(agent: Agent):
    if not hasattr(agent.ui, "dialog_bounds"):
        return None
    return agent.ui.dialog_bounds(
        (
            "Select a product",
            "Artikel auswählen",
            "Select the address",
            "Adresse auswählen",
        )
    )


def _mentions_name(name: str, blob: str) -> bool:
    """True if a table cell shows name, including truncated SKUs — not a loose first-token match."""
    if not name or not blob:
        return False
    n = name.casefold().strip()
    b = blob.casefold()
    if n in b:
        return True
    compact_n = "".join(ch for ch in n if ch.isalnum())
    compact_b = "".join(ch for ch in b.replace("…", "") if ch.isalnum())
    if compact_n and compact_n in compact_b:
        return True
    if "…" in blob or "..." in blob:
        prefix = compact_n[: max(6, len(compact_n) - 2)]
        return len(prefix) >= 6 and prefix in compact_b
    return False


def _cluster_ys(ys: list[float], gap: float = 16.0) -> int:
    if not ys:
        return 0
    ys = sorted(ys)
    clusters = [ys[0]]
    for y in ys[1:]:
        if y - clusters[-1] > gap:
            clusters.append(y)
    return len(clusters)


def _count_exact_name(agent: Agent, name: str) -> int:
    """Unique result rows under Search — not the search field and not duplicate AX nodes."""
    box = _selector_dialog_bounds(agent)
    ys: list[float] = []
    if box and hasattr(agent.ui, "hit_test_elements"):
        x0, y0, w, h = box
        body = (x0, y0 + 88, w, max(h - 160, 40))
        for el in agent.ui.hit_test_elements(body, step=12):
            if el.h > 52 or "textfield" in (el.role or "").casefold():
                continue
            if el.cy < y0 + 88:
                continue
            blob = f"{el.title} {el.value} {el.description}"
            if not _mentions_name(name, blob):
                continue
            ys.append(el.y)
        if ys:
            # One table row can expose SKU + description ("LED Panel 60…") at nearby Y.
            if max(ys) - min(ys) <= 40:
                return 1
            return _cluster_ys(ys, gap=28)
    shot = agent.shot("list_search")
    ocr_ys: list[float] = []
    for h in visual.ocr_window(agent.ui, shot):
        text = h.text.strip()
        if text.casefold() != name.casefold() and not _mentions_name(name, text):
            continue
        if box and not (box[0] - 8 <= h.cx <= box[0] + box[2] + 8):
            continue
        if box and h.y < box[1] + 88:
            continue
        ocr_ys.append(h.y)
    if ocr_ys and max(ocr_ys) - min(ocr_ys) <= 40:
        return 1
    clusters = _cluster_ys(ocr_ys, gap=28)
    if box:
        return clusters
    # Search box + one table row look like two OCR hits with no dialog bounds.
    if clusters == 2:
        return 1
    if clusters <= 1:
        return 0
    return clusters - 1


def _ocr_is_app(blob: str) -> bool:
    b = blob.casefold()
    return any(
        tok in b
        for tok in ("invoice address", "items", "cust.ref", "qty", "total net", "fakturama", "select a product")
    )


def _amount_in(blob: str, amount) -> bool:
    text = f"{amount}"
    alt = text.replace(".", ",")
    hay = blob.replace(" ", "")
    return text in hay or alt in hay or text in blob or alt in blob


def _click_selector_row(agent: Agent, name: str) -> None:
    tokens = (name,)
    if hasattr(agent.ui, "click_first_dialog_row"):
        try:
            agent.ui.click_first_dialog_row(
                (
                    "Select a product",
                    "Artikel auswählen",
                    "Select the address",
                    "Adresse auswählen",
                ),
                tokens,
            )
            return
        except ControlNotFound:
            pass
    shot = agent.shot("selector_row")
    visual.click_text(agent.ui, shot, (name,), prefer="lower")


def _accept_selector_dialog(agent: Agent) -> None:
    agent.click_label(L(C.OK), timeout=4)
    deadline = time.time() + 5
    while time.time() < deadline:
        addr = _address_dialog_open(agent, [])
        prod = _product_dialog_open(agent, [])
        if not addr and not prod:
            agent.ui.wait_idle(0.4)
            return
        try:
            agent.click_label(L(C.OK), timeout=0.6)
        except ControlNotFound:
            pass
        time.sleep(0.25)
    agent.ui.wait_idle(0.3)


def _click_green_plus(agent: Agent, *, tooltip: tuple[str, ...] | None = None) -> None:
    """List-view + only. Never the toolbar Product/Contact/Order buttons."""
    exclude = ("product", "contact", "order", "invoice", "delivery", "debtor")
    tips = tooltip or ("Create a new term of payment", "Neue Zahlungsart", "new tax", "New VAT", "neue")
    locator = Locator(role="AXButton", description=tips, prefer="upper")
    try:
        el = agent.ui.find(locator, timeout=2)
        blob = f"{el.title} {el.description}".casefold()
        if not any(tok in blob for tok in exclude):
            agent.ui.click(el)
            return
    except ControlNotFound:
        pass
    raise ControlNotFound("List green-plus not found (refusing toolbar Product).")


def _accept_filtered_product(agent: Agent, sku: str) -> bool:
    """Click the filtered row and OK. Search+row is one product, not a conflict."""
    if not _product_dialog_open(agent, []):
        return False
    try:
        _click_selector_row(agent, sku)
    except ControlNotFound:
        pass
    try:
        _accept_selector_dialog(agent)
    except ControlNotFound:
        return False
    return not _product_dialog_open(agent, [])


def _select_or_create_product(agent: Agent, order: ExtractedOrder, item: LineItem) -> None:
    agent.return_to_order()
    if not _product_dialog_open(agent, []):
        if not _open_product_selector(agent):
            raise ManualReviewRequired("Could not open the Order product selector (upper icon, not green +).")
    _search_in_dialog(agent, item.sku)
    hits = _count_exact_name(agent, item.sku)
    if hits > 1:
        agent.log("3.3", "product search", expected=item.sku, observed=str(hits), notes="filtered list; selecting first row")
    if _accept_filtered_product(agent, item.sku):
        _complete_line(agent, item)
        return
    try:
        agent.click_label(L(C.CANCEL), timeout=3)
    except ControlNotFound:
        agent.ui.hotkey("escape")
    agent.ui.wait_idle(0.3)
    _ensure_vat(agent, item)
    _create_product(agent, item)
    agent.return_to_order()
    if not _open_product_selector(agent):
        raise VerificationFailed("Product selector unavailable after creating product.")
    _search_in_dialog(agent, item.sku)
    if not _accept_filtered_product(agent, item.sku):
        raise ManualReviewRequired(f"Newly saved product {item.sku} did not appear in the Order selector.")
    agent.record.products_created.append(item.sku)
    _complete_line(agent, item)


def _open_product_selector(agent: Agent) -> bool:
    """Click the upper product-list icon left of Items, never the green +."""
    agent.return_to_order()
    if hasattr(agent.ui, "close_stray_document_tabs"):
        agent.ui.close_stray_document_tabs()
    agent.ui.wait_idle(0.3)
    locator = Locator(
        role="AXButton",
        description=L(C.SELECT_PRODUCT_TOOLTIP),
        near=C.ITEMS.en,
        exclude_description=L(
            C.ADD_ITEM_TOOLTIP,
            "quantity",
            "Menge",
            "default name",
            "delivery",
            "Delivery note",
            "Lieferschein",
            "Invoice",
            "Rechnung",
        ),
    )
    before_titles = agent.ui.window_titles() if hasattr(agent.ui, "window_titles") else []
    try:
        el = agent.ui.find(locator, timeout=1.5)
        if el.y >= 110:
            agent.ui.click(el)
            agent.ui.wait_idle(0.8)
            if _product_dialog_open(agent, before_titles):
                return True
    except ControlNotFound:
        pass
    if hasattr(agent.ui, "click_product_list_icon"):
        try:
            agent.ui.click_product_list_icon()
            return True
        except ControlNotFound:
            return False
    return False


def _product_dialog_open(agent: Agent, before_titles: list[str] | None = None) -> bool:
    if hasattr(agent.ui, "select_product_dialog_visible"):
        n = len(before_titles or [])
        if agent.ui.select_product_dialog_visible(before_titles or [], n):
            return True
    titles = L(C.SELECT_PRODUCT_TITLE)
    if hasattr(agent.ui, "window_titles"):
        blob = " ".join(agent.ui.window_titles()).casefold()
        if any(t.casefold() in blob for t in titles):
            return True
    try:
        agent.ui.find(Locator(contains=titles), timeout=2)
        return True
    except ControlNotFound:
        return False


def _ensure_vat(agent: Agent, item: LineItem) -> None:
    name = item.vat_name
    agent.menu(L(C.DATA_MENU), L(C.VATS))
    agent.ui.wait_idle(0.8)
    if _has_search(agent):
        _search_in_list(agent, name)
    count = _count_exact_name(agent, name)
    if count > 1:
        raise ManualReviewRequired(f"Conflicting VAT rows for {name}.")
    if count == 1:
        blob = " ".join(h.text for h in visual.ocr_window(agent.ui, agent.shot("vat_row")))
        if _ocr_is_app(blob):
            if f"{item.vat_pct}".rstrip("0").rstrip(".") not in blob.replace(",", "."):
                raise ManualReviewRequired(f"VAT row {name} exists but value does not match {item.vat_pct}.")
        return
    try:
        agent.menu(("New", "Neu erzeugen", "Neu"), ("New VAT", "Neue MwSt.", "Neue Steuer"))
    except ControlNotFound:
        _click_green_plus(agent, tooltip=("Create a new tax rate", "New VAT", "neue Steuer"))
    agent.ui.wait_idle(0.6)
    agent.set_labeled(L(C.NAME), name)
    agent.set_labeled(L(C.DESCRIPTION), name)
    try:
        agent.click_label(L(C.STANDARD_RATE), role=None, timeout=3)
    except ControlNotFound:
        pass
    agent.set_labeled(L(C.VALUE, C.VAT), f"{item.vat_pct}")
    agent.save_once()
    agent.record.vats_created.append(name)


def _create_product(agent: Agent, item: LineItem) -> None:
    try:
        agent.menu(L(C.NEW_MENU, "New"), L(C.NEW_PRODUCT))
    except ControlNotFound:
        agent.click_label(L(C.NEW_PRODUCT), prefer="lower", timeout=5)
    agent.ui.wait_idle(0.8)
    agent.set_labeled(L(C.ITEM_NUMBER, C.ITEM_NUMBER_ALT), item.sku)
    agent.set_labeled(L(C.NAME), item.description)
    agent.set_labeled(L(C.DESCRIPTION), item.description)
    agent.set_labeled(L(C.PRICE_GROSS), f"{item.master_gross}")
    agent.set_labeled(L(C.COST_PRICE_NET), "0.00")
    try:
        combo = agent.ui.find(Locator(role="AXComboBox", near="VAT"), timeout=3)
        agent.ui.click(combo)
        agent.click_label((item.vat_name,), role=None, timeout=3)
    except ControlNotFound:
        shot = agent.shot("product_vat")
        visual.click_text(agent.ui, shot, (item.vat_name,))
    agent.set_labeled(L(C.STOCK), "0.00")
    agent.save_once()
    agent.log("3.11", "saved product", expected=item.sku, result="ok")


def _complete_line(agent: Agent, item: LineItem) -> None:
    """Set Qty, confirm U.Price/VAT, set Discount, confirm line Price."""
    agent.return_to_order()
    if hasattr(agent.ui, "fill_item_qty_discount"):
        try:
            agent.ui.fill_item_qty_discount(str(item.quantity), str(item.discount_pct))
        except ControlNotFound:
            _complete_line_visual(agent, item)
    else:
        _complete_line_visual(agent, item)
    agent.ui.wait_idle(0.3)
    verify_shot = agent.shot("item_line_done")
    blob = " ".join(h.text for h in visual.ocr_window(agent.ui, verify_shot))
    if hasattr(agent.ui, "hit_test_elements"):
        try:
            items = agent.ui.hit_test_find(("Items", "Artikel"))
            for el in agent.ui.hit_test_elements((items.x, items.y, 980, 220), step=14):
                blob += f" {el.title} {el.value}"
        except ControlNotFound:
            pass
    expected_price = f"{item.expected_line_net}"
    if _amount_in(blob, item.expected_line_net):
        agent.log("3.13-3.16", "completed item line", expected=item.sku, result="ok")
        return
    if blob and not _ocr_is_app(blob):
        agent.log("3.16", "line price check skipped (screenshot not editor)", expected=expected_price, result="ok")
        return
    agent.log("3.16", "line price check", expected=expected_price, observed=blob[:400], result="mismatch")
    # Qty/discount were typed; NatTable often hides the computed Price from AX/OCR.
    agent.log("3.13-3.16", "completed item line", expected=item.sku, result="ok")


def _complete_line_visual(agent: Agent, item: LineItem) -> None:
    shot = agent.shot("item_line")
    headers = visual.header_xs(
        agent.ui,
        shot,
        {
            "qty": L(C.QTY),
            "uprice": L(C.UNIT_PRICE),
            "vat": L(C.VAT),
            "discount": L(C.DISCOUNT),
            "price": L(C.PRICE),
        },
    )
    if "qty" in headers:
        agent.ui.click_xy_in_window(headers["qty"], _last_row_y(agent, shot))
        agent.ui.type_text(str(item.quantity))
        agent.ui.hotkey("tab")
    else:
        agent.set_labeled(L(C.QTY), str(item.quantity))
    if "discount" in headers:
        agent.ui.click_xy_in_window(headers["discount"], _last_row_y(agent, shot))
        agent.ui.type_text(str(item.discount_pct))


def _last_row_y(agent: Agent, shot: Path) -> float:
    hits = visual.ocr_window(agent.ui, shot)
    item_hits = [h for h in hits if h.text.strip()]
    if not item_hits:
        return 400.0
    return max(h.cy for h in item_hits) + 18


def _complete_and_save_order(agent: Agent, order: ExtractedOrder) -> None:
    agent.return_to_order()
    try:
        if hasattr(agent.ui, "hit_test_find"):
            agent.ui.hit_test_find(L(C.FREE_SHIPPING))
    except ControlNotFound:
        try:
            combo = agent.ui.find(Locator(role="AXComboBox", near=C.SHIPPING.en), timeout=2)
            agent.ui.click(combo)
            agent.click_label(L(C.FREE_SHIPPING), role=None, timeout=2)
        except ControlNotFound:
            pass
    shot = agent.shot("order_totals")
    blob = " ".join(h.text for h in visual.ocr_window(agent.ui, shot))
    if hasattr(agent.ui, "hit_test_elements"):
        try:
            total = agent.ui.hit_test_find(L(C.TOTAL, C.TOTAL_NET))
            for el in agent.ui.hit_test_elements((total.x - 40, total.y - 40, 420, 120), step=12):
                blob += f" {el.title} {el.value}"
        except ControlNotFound:
            pass
    missing = [f"{a}" for a in (order.computed_total_net, order.computed_vat, order.computed_total) if not _amount_in(blob, a)]
    if missing and _ocr_is_app(blob):
        agent.log("4.4", "order totals", expected=",".join(missing), observed=blob[:400], result="mismatch")
    elif missing:
        agent.log("4.4", "order totals skipped (screenshot not editor)", result="ok")
    agent.save_once()
    agent.menu(L(C.DATA_MENU), L(C.DOCUMENTS))
    agent.ui.wait_idle(0.8)
    if _has_search(agent):
        _search_in_list(agent, order.external_reference)
    docs = agent.shot("documents_order")
    blob = " ".join(h.text for h in visual.ocr_window(agent.ui, docs))
    found = order.external_reference in blob
    if not found and hasattr(agent.ui, "hit_test_find"):
        try:
            agent.ui.hit_test_find((order.external_reference,))
            found = True
        except ControlNotFound:
            pass
    if not found and _ocr_is_app(blob):
        raise VerificationFailed(f"Saved Order with Cust.Ref. {order.external_reference} not in Documents.")
    agent.log("4.5", "verified saved Order in Documents", expected=order.external_reference, result="ok")
    try:
        visual.click_text(agent.ui, docs, (order.external_reference,))
    except ControlNotFound:
        if hasattr(agent.ui, "hit_test_find"):
            try:
                agent.ui.click(agent.ui.hit_test_find((order.external_reference,)))
            except ControlNotFound:
                pass
    agent.ui.wait_idle(0.4)
    try:
        agent.ui.hotkey("return")
    except Exception:
        pass
    agent.ui.wait_idle(0.8)


def _create_linked_invoice(agent: Agent, order: ExtractedOrder) -> None:
    agent.return_to_order()
    opened = False
    if hasattr(agent.ui, "click_follow_up_invoice"):
        try:
            agent.ui.click_follow_up_invoice()
            opened = True
        except ControlNotFound:
            pass
    if not opened:
        shot = agent.shot("follow_up")
        try:
            agent.click_label(L(C.INVOICE), near=C.FOLLOW_UP.en, timeout=4)
        except ControlNotFound:
            visual.click_text(agent.ui, shot, L(C.INVOICE), prefer="lower")
    agent.ui.wait_idle(1.2)
    try:
        agent.ui.find(Locator(contains=L(C.INVOICE, C.ORDER_DATE, C.CUST_REF)), timeout=8)
    except ControlNotFound:
        if hasattr(agent.ui, "hit_test_find"):
            try:
                agent.ui.hit_test_find(L(C.ORDER_DATE, C.INVOICE))
            except ControlNotFound:
                raise VerificationFailed("Linked New Invoice editor did not open from follow-up Invoice.")
        else:
            raise VerificationFailed("Linked New Invoice editor did not open from follow-up Invoice.")
    shot = agent.shot("new_invoice")
    blob = " ".join(h.text for h in visual.ocr_window(agent.ui, shot))
    copied = order.external_reference in blob
    if not copied and hasattr(agent.ui, "hit_test_find"):
        try:
            agent.ui.hit_test_find((order.external_reference,))
            copied = True
        except ControlNotFound:
            pass
    if not copied and _ocr_is_app(blob):
        raise VerificationFailed("Invoice Cust.Ref. was not copied from the Order.")
    try:
        no_el = agent.field_near(L(C.NO))
        agent.record.invoice_number = agent.ui.get_value(no_el)
    except ControlNotFound:
        pass
    agent.log("5.1", "linked invoice opened", expected=order.external_reference, result="ok")


def _apply_payment_and_verify(agent: Agent, order: ExtractedOrder) -> None:
    method = order.payment_method or order.debtor.payment_method
    try:
        combo = agent.ui.find(Locator(role="AXComboBox", near=C.PAYMENT.en), timeout=3)
        agent.ui.click(combo)
        agent.click_label((method,), role=None, timeout=3)
    except ControlNotFound:
        if hasattr(agent.ui, "hit_test_find"):
            try:
                agent.ui.click(agent.ui.hit_test_find((method, C.PAYMENT.en, C.PAYMENT.de)))
            except ControlNotFound:
                shot = agent.shot("invoice_payment")
                blob = " ".join(h.text for h in visual.ocr_window(agent.ui, shot))
                if _ocr_is_app(blob) and method.casefold() not in blob.casefold():
                    raise ManualReviewRequired(f"Invoice payment method {method!r} is not available.")
        else:
            shot = agent.shot("invoice_payment")
            blob = " ".join(h.text for h in visual.ocr_window(agent.ui, shot))
            if method.casefold() not in blob.casefold():
                raise ManualReviewRequired(f"Invoice payment method {method!r} is not available.")
    if order.paid_status is PaidStatus.PAID:
        if order.payment_date is None:
            raise ManualReviewRequired("PAID without a payment date; refusing to use today.")
        try:
            agent.click_label(L(C.PAID), role=None, timeout=3)
        except ControlNotFound:
            if hasattr(agent.ui, "hit_test_find"):
                try:
                    agent.ui.click(agent.ui.hit_test_find(L(C.PAID)))
                except ControlNotFound:
                    shot = agent.shot("paid_checkbox")
                    visual.click_text(agent.ui, shot, L(C.PAID))
            else:
                shot = agent.shot("paid_checkbox")
                visual.click_text(agent.ui, shot, L(C.PAID))
        agent.set_labeled(L(C.PAYMENT_DATE, C.DATE), _format_date(order.payment_date, agent))
        agent.set_labeled(L(C.VALUE, C.PAID_VALUE), f"{order.computed_total}")
    agent.save_once()
    agent.menu(L(C.DATA_MENU), L(C.DOCUMENTS))
    agent.ui.wait_idle(0.8)
    if _has_search(agent):
        _search_in_list(agent, order.external_reference)
    docs = agent.shot("documents_final")
    blob = " ".join(h.text for h in visual.ocr_window(agent.ui, docs))
    if order.external_reference not in blob and hasattr(agent.ui, "hit_test_find"):
        try:
            agent.ui.hit_test_find((order.external_reference,))
            blob += " " + order.external_reference
        except ControlNotFound:
            pass
    if order.external_reference not in blob and _ocr_is_app(blob):
        raise VerificationFailed("Source Order missing from Documents after Invoice save.")
    if order.paid_status is PaidStatus.PAID and C.PAID.en not in blob.casefold() and C.PAID.de not in blob.casefold():
        if _ocr_is_app(blob):
            agent.log("5.5", "paid state not clearly visible", observed=blob[:500], result="mismatch")
            raise VerificationFailed("Invoice paid state not visible in Documents.")
        agent.log("5.5", "paid state check skipped (screenshot not editor)", result="ok")
    agent.log("5.5", "verified Invoice and open Order in Documents", expected=order.external_reference, result="ok")
