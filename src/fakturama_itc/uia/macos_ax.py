"""macOS accessibility driver — the platform equivalent of Microsoft UIA.

Fakturama is Eclipse SWT. Controls are discovered by AXRole + AXTitle /
AXDescription / AXHelp, never by stored screen coordinates.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from fakturama_itc.exceptions import ControlNotFound, ManualReviewRequired
from fakturama_itc.exceptions import ACCESSIBILITY_HELP, WINDOW_NOT_VISIBLE_HELP
from fakturama_itc.uia.protocol import Element, Locator

BUNDLE_ID = "Fakturama.ID"
APP_NAME = "Fakturama"
APP_PATH = "/Applications/Fakturama/Fakturama2.app"
PROCESS_NAMES = ("Fakturama", "Fakturama2")
# NSApplicationActivateAllWindows | NSApplicationActivateIgnoringOtherApps
_ACTIVATE_ALL_AND_FRONT = (1 << 0) | (1 << 1)


def _norm(text: object) -> str:
    return " ".join(str(text or "").split()).casefold()


def _trunc_match(token: str, blob: str) -> bool:
    """Match full labels against truncated UI cells (Nordlicht G… vs Nordlicht GmbH).

    Do not treat a short blob as a match for a longer token:
    toolbar 'Invoice' must not match 'Invoice address'.
    """
    if not token or not blob:
        return False
    if token == blob or token in blob:
        return True
    t = token.replace("…", " ").replace("...", " ").strip(" .")
    b = blob.replace("…", " ").replace("...", " ").strip(" .")
    if not t or not b:
        return False
    if t in b:
        return True
    if "…" in blob or "..." in blob:
        return len(b) >= 4 and t.startswith(b)
    if t.startswith(b) and len(b) >= 8:
        rest = t[len(b) :]
        # toolbar 'Invoice' / 'Delivery' must not match 'Invoice address' / 'Delivery Note'
        if rest.startswith(" ") and len(rest.strip()) >= 3:
            return False
        return True
    return False


def _any_match(observed: str, variants: tuple[str, ...]) -> bool:
    hay = _norm(observed)
    if not hay:
        return False
    return any(_norm(v) == hay or _norm(v) in hay for v in variants if v)


def _is_editable(el: Element) -> bool:
    role = _norm(el.role)
    return any(token in role for token in ("textfield", "textarea", "combo", "popup", "date"))


def _is_stray_document_button(el: Element) -> bool:
    """Toolbar / New-panel / follow-up buttons that must never be used as pickers."""
    blob = _norm(f"{el.title} {el.description} {el.value}")
    if "address" in blob or "anschrift" in blob:
        return False
    if "list of all products" in blob or "liste aller produkte" in blob:
        return False
    if "list of all contacts" in blob or "liste der kontakte" in blob:
        return False
    if blob.strip() in {"delivery", "lieferschein", "invoice", "rechnung", "credit", "gutschrift", "order", "auftrag", "product", "produkt", "contact", "kontakt"}:
        return True
    needles = (
        "delivery note",
        "lieferschein",
        "new delivery",
        "neuer lieferschein",
        "create a new delivery",
        "create a new invoice",
        "create a new order",
        "create a new product",
        "create a new contact",
        "new invoice",
        "neue rechnung",
        "new credit",
        "neue gutschrift",
        "credit note",
        "gutschrift",
    )
    return any(tok in blob for tok in needles)


def _looks_like_date(value: str) -> bool:
    text = _norm(value)
    if not text:
        return False
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    has_month = any(m in text for m in months)
    digits = sum(ch.isdigit() for ch in text)
    return has_month and digits >= 3


class MacOSAXDriver:
    def __init__(self) -> None:
        self._app = None
        self._pid: int | None = None

    def attach(self) -> None:
        from ApplicationServices import AXIsProcessTrusted, AXUIElementCreateApplication
        from Cocoa import NSRunningApplication

        pid = _find_pid()
        if pid is None:
            subprocess.Popen(["open", "-a", APP_PATH])
            for _ in range(40):
                time.sleep(0.5)
                pid = _find_pid()
                if pid is not None:
                    break
        if pid is None:
            raise ControlNotFound("Fakturama is not running and could not be launched.")
        self._pid = pid
        self._app = AXUIElementCreateApplication(pid)
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app:
            app.unhide()
            app.activateWithOptions_(_ACTIVATE_ALL_AND_FRONT)
        time.sleep(0.4)
        if not AXIsProcessTrusted():
            raise ManualReviewRequired(ACCESSIBILITY_HELP)
        self.ensure_visible()

    def ensure_visible(self, timeout: float = 12.0) -> None:
        """Bring Fakturama onto this Space and wait until a real window is on-screen.

        Off-Space windows still have (0,0,display) bounds, so a region screenshot
        of those coordinates captures the current desktop wallpaper — which is
        why step 1.3 reported an empty Order editor.
        """
        self._nudge_front()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if pick_fakturama_bounds(_copy_window_dicts(on_screen_only=True)):
                self._raise_ax_windows()
                return
            self._nudge_front()
            time.sleep(0.4)
        raise ManualReviewRequired(WINDOW_NOT_VISIBLE_HELP)

    def _nudge_front(self) -> None:
        from Cocoa import NSRunningApplication

        if self._pid:
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self._pid)
            if app:
                app.unhide()
                app.activateWithOptions_(_ACTIVATE_ALL_AND_FRONT)
        subprocess.run(["open", "-a", APP_PATH], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        script = """
        tell application "System Events"
          try
            set frontmost of process "Fakturama" to true
          end try
          try
            set frontmost of process "Fakturama2" to true
          end try
          try
            click UI element "Fakturama" of list 1 of process "Dock"
          end try
        end tell
        """
        subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        self._raise_ax_windows()

    def _raise_ax_windows(self) -> None:
        try:
            from ApplicationServices import (
                AXUIElementPerformAction,
                AXUIElementSetAttributeValue,
                kAXRaiseAction,
            )
        except Exception:
            return
        windows = self._attr(self._app, "AXWindows") or []
        for window in windows:
            try:
                AXUIElementPerformAction(window, kAXRaiseAction)
                AXUIElementSetAttributeValue(window, "AXMain", True)
                AXUIElementSetAttributeValue(window, "AXFocused", True)
            except Exception:
                continue

    def dump_tree(self, path: Path | None = None) -> str:
        lines: list[str] = []
        for i, root in enumerate(self._roots()):
            lines.append(f"# window[{i}]")
            self._walk(root, lines, 0, max_depth=20)
        text = "\n".join(lines)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return text

    def screenshot(self, path: Path) -> Path:
        """Capture the on-screen Fakturama window by screen region.

        `screencapture -l <windowId>` fails on this app (sharing disabled) with
        'could not create image from window'. Region capture does not.
        Off-Space bounds are ignored — they photograph the wallpaper.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        bounds = self.window_bounds()
        if bounds:
            x, y, w, h = bounds
            if w >= 200 and h >= 200:
                region = f"{int(x)},{int(y)},{int(w)},{int(h)}"
                subprocess.run(
                    ["screencapture", "-R", region, "-x", str(path)],
                    check=False,
                    stderr=subprocess.DEVNULL,
                )
        if not path.exists() or path.stat().st_size < 1000:
            # Diagnostic only: full display, never treated as the Fakturama window.
            subprocess.run(["screencapture", "-x", str(path)], check=False, stderr=subprocess.DEVNULL)
        return path

    def window_bounds(self) -> tuple[float, float, float, float] | None:
        return pick_fakturama_bounds(_copy_window_dicts(on_screen_only=True))

    def find(self, locator: Locator, timeout: float = 8.0) -> Element:
        deadline = time.time() + timeout
        last: list[Element] = []
        while time.time() < deadline:
            last = self.find_all(locator, timeout=0.0)
            if last:
                return self._pick(last, locator)
            time.sleep(0.25)
        raise ControlNotFound(f"Control not found: {locator}")

    def find_all(self, locator: Locator, timeout: float = 2.0) -> list[Element]:
        deadline = time.time() + timeout if timeout else time.time()
        matches: list[Element] = []
        while True:
            matches = []
            for root in self._roots():
                self._collect(root, locator, matches, 0)
            if matches or time.time() >= deadline:
                return matches
            time.sleep(0.2)

    def click_toolbar_item(self, labels: tuple[str, ...], timeout: float = 5.0) -> Element:
        """Click a labeled tool-item in the top chrome, not a list/editor occurrence."""
        bounds = self.window_bounds()
        top_limit = (bounds[1] + 150) if bounds else 200.0
        left = bounds[0] if bounds else 0.0
        right = (bounds[0] + bounds[2]) if bounds else 4000.0
        deadline = time.time() + timeout
        exact = {_norm(v) for v in labels if v}
        last: list[Element] = []
        while time.time() < deadline:
            last = []
            for root in self._roots():
                self._collect(root, Locator(contains=labels), last, 0)
            chrome = [
                el
                for el in last
                if el.y <= top_limit
                and el.h <= 90
                and el.w <= 220
                and left - 8 <= el.cx <= right + 8
            ]
            ranked = sorted(
                chrome,
                key=lambda el: (
                    0
                    if _norm(el.title) in exact or _norm(el.description) in exact
                    else 1,
                    el.y,
                    el.x,
                ),
            )
            if ranked:
                self.click(ranked[0], allow_toolbar=True)
                return ranked[0]
            time.sleep(0.25)
        raise ControlNotFound(f"Toolbar item not found: {labels}")

    def editor_bounds(self) -> tuple[float, float, float, float] | None:
        """Content box of the active document/contact editor (below the CTab strip).

        New Order, New Debtor, New Product, etc. all use the upper CTabFolder.
        The lower Documents/Debtors list is excluded by y-position.
        """
        groups: list[Element] = []
        for root in self._roots():
            self._collect(root, Locator(role="AXTabGroup"), groups, 0)
        upper = [g for g in groups if g.w >= 400 and g.h >= 200 and g.y < 500]
        if not upper:
            upper = [g for g in groups if g.w >= 400 and g.h >= 200]
        if not upper:
            return None
        el = max(upper, key=lambda g: g.w * g.h)
        tab_strip = 26.0
        return (el.x, el.y + tab_strip, el.w, max(el.h - tab_strip, 40.0))

    def _toolbar_band_bottom(self) -> float:
        """Y below the top toolbar (Order/Invoice/Delivery/Product). Picker clicks must be lower."""
        bounds = self.window_bounds()
        top = bounds[1] if bounds else 0.0
        return top + 128.0

    def element_at(self, x: float, y: float) -> Element | None:
        try:
            from ApplicationServices import AXUIElementCopyElementAtPosition
        except Exception:
            return None
        result = AXUIElementCopyElementAtPosition(self._app, float(x), float(y), None)
        handle = result[1] if isinstance(result, tuple) else result
        if handle is None:
            return None
        try:
            return self._element(handle)
        except Exception:
            return None

    def hit_test_find(self, labels: tuple[str, ...], *, rect: tuple[float, float, float, float] | None = None, step: float = 18.0) -> Element:
        box = rect or self.editor_bounds() or self.window_bounds()
        if not box:
            raise ControlNotFound(f"No editor rect for hit-test: {labels}")
        x0, y0, w, h = box
        exact = {_norm(v) for v in labels if v}
        found: list[Element] = []
        seen: set[tuple] = set()
        y = y0 + 10
        while y < y0 + h:
            x = x0 + 10
            while x < x0 + w:
                el = self.element_at(x, y)
                if el is not None:
                    key = (round(el.x), round(el.y), el.role, el.title, el.value[:40])
                    if key not in seen:
                        seen.add(key)
                        blob = _norm(" ".join([el.title, el.description, el.value, el.role]))
                        # Skip toolbar icons (Delivery/Invoice/Order) only — not Date/No./Cust.Ref.
                        role = _norm(el.role)
                        toolbar_icon = (
                            el.y < self._toolbar_band_bottom()
                            and el.w <= 56
                            and el.h <= 56
                            and ("button" in role or "image" in role or not (el.title or "").strip())
                        )
                        if toolbar_icon and not any(tok in blob for tok in exact if len(tok) >= 4):
                            continue
                        if any(_trunc_match(token, blob) for token in exact if len(token) >= 3):
                            found.append(el)
                x += step
            y += step
        if not found:
            raise ControlNotFound(f"Hit-test did not find {labels}")
        if any("address" in tok or "anschrift" in tok for tok in exact):
            named = [
                e
                for e in found
                if "address" in _norm(f"{e.title} {e.description}")
                or "anschrift" in _norm(f"{e.title} {e.description}")
            ]
            if named:
                found = named
        exact_hits = [e for e in found if _norm(e.title) in exact or _norm(e.value) in exact]
        pool = exact_hits or [e for e in found if e.w * e.h < 8000] or found
        pool.sort(key=lambda e: (e.w * e.h, e.y, e.x))
        return pool[0]

    def hit_test_field(self, labels: tuple[str, ...], *, step: float = 18.0) -> Element:
        """SWT/Nebula editor widgets are often missing from AXChildren; hit-test them."""
        box = self.editor_bounds()
        header = None
        header_names = {"date", "datum", "no.", "nr.", "cust.ref.", "kundenreferenz"}
        if box and any(_norm(v) in header_names for v in labels):
            header = (box[0], box[1], box[2], min(box[3], 130.0))
        try:
            label = self.hit_test_find(labels, rect=header or box, step=step)
        except ControlNotFound:
            if any(_norm(v) in {"date", "datum"} for v in labels) and box:
                return self._date_field_near_number(header or box, step)
            raise
        if _is_editable(label) or _looks_like_date(label.value):
            return label
        for dx in (20, 36, 52, 72, 96, 120, 150):
            neighbor = self.element_at(label.x + label.w + dx, label.cy)
            if neighbor is None:
                continue
            if (round(neighbor.x), round(neighbor.y)) == (round(label.x), round(label.y)):
                continue
            if _is_editable(neighbor) or _looks_like_date(neighbor.value) or neighbor.w >= 40 or neighbor.value:
                return neighbor
        self.click_xy_in_window(label.x + label.w + 40, label.cy)
        return Element(handle=None, title=labels[0], role="hit-test")

    def _date_field_near_number(self, rect: tuple[float, float, float, float], step: float) -> Element:
        """Date sits to the right of No. in the Order/Invoice header."""
        no = self.hit_test_find(("No.", "Nr."), rect=rect, step=step)
        for dx in (70, 100, 130, 160, 200, 240):
            el = self.element_at(no.x + no.w + dx, no.cy)
            if el is None:
                continue
            if (round(el.x), round(el.y)) == (round(no.x), round(no.y)):
                continue
            if _is_editable(el) or _looks_like_date(el.value) or el.w >= 70:
                return el
        raise ControlNotFound("Date field not found next to No.")

    def hit_test_fields_after(self, labels: tuple[str, ...], count: int = 1) -> list[Element]:
        """Fields in a row to the right of a label (First Name Last Name, ZIP - City)."""
        label = self.hit_test_find(labels)
        fields: list[Element] = []
        x = label.x + max(label.w, 8) + 12
        y = label.cy
        guard = 0
        while len(fields) < count and x < label.x + 520 and guard < 24:
            guard += 1
            el = self.element_at(x, y)
            if el is None:
                x += 16
                continue
            same = any(round(el.x) == round(f.x) and round(el.y) == round(f.y) for f in fields)
            is_label = (round(el.x), round(el.y)) == (round(label.x), round(label.y))
            if not is_label and not same and ( _is_editable(el) or el.w >= 28):
                fields.append(el)
                x = el.x + el.w + 10
            else:
                x += 16
        if len(fields) < count:
            raise ControlNotFound(f"Only found {len(fields)} fields after {labels}")
        return fields

    def hit_test_street_field(self) -> Element:
        """Street is the 2nd left-column box under Main address (below additional name).

        The Street *label* is often a painted SWT string with an empty AX name, so
        we locate the text field by neighbors: additional name, Address specification,
        E-Mail (same row), or the left-column field stack under the name row.
        """
        box = self.editor_bounds()
        if not box:
            raise ControlNotFound("No editor bounds for Street.")
        for dy in (16, 20, 24, 28):
            try:
                return self.hit_test_field_below(("additional name", "Namenszusatz"), dy=dy)
            except ControlNotFound:
                pass
        try:
            spec = self.hit_test_field(("Address specification", "Adresszusatz"), step=8)
            for dy in (16, 20, 24, 28):
                above = self.element_at(spec.cx, spec.y - dy)
                if above and (round(above.x), round(above.y)) != (round(spec.x), round(spec.y)):
                    if above.h <= 36 and above.w >= 70:
                        return above
        except ControlNotFound:
            pass
        try:
            email = self.hit_test_field(("E-Mail",), step=8)
            x = email.x - 24
            while x > box[0] + 40:
                el = self.element_at(x, email.cy)
                if el is None:
                    x -= 20
                    continue
                if (round(el.x), round(el.y)) == (round(email.x), round(email.y)):
                    x -= 20
                    continue
                if el.h <= 36 and el.w >= 70:
                    return el
                x = el.x - 12
        except ControlNotFound:
            pass
        try:
            names = self.hit_test_fields_after(("First Name Last Name", "Vorname Nachname"), count=2)
            # Skip Addresses / Miscellaneous / Notice tabs and the Main address header.
            y_min = max(n.y + n.h for n in names) + 72
            x_left = min(n.x for n in names) - 40
        except ControlNotFound:
            y_min = box[1] + 160
            x_left = box[0]
        left = (
            max(box[0], x_left),
            y_min,
            min(box[2] * 0.48, 400),
            max(box[3] - (y_min - box[1]), 80),
        )
        rows: dict[int, list[Element]] = {}
        seen: set[tuple[int, int]] = set()
        for el in self.hit_test_elements(left, step=8):
            if el.h < 16 or el.h > 34 or el.w < 70 or el.w > 360:
                continue
            role = _norm(el.role)
            if any(tok in role for tok in ("button", "tab", "checkbox", "radio", "static", "heading", "combo", "popup")):
                continue
            key = (int(round(el.x)), int(round(el.y)))
            if key in seen:
                continue
            seen.add(key)
            rows.setdefault(int(round(el.y / 4) * 4), []).append(el)
        stacked = [sorted(group, key=lambda e: e.x)[0] for _, group in sorted(rows.items()) if len(group) == 1]
        if len(stacked) >= 2:
            return stacked[1]
        if stacked:
            return stacked[0]
        raise ControlNotFound("Street field not found in Main address left column.")

    def hit_test_zip_city_fields(self) -> list[Element]:
        """ZIP - City is the first left-column row with two adjacent boxes."""
        try:
            return self.hit_test_fields_after(("ZIP - City", "PLZ - Ort"), count=2)
        except ControlNotFound:
            pass
        box = self.editor_bounds()
        if not box:
            raise ControlNotFound("No editor bounds for ZIP - City.")
        try:
            names = self.hit_test_fields_after(("First Name Last Name", "Vorname Nachname"), count=2)
            y_min = max(n.y + n.h for n in names) + 72
            x_left = min(n.x for n in names) - 40
        except ControlNotFound:
            y_min = box[1] + 160
            x_left = box[0]
        left = (
            max(box[0], x_left),
            y_min,
            min(box[2] * 0.55, 460),
            max(box[3] - (y_min - box[1]), 80),
        )
        rows: dict[int, list[Element]] = {}
        seen: set[tuple[int, int]] = set()
        for el in self.hit_test_elements(left, step=8):
            if el.h < 16 or el.h > 34 or el.w < 36 or el.w > 280:
                continue
            role = _norm(el.role)
            if any(tok in role for tok in ("button", "tab", "checkbox", "radio", "static", "heading")):
                continue
            key = (int(round(el.x)), int(round(el.y)))
            if key in seen:
                continue
            seen.add(key)
            rows.setdefault(int(round(el.y / 4) * 4), []).append(el)
        for _, group in sorted(rows.items()):
            group.sort(key=lambda e: e.x)
            if len(group) >= 2:
                return group[:2]
        raise ControlNotFound("ZIP - City fields not found in Main address left column.")

    def hit_test_field_right_of(self, origin: Element, *, min_gap: float = 24.0) -> Element:
        x = origin.x + origin.w + min_gap
        el = self.element_at(x, origin.cy)
        if el and (round(el.x), round(el.y)) != (round(origin.x), round(origin.y)):
            if el.h <= 40 and el.w >= 40:
                return el
        raise ControlNotFound("No field to the right of origin.")

    def hit_test_by_value(self, text: str) -> Element:
        box = self.editor_bounds()
        if not box:
            raise ControlNotFound("No editor bounds for value search.")
        needle = _norm(text)
        if not needle:
            raise ControlNotFound("Empty value search.")
        for el in self.hit_test_elements(box, step=10):
            if needle in _norm(el.value):
                return el
        raise ControlNotFound(f"No field with value {text!r}")

    def hit_test_address_type_combo(self) -> Element:
        """Debtor 'address type' combo sits under Country — not an Invoice address tab."""
        try:
            return self.hit_test_field(("address type", "Adresstyp"), step=8)
        except ControlNotFound:
            pass
        origin = None
        for value in ("United Kingdom", "Germany", "Deutschland", "United States"):
            try:
                origin = self.hit_test_by_value(value)
                break
            except ControlNotFound:
                continue
        if origin is None:
            try:
                origin = self.hit_test_field(("Country", "Land"), step=8)
            except ControlNotFound:
                origin = None
        if origin is None:
            raise ControlNotFound("address type combo not found under Country.")
        for dy in (18, 22, 28, 34):
            el = self.element_at(origin.cx, origin.y + origin.h + dy)
            if el and (round(el.x), round(el.y)) != (round(origin.x), round(origin.y)):
                if el.h <= 36 and el.w >= 70:
                    return el
        raise ControlNotFound("No combo below Country for address type.")

    def choose_combo(self, field: Element, option: str) -> None:
        """Open an SWT combo and pick one item by name (dropdown list or type-ahead)."""
        self.pick_combo_items(field, [option])

    def pick_combo_items(self, field: Element, items: list[str]) -> None:
        """Open a combo once and click listed items. Extra items are skipped if the list closed."""
        if not items:
            return
        self.click(field)
        time.sleep(0.4)
        first = items[0]
        try:
            item = self.hit_test_find((first,), rect=self.window_bounds(), step=8)
            if item.h > 40 or item.w * item.h >= 12000:
                raise ControlNotFound("hit was not a dropdown row")
            self.click(item)
            time.sleep(0.25)
        except ControlNotFound:
            self.hotkey("cmd", "a")
            self.type_text(first)
            self.hotkey("return")
            time.sleep(0.2)
            return
        for name in items[1:]:
            try:
                item = self.hit_test_find((name,), rect=self.window_bounds(), step=8)
                if item.h <= 40 and item.w * item.h < 12000:
                    self.click(item)
                    time.sleep(0.2)
            except ControlNotFound:
                break
        try:
            self.hotkey("escape")
        except Exception:
            pass

    def dump_hit_test(self, path: Path) -> None:
        box = self.editor_bounds() or self.window_bounds()
        lines = [f"# editor_bounds {box}"]
        if box:
            for el in self.hit_test_elements(box, step=12):
                lines.append(
                    f"{el.role:22} {el.x:7.0f},{el.y:7.0f} {el.w:6.0f}x{el.h:<5.0f} "
                    f"title={el.title!r} desc={el.description!r} value={el.value[:60]!r}"
                )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")

    def hit_test_field_below(self, labels: tuple[str, ...], *, dy: float = 22.0) -> Element:
        """Next stacked field in the same column (E-Mail → Telephone)."""
        upper = self.hit_test_field(labels)
        el = self.element_at(upper.cx, upper.y + upper.h + dy)
        if el is None or (round(el.x), round(el.y)) == (round(upper.x), round(upper.y)):
            el = self.element_at(upper.x + min(upper.w, 80), upper.y + upper.h + dy)
        if el is None:
            raise ControlNotFound(f"No field below {labels}")
        return el

    def hit_test_elements(self, rect: tuple[float, float, float, float], *, step: float = 12.0) -> list[Element]:
        x0, y0, w, h = rect
        seen: set[tuple] = set()
        out: list[Element] = []
        y = y0 + 6
        while y < y0 + h:
            x = x0 + 6
            while x < x0 + w:
                el = self.element_at(x, y)
                if el is not None:
                    key = (round(el.x), round(el.y), round(el.w), round(el.h), el.role, el.title)
                    if key not in seen:
                        seen.add(key)
                        out.append(el)
                x += step
            y += step
        return out

    def window_titles(self) -> list[str]:
        titles = []
        for window in self._attr(self._app, "AXWindows") or []:
            titles.append(str(self._attr(window, "AXTitle") or ""))
        return titles

    def click_address_list_icon(self) -> None:
        """Click only the contact-list tooltip left of Invoice address. No coordinate spray."""
        tooltip = (
            "Pick an address from the list of all contacts",
            "Eine Adresse aus der Liste der Kontakte auswählen",
            "list of all contacts",
            "Liste der Kontakte",
        )
        try:
            self.activate_tab(("*New Order", "New Order", "*Neuer Auftrag", "Neuer Auftrag"))
            time.sleep(0.35)
        except ControlNotFound:
            pass
        invoice = self.hit_test_find(("Invoice address", "Rechnungsanschrift"))
        blob = _norm(f"{invoice.title} {invoice.description}")
        if "address" not in blob and "anschrift" not in blob:
            raise ControlNotFound("Invoice address label not in the Order editor.")
        if invoice.y < self._toolbar_band_bottom():
            raise ControlNotFound("Invoice address resolved to the toolbar.")
        rect = (max(invoice.x - 70, 0), invoice.y, 90, 150)
        el = self.hit_test_find(tooltip, rect=rect, step=6)
        if _is_stray_document_button(el) or el.y < self._toolbar_band_bottom():
            raise ControlNotFound("Address list icon matched a document-create button.")
        before_titles = self.window_titles()
        before_n = len(self._attr(self._app, "AXWindows") or [])
        self.click(el)
        time.sleep(0.7)
        if self.select_address_dialog_visible(before_titles, before_n):
            return
        raise ControlNotFound("Address list icon click did not open Select the address.")

    def click_product_list_icon(self) -> None:
        """Click only the product-list tooltip left of Items. No coordinate spray."""
        tooltip = (
            "Pick an item from the list of all products",
            "Einen Artikel aus der Liste aller Produkte auswählen",
            "list of all products",
            "Liste aller Produkte",
        )
        try:
            self.activate_tab(("*New Order", "New Order", "*Neuer Auftrag", "Neuer Auftrag"))
            time.sleep(0.35)
        except ControlNotFound:
            pass
        self.close_stray_document_tabs()
        invoice = self.hit_test_find(("Invoice address", "Rechnungsanschrift"))
        items_rect = (invoice.x - 24, invoice.y, 940, 560)
        items = self.hit_test_find(("Items", "Artikel"), rect=items_rect, step=10)
        rect = (max(items.x - 70, invoice.x - 40), items.y, 90, 140)
        el = self.hit_test_find(tooltip, rect=rect, step=6)
        blob = _norm(f"{el.title} {el.description} {el.value}")
        if _is_stray_document_button(el) or "quantity" in blob or "default name" in blob:
            raise ControlNotFound("Product list icon matched a document-create or green-plus button.")
        if el.y < self._toolbar_band_bottom():
            raise ControlNotFound("Product list icon resolved to the toolbar.")
        before_titles = self.window_titles()
        before_n = len(self._attr(self._app, "AXWindows") or [])
        self.click(el)
        time.sleep(0.7)
        if self.select_product_dialog_visible(before_titles, before_n):
            return
        raise ControlNotFound("Product list icon click did not open Select a product.")

    def close_stray_document_tabs(self) -> None:
        """Close Delivery/New document tabs. Never Cmd+W the Order editor."""
        for _ in range(40):
            on_delivery = False
            try:
                el = self.hit_test_find(("Delivery Note", "Lieferschein"))
                blob = _norm(f"{el.title} {el.description} {el.value}")
                if el.y >= self._toolbar_band_bottom() and (
                    "delivery note" in blob or "lieferschein" in blob
                ):
                    on_delivery = True
            except ControlNotFound:
                pass
            if not on_delivery:
                break
            self.hotkey("cmd", "w")
            time.sleep(0.22)
            try:
                no = self.find(Locator(role="AXButton", title=("No", "Nein")), timeout=0.3)
                self.click(no)
            except ControlNotFound:
                pass
        keep = ("order", "auftrag", "fakturama")
        for _ in range(40):
            tabs: list[Element] = []
            for root in self._roots():
                self._collect(root, Locator(role="AXRadioButton"), tabs, 0)
            upper = [t for t in tabs if t.y < 140 and t.h <= 40]
            stray = []
            for t in upper:
                title = _norm(t.title)
                if any(k in title for k in keep):
                    continue
                if (not title) or title.startswith("new") or "delivery" in title or "lieferschein" in title:
                    stray.append(t)
            if not stray:
                return
            tab = max(stray, key=lambda t: t.x)
            self.click_xy_in_window(tab.x + max(tab.w - 8, 6), tab.cy)
            time.sleep(0.2)
            try:
                no = self.find(Locator(role="AXButton", title=("No", "Nein")), timeout=0.25)
                self.click(no)
            except ControlNotFound:
                pass

    def select_product_dialog_visible(self, before_titles: list[str] | None = None, before_n: int = 0) -> bool:
        titles = self.window_titles()
        blob = " ".join(titles).casefold()
        if "select a product" in blob or "artikel auswählen" in blob or "artikel ausw" in blob:
            return True
        if before_titles:
            extra = " ".join(set(titles) - set(before_titles)).casefold()
            if "product" in extra or "artikel" in extra:
                return True
        windows = list(self._attr(self._app, "AXWindows") or [])
        if before_n and len(windows) > before_n:
            extra_titles = " ".join(titles).casefold()
            if "product" in extra_titles or "artikel" in extra_titles or "select" in extra_titles:
                return True
        return False

    def _press_point(self, x: float, y: float) -> None:
        if y < self._toolbar_band_bottom():
            return
        el = self.element_at(x, y)
        if el is None:
            return
        if _is_stray_document_button(el):
            return
        if el.y < self._toolbar_band_bottom():
            return
        blob = _norm(f"{el.title} {el.description} {el.value}")
        if el.w <= 56 and el.h <= 56 and "list of all" not in blob:
            return
        if el.handle is not None and el.w <= 56 and el.h <= 56:
            self.click(el)
            return
        self.click_xy_in_window(x, y)

    def dialog_bounds(self, title_parts: tuple[str, ...]) -> tuple[float, float, float, float] | None:
        for window in self._attr(self._app, "AXWindows") or []:
            title = str(self._attr(window, "AXTitle") or "")
            if any(_norm(part) in _norm(title) for part in title_parts if part):
                pos = self._point(window)
                size = self._size(window)
                if size[0] >= 200 and size[1] >= 120:
                    return pos[0], pos[1], size[0], size[1]
        return None

    def click_first_dialog_row(self, title_parts: tuple[str, ...], tokens: tuple[str, ...] = ()) -> None:
        """Click the first data row in a selector dialog (below Search + column headers).

        After a search, the filter field still contains the query (e.g. Nordlicht GmbH).
        Never click that field — always the first table row under the headers.
        """
        box = self.dialog_bounds(title_parts)
        if not box:
            raise ControlNotFound("Selector dialog has no bounds.")
        x0, y0, w, h = box
        search_bottom = y0 + 56
        header_band = self.hit_test_elements((x0, y0, w, min(h, 110)), step=8)
        for el in header_band:
            blob = _norm(f"{el.title} {el.value} {el.description} {el.role}")
            if "textfield" in blob or "search" in blob or "suchen" in blob:
                search_bottom = max(search_bottom, el.y + el.h)
        # Column headers sit directly under Search.
        row_y = search_bottom + 30
        row_x = x0 + min(130.0, w * 0.22)
        needles = tuple(_norm(t) for t in tokens if t and len(t) >= 3)
        body = (x0, search_bottom + 18, w, min(max(h - (search_bottom - y0) - 70, 36), 220))
        for el in self.hit_test_elements(body, step=10):
            if el.h > 40 or el.y < search_bottom + 12:
                continue
            if "textfield" in _norm(el.role):
                continue
            blob = _norm(" ".join([el.title, el.value, el.description]))
            if needles and any(tok in blob for tok in needles):
                self.double_click_xy(el.cx, max(el.cy, row_y))
                return
        self.double_click_xy(row_x, row_y)

    def click_first_address_row(self, tokens: tuple[str, ...] = ()) -> None:
        """Click the first data row in Select the address (below Search + column headers)."""
        self.click_first_dialog_row(
            ("Select the address", "Adresse auswählen", "Adresse ausw"),
            tokens,
        )

    def fill_item_qty_discount(self, qty: str, discount: str) -> None:
        """Type Qty and Discount on the current Items row (NatTable; relative to headers)."""
        items = self.hit_test_find(("Items", "Artikel"))
        header_rect = (items.x, items.y, 980, 100)
        qty_h = self.hit_test_find(("Qty.", "Menge"), rect=header_rect, step=10)
        disc_h = None
        try:
            disc_h = self.hit_test_find(("Discount", "Rabatt"), rect=header_rect, step=10)
        except ControlNotFound:
            pass
        row_y = qty_h.y + qty_h.h + 16
        for dy in range(12, 130, 18):
            el = self.element_at(qty_h.cx, qty_h.y + qty_h.h + dy)
            if el and 8 <= el.h <= 32 and el.y > qty_h.y + 4:
                row_y = el.cy
        self.click_xy_in_window(qty_h.cx, row_y)
        time.sleep(0.12)
        self.hotkey("cmd", "a")
        self.type_text(str(qty))
        self.hotkey("tab")
        if disc_h is not None:
            self.click_xy_in_window(disc_h.cx, row_y)
            time.sleep(0.12)
            self.hotkey("cmd", "a")
            self.type_text(str(discount))
            self.hotkey("tab")

    def click_follow_up_invoice(self) -> None:
        """Invoice in Create a follow-up document — never toolbar Invoice or Delivery."""
        follow = self.hit_test_find(("Create a follow-up document", "Folgedokument erzeugen"))
        rect = (follow.x, follow.y - 12, max(follow.w + 320, 400), 64)
        try:
            inv = self.hit_test_find(("Invoice", "Rechnung"), rect=rect, step=8)
            blob = _norm(f"{inv.title} {inv.description} {inv.value}")
            if inv.y > 100 and "delivery" not in blob and "lieferschein" not in blob:
                self.click(inv)
                return
        except ControlNotFound:
            pass
        for dx in (24, 56, 88, 120, 160, 200):
            el = self.element_at(follow.x + dx, follow.cy)
            if el is None:
                continue
            blob = _norm(f"{el.title} {el.description} {el.value}")
            if ("invoice" in blob or "rechnung" in blob) and "delivery" not in blob and "lieferschein" not in blob:
                if el.y > 100:
                    self.click(el)
                    return
        raise ControlNotFound("Follow-up Invoice control not found (refusing Delivery).")

    def double_click_xy(self, x: float, y: float) -> None:
        self.click_xy_in_window(x, y)
        time.sleep(0.08)
        self.click_xy_in_window(x, y)
        time.sleep(0.2)

    def select_address_dialog_visible(self, before_titles: list[str] | None = None, before_n: int = 0) -> bool:
        titles = self.window_titles()
        blob = " ".join(titles).casefold()
        if "select the address" in blob or "adresse auswählen" in blob or "adresse ausw" in blob:
            return True
        windows = list(self._attr(self._app, "AXWindows") or [])
        if before_n and len(windows) > before_n:
            return True
        if before_titles:
            if set(titles) - set(before_titles):
                extra = " ".join(set(titles) - set(before_titles)).casefold()
                if "select" in extra or "adresse" in extra:
                    return True
        return False

    def click(self, element: Element, *, allow_toolbar: bool = False) -> None:
        if not allow_toolbar:
            if _is_stray_document_button(element):
                raise ControlNotFound("Refusing toolbar/follow-up document button.")
            blob = _norm(f"{element.title} {element.description} {element.value}")
            if (
                element.y < self._toolbar_band_bottom()
                and element.w <= 64
                and element.h <= 64
                and "list of all" not in blob
            ):
                raise ControlNotFound("Refusing top-toolbar icon.")
        if not self._press(element.handle):
            self.click_xy_in_window(element.cx, element.cy)
        time.sleep(0.25)

    def click_xy_in_window(self, x: float, y: float) -> None:
        """Click an absolute desktop point that was computed from the current window."""
        from Quartz import (
            CGEventCreateMouseEvent,
            CGEventPost,
            kCGEventLeftMouseDown,
            kCGEventLeftMouseUp,
            kCGHIDEventTap,
            kCGMouseButtonLeft,
        )

        for etype in (kCGEventLeftMouseDown, kCGEventLeftMouseUp):
            event = CGEventCreateMouseEvent(None, etype, (x, y), kCGMouseButtonLeft)
            CGEventPost(kCGHIDEventTap, event)
        time.sleep(0.2)

    def set_value(self, element: Element, value: str) -> None:
        from ApplicationServices import AXUIElementSetAttributeValue, kAXValueAttribute
        from Foundation import NSString

        err = AXUIElementSetAttributeValue(element.handle, kAXValueAttribute, NSString.stringWithString_(value))
        if err not in (0, None):
            self.click(element)
            self.hotkey("cmd", "a")
            self._paste(value)
        time.sleep(0.15)

    def get_value(self, element: Element) -> str:
        return self._attr(element.handle, "AXValue") or element.value or ""

    def press_menu(self, path: list[tuple[str, ...]]) -> None:
        try:
            self._press_menu_ax(path)
            return
        except ControlNotFound:
            pass
        self._press_menu_osascript(path)

    def _press_menu_ax(self, path: list[tuple[str, ...]]) -> None:
        bar = self._attr(self._app, "AXMenuBar")
        if not bar:
            raise ControlNotFound("AXMenuBar not available.")
        current = bar
        for step in path:
            item = self._child_matching(current, step)
            if item is None:
                raise ControlNotFound(f"Menu item not found: {step}")
            self._press(item)
            time.sleep(0.35)
            current = item
            menu = self._attr(item, "AXChildren")
            if menu:
                if isinstance(menu, (list, tuple)) and menu:
                    current = menu[0] if self._attr(menu[0], "AXRole") == "AXMenu" else item

    def _press_menu_osascript(self, path: list[tuple[str, ...]]) -> None:
        """System Events menu click — works when Terminal has Accessibility."""
        if len(path) < 2:
            raise ControlNotFound(f"Menu path too short: {path}")
        last_error = ""
        templates = (
            'click menu item "{item}" of menu "{top}" of menu bar 1',
            'click menu bar item "{top}" of menu bar 1\n'
            "                    delay 0.35\n"
            '                    click menu item "{item}" of menu 1 of menu bar item "{top}" of menu bar 1',
        )
        for process in PROCESS_NAMES:
            for top in path[0]:
                for item in path[1]:
                    for click in templates:
                        script = f'''
                tell application "System Events"
                  tell process "{process}"
                    set frontmost to true
                    delay 0.3
                    {click}
                  end tell
                end tell
                '''
                        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
                        if proc.returncode == 0:
                            time.sleep(0.5)
                            return
                        last_error = (proc.stderr or proc.stdout or "").strip()
        raise ControlNotFound(f"Could not click menu {path}: {last_error}")

    def type_text(self, text: str) -> None:
        self._paste(text)

    def hotkey(self, *keys: str) -> None:
        mapping = {
            "cmd": 0x37,
            "command": 0x37,
            "shift": 0x38,
            "alt": 0x3A,
            "option": 0x3A,
            "ctrl": 0x3B,
            "a": 0x00,
            "c": 0x08,
            "v": 0x09,
            "s": 0x01,
            "w": 0x0D,
            "return": 0x24,
            "enter": 0x24,
            "escape": 0x35,
            "tab": 0x30,
            "down": 0x7D,
            "up": 0x7E,
        }
        from Quartz import (
            CGEventCreateKeyboardEvent,
            CGEventPost,
            CGEventSetFlags,
            kCGHIDEventTap,
        )

        flags = 0
        flag_map = {"cmd": 0x100000, "command": 0x100000, "shift": 0x20000, "alt": 0x80000, "option": 0x80000, "ctrl": 0x40000}
        keycodes = []
        for key in keys:
            low = key.lower()
            if low in flag_map:
                flags |= flag_map[low]
            keycodes.append(mapping[low])
        # last non-modifier is the key
        mods = {mapping[k.lower()] for k in keys if k.lower() in flag_map}
        main = [c for c in keycodes if c not in mods][-1]
        event = CGEventCreateKeyboardEvent(None, main, True)
        CGEventSetFlags(event, flags)
        CGEventPost(kCGHIDEventTap, event)
        event = CGEventCreateKeyboardEvent(None, main, False)
        CGEventSetFlags(event, flags)
        CGEventPost(kCGHIDEventTap, event)
        time.sleep(0.15)

    def front_window_title(self) -> str:
        windows = self._attr(self._app, "AXWindows") or []
        if not windows:
            return ""
        return self._attr(windows[0], "AXTitle") or ""

    def activate_tab(self, title_substrings: tuple[str, ...]) -> None:
        """Mouse-click an upper editor tab. AXPress does not switch SWT CTabFolder."""
        tabs: list[Element] = []
        for role in ("AXTab", "AXRadioButton"):
            found = []
            for root in self._roots():
                self._collect(root, Locator(role=role, contains=title_substrings), found, 0)
            tabs = [el for el in found if _any_match(el.title, title_substrings)]
            if tabs:
                break
        if not tabs:
            raise ControlNotFound(f"Tab not found: {title_substrings}")
        upper = [t for t in tabs if t.y < 140 and t.h <= 36]
        pool = upper or tabs
        exact = {_norm(v) for v in title_substrings if v}
        pool.sort(
            key=lambda t: (
                0 if _norm(t.title) in exact else 1,
                0 if _norm(t.title).lstrip("*") in {e.lstrip("*") for e in exact} else 1,
                -len(t.title),
                t.x,
            )
        )
        target = pool[0]
        self.click_xy_in_window(target.cx, target.cy)
        time.sleep(0.45)

    def close_upper_tab(self, title_substrings: tuple[str, ...]) -> None:
        """Click the close gadget on an upper CTab (not File → Close, which hits the wrong editor)."""
        tabs: list[Element] = []
        for root in self._roots():
            self._collect(root, Locator(role="AXRadioButton", contains=title_substrings), tabs, 0)
        upper = [t for t in tabs if t.y < 140 and t.h <= 36 and _any_match(t.title, title_substrings)]
        if not upper:
            return
        tab = max(upper, key=lambda t: (str(t.value).casefold() in {"true", "1", "on"}, t.w))
        self.click_xy_in_window(tab.x + tab.w - 10, tab.cy)
        time.sleep(0.45)

    def close_other_upper_tabs(self, keep: tuple[str, ...]) -> None:
        """Close leftover Payment/Debtor editors so New Order can show Invoice address."""
        keep_l = tuple(k for k in keep if k)
        for _ in range(5):
            tabs: list[Element] = []
            for root in self._roots():
                self._collect(root, Locator(role="AXRadioButton"), tabs, 0)
            seen: set[tuple[int, int]] = set()
            upper: list[Element] = []
            for t in tabs:
                if t.y >= 140 or t.h > 36:
                    continue
                key = (int(round(t.x)), int(round(t.y)))
                if key in seen:
                    continue
                seen.add(key)
                upper.append(t)
            extra = [
                t
                for t in upper
                if t.title
                and not _any_match(t.title, keep_l)
                and _norm(t.title) != "fakturama"
            ]
            # Icon-only selected tab (payment often has no title).
            extra += [
                t
                for t in upper
                if not t.title and str(t.value).casefold() in {"true", "1", "on"}
            ]
            if not extra:
                return
            tab = extra[0]
            self.click_xy_in_window(tab.x + tab.w - 10, tab.cy)
            time.sleep(0.4)

    def wait_idle(self, seconds: float = 0.4) -> None:
        time.sleep(seconds)

    # --- internals ---

    def _root(self):
        roots = self._roots()
        return roots[0] if roots else self._app

    def _roots(self) -> list:
        windows = list(self._attr(self._app, "AXWindows") or [])
        return windows or [self._app]

    def _walk(self, node, lines: list[str], depth: int, max_depth: int) -> None:
        if node is None or depth > max_depth:
            return
        el = self._element(node)
        lines.append(
            f"{'  ' * depth}{el.role} title={el.title!r} desc={el.description!r} value={el.value!r} "
            f"@({el.x:.0f},{el.y:.0f},{el.w:.0f},{el.h:.0f})"
        )
        for child in self._children(node):
            self._walk(child, lines, depth + 1, max_depth)

    def _collect(self, node, locator: Locator, out: list[Element], depth: int) -> None:
        if node is None or depth > 22:
            return
        el = self._element(node)
        if self._matches(el, locator):
            out.append(el)
        for child in self._children(node):
            self._collect(child, locator, out, depth + 1)

    def _matches(self, el: Element, locator: Locator) -> bool:
        if locator.role and _norm(el.role) != _norm(locator.role) and locator.role not in el.role:
            # allow AXButton vs Button
            if _norm(locator.role) not in _norm(el.role):
                return False
        blob = " ".join([el.title, el.description, el.value])
        if locator.title and not _any_match(el.title, locator.title) and not _any_match(blob, locator.title):
            return False
        if locator.description and not _any_match(el.description, locator.description) and not _any_match(blob, locator.description):
            return False
        if locator.value and not _any_match(el.value, locator.value):
            return False
        if locator.contains and not any(_norm(v) in _norm(blob) for v in locator.contains):
            return False
        if locator.exclude_description and _any_match(el.description, locator.exclude_description):
            return False
        return True

    def _pick(self, matches: list[Element], locator: Locator) -> Element:
        if locator.near:
            anchors = []
            for root in self._roots():
                self._collect(root, Locator(contains=(locator.near,)), anchors, 0)
            if anchors:
                ax, ay = anchors[0].cx, anchors[0].cy
                matches = sorted(matches, key=lambda e: (e.cx - ax) ** 2 + (e.cy - ay) ** 2)
        if locator.prefer == "upper":
            matches = sorted(matches, key=lambda e: e.y)
        elif locator.prefer == "lower":
            matches = sorted(matches, key=lambda e: -e.y)
        elif locator.prefer == "left":
            matches = sorted(matches, key=lambda e: e.x)
        elif locator.prefer == "right":
            matches = sorted(matches, key=lambda e: -e.x)
        return matches[0]

    def _element(self, handle) -> Element:
        pos = self._point(handle)
        size = self._size(handle)
        return Element(
            handle=handle,
            role=self._attr(handle, "AXRole") or "",
            title=self._attr(handle, "AXTitle") or "",
            description=self._attr(handle, "AXDescription")
            or self._attr(handle, "AXHelp")
            or self._attr(handle, "AXRoleDescription")
            or "",
            value=str(self._attr(handle, "AXValue") or ""),
            x=pos[0],
            y=pos[1],
            w=size[0],
            h=size[1],
        )

    def _children(self, node) -> list:
        seen: list = []
        ids: set[int] = set()
        for attr in ("AXChildren", "AXVisibleChildren", "AXContents", "AXTabs"):
            for kid in self._attr(node, attr) or []:
                key = id(kid)
                if key in ids:
                    continue
                ids.add(key)
                seen.append(kid)
        return seen

    def _attr(self, node, name: str):
        if node is None:
            return None
        try:
            from ApplicationServices import AXUIElementCopyAttributeValue

            result = AXUIElementCopyAttributeValue(node, name, None)
            if isinstance(result, tuple):
                err, value = result[0], result[1]
                if err not in (0, None):
                    return None
                return value
            return result
        except Exception:
            return None

    def _press(self, handle) -> bool:
        try:
            from ApplicationServices import AXUIElementPerformAction, kAXPressAction

            err = AXUIElementPerformAction(handle, kAXPressAction)
            return err in (0, None)
        except Exception:
            return False

    def _point(self, handle) -> tuple[float, float]:
        return self._decode_geom(self._attr(handle, "AXPosition"), point=True)

    def _size(self, handle) -> tuple[float, float]:
        return self._decode_geom(self._attr(handle, "AXSize"), point=False)

    def _decode_geom(self, value, point: bool) -> tuple[float, float]:
        if value is None:
            return (0.0, 0.0)
        try:
            from ApplicationServices import AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType

            kind = kAXValueCGPointType if point else kAXValueCGSizeType
            # PyObjC requires valuePtr=None and returns (ok, CGPoint/CGSize).
            result = AXValueGetValue(value, kind, None)
            decoded = result[1] if isinstance(result, tuple) else result
            if point:
                return float(getattr(decoded, "x", 0) or 0), float(getattr(decoded, "y", 0) or 0)
            return float(getattr(decoded, "width", 0) or 0), float(getattr(decoded, "height", 0) or 0)
        except Exception:
            pass
        text = str(value)
        if point:
            found = re.search(r"x:(-?\d+(?:\.\d+)?)\s+y:(-?\d+(?:\.\d+)?)", text)
            if found:
                return float(found.group(1)), float(found.group(2))
        else:
            found = re.search(r"w(?:idth)?:(-?\d+(?:\.\d+)?)\s+h(?:eight)?:(-?\d+(?:\.\d+)?)", text)
            if found:
                return float(found.group(1)), float(found.group(2))
        try:
            return float(value.x), float(value.y)  # type: ignore[attr-defined]
        except Exception:
            return (0.0, 0.0)

    def _child_matching(self, node, variants: tuple[str, ...]):
        for child in self._children(node):
            title = self._attr(child, "AXTitle") or self._attr(child, "AXDescription") or ""
            if _any_match(str(title), variants):
                return child
            for grandchild in self._children(child):
                title = self._attr(grandchild, "AXTitle") or ""
                if _any_match(str(title), variants):
                    return grandchild
        return None

    def _paste(self, text: str) -> None:
        from AppKit import NSPasteboard, NSStringPboardType

        board = NSPasteboard.generalPasteboard()
        board.clearContents()
        board.setString_forType_(text, NSStringPboardType)
        self.hotkey("cmd", "v")

    def _ax_window_bounds(self) -> tuple[float, float, float, float] | None:
        windows = self._attr(self._app, "AXWindows") or []
        if not windows:
            return None
        pos = self._point(windows[0])
        size = self._size(windows[0])
        return pos[0], pos[1], size[0], size[1]

    def _window_id(self) -> int | None:
        try:
            from Quartz import (
                CGWindowListCopyWindowInfo,
                kCGNullWindowID,
                kCGWindowListOptionOnScreenOnly,
            )

            infos = CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID)
            for info in infos:
                owner = info.get("kCGWindowOwnerName") or info.get("kCGWindowOwnerName", "")
                if "Fakturama" in str(owner):
                    return int(info.get("kCGWindowNumber") or 0)
        except Exception:
            return None
        return None


def pick_fakturama_bounds(windows: list[dict]) -> tuple[float, float, float, float] | None:
    """Best on-screen Fakturama document window.

    Skips menu-bar strips, 1×1 stubs, Mission Control off-Space windows
    (typically y ≈ 10000), and the display-sized SWT ghost shell that
    photographs as wallpaper.
    """
    candidates: list[tuple[float, float, float, float, float]] = []
    for info in windows:
        owner = str(info.get("owner") or "")
        if "Fakturama" not in owner:
            continue
        if int(info.get("layer") or 0) != 0:
            continue
        w = float(info.get("w") or 0)
        h = float(info.get("h") or 0)
        y = float(info.get("y") or 0)
        x = float(info.get("x") or 0)
        if w < 400 or h < 300 or y > 4000 or y < -80:
            continue
        candidates.append((x, y, w, h, w * h))
    if not candidates:
        return None
    document = [
        c
        for c in candidates
        if not (c[0] <= 20 and c[1] <= 40 and c[2] >= 1600 and c[3] >= 900)
    ]
    pool = document or candidates
    best = max(pool, key=lambda c: c[4])
    return best[0], best[1], best[2], best[3]


def _copy_window_dicts(*, on_screen_only: bool) -> list[dict]:
    try:
        from Quartz import (
            CGWindowListCopyWindowInfo,
            kCGNullWindowID,
            kCGWindowListOptionAll,
            kCGWindowListOptionOnScreenOnly,
        )
    except ImportError:
        return []
    option = kCGWindowListOptionOnScreenOnly if on_screen_only else kCGWindowListOptionAll
    infos = CGWindowListCopyWindowInfo(option, kCGNullWindowID) or []
    out: list[dict] = []
    for info in infos:
        bounds = info.get("kCGWindowBounds") or {}
        out.append(
            {
                "owner": str(info.get("kCGWindowOwnerName") or ""),
                "name": str(info.get("kCGWindowName") or ""),
                "layer": int(info.get("kCGWindowLayer") or 0),
                "x": float(bounds.get("X") or 0),
                "y": float(bounds.get("Y") or 0),
                "w": float(bounds.get("Width") or 0),
                "h": float(bounds.get("Height") or 0),
            }
        )
    return out


def _find_pid() -> int | None:
    from Cocoa import NSWorkspace

    for app in NSWorkspace.sharedWorkspace().runningApplications():
        ident = str(app.bundleIdentifier() or "")
        name = str(app.localizedName() or "")
        if ident == BUNDLE_ID or "Fakturama" in name:
            return int(app.processIdentifier())
    return None
