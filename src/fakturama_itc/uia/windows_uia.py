"""Windows UI Automation driver via pywinauto's UIA backend."""

from __future__ import annotations

import time
from pathlib import Path

from fakturama_itc.exceptions import ControlNotFound
from fakturama_itc.uia.protocol import Element, Locator


def _norm(text: object) -> str:
    return " ".join(str(text or "").split()).casefold()


def _any_match(observed: str, variants: tuple[str, ...]) -> bool:
    hay = _norm(observed)
    return any(_norm(v) == hay or _norm(v) in hay for v in variants if v)


class WindowsUIADriver:
    def __init__(self) -> None:
        self._app = None
        self._window = None

    def attach(self) -> None:
        from pywinauto import Application

        try:
            self._app = Application(backend="uia").connect(title_re=".*Fakturama.*", timeout=8)
        except Exception:
            self._app = Application(backend="uia").start(r"C:\Program Files\Fakturama\Fakturama.exe")
            self._app = Application(backend="uia").connect(title_re=".*Fakturama.*", timeout=40)
        self._window = self._app.window(title_re=".*Fakturama.*")
        self._window.set_focus()

    def dump_tree(self, path: Path | None = None) -> str:
        text = self._window.dump_tree() if self._window else ""
        if path:
            path.write_text(str(text), encoding="utf-8")
        return str(text)

    def screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._window.capture_as_image().save(str(path))
        return path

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
        matches: list[Element] = []
        self._walk(self._window, locator, matches, 0)
        return matches

    def click(self, element: Element) -> None:
        element.handle.click_input()
        time.sleep(0.2)

    def click_xy_in_window(self, x: float, y: float) -> None:
        self._window.click_input(coords=(int(x), int(y)))

    def set_value(self, element: Element, value: str) -> None:
        try:
            element.handle.set_value(value)
        except Exception:
            element.handle.click_input()
            element.handle.type_keys("^a{" + "BACKSPACE}{" + "BACKSPACE}", pause=0.01)
            element.handle.type_keys(value, with_spaces=True, pause=0.02)
        time.sleep(0.1)

    def get_value(self, element: Element) -> str:
        for attr in ("get_value", "window_text", "legacy_properties"):
            try:
                method = getattr(element.handle, attr)
                result = method() if callable(method) else method
                if isinstance(result, dict):
                    return str(result.get("Value") or result.get("Name") or "")
                if result:
                    return str(result)
            except Exception:
                continue
        return element.value

    def press_menu(self, path: list[tuple[str, ...]]) -> None:
        menu = self._window.menu_select
        # pywinauto wants "Data->Documents"
        names = [step[0] for step in path]
        self._window.menu_select("->".join(names))
        time.sleep(0.3)

    def type_text(self, text: str) -> None:
        self._window.type_keys(text, with_spaces=True, pause=0.02)

    def hotkey(self, *keys: str) -> None:
        mapping = {"cmd": "^", "command": "^", "ctrl": "^", "alt": "%", "shift": "+", "return": "{ENTER}", "enter": "{ENTER}", "escape": "{ESC}", "tab": "{TAB}"}
        seq = "".join(mapping.get(k.lower(), k) for k in keys)
        self._window.type_keys(seq)
        time.sleep(0.1)

    def front_window_title(self) -> str:
        return self._window.window_text() if self._window else ""

    def activate_tab(self, title_substrings: tuple[str, ...]) -> None:
        tabs = self.find_all(Locator(contains=title_substrings), timeout=2)
        if not tabs:
            raise ControlNotFound(f"Tab not found: {title_substrings}")
        self.click(tabs[0])

    def wait_idle(self, seconds: float = 0.4) -> None:
        time.sleep(seconds)

    def window_bounds(self) -> tuple[float, float, float, float] | None:
        if not self._window:
            return None
        rect = self._window.rectangle()
        return float(rect.left), float(rect.top), float(rect.width()), float(rect.height())

    def _walk(self, wrapper, locator: Locator, out: list[Element], depth: int) -> None:
        if wrapper is None or depth > 22:
            return
        try:
            el = self._element(wrapper)
        except Exception:
            return
        if self._matches(el, locator):
            out.append(el)
        try:
            children = wrapper.children()
        except Exception:
            children = []
        for child in children:
            self._walk(child, locator, out, depth + 1)

    def _element(self, wrapper) -> Element:
        rect = wrapper.rectangle()
        name = ""
        try:
            name = wrapper.element_info.name or ""
        except Exception:
            name = wrapper.window_text()
        auto_id = ""
        try:
            auto_id = wrapper.element_info.automation_id or ""
        except Exception:
            pass
        control = ""
        try:
            control = wrapper.element_info.control_type or ""
        except Exception:
            pass
        return Element(
            handle=wrapper,
            role=str(control),
            title=str(name),
            description=str(auto_id),
            value=str(name),
            x=float(rect.left),
            y=float(rect.top),
            w=float(rect.width()),
            h=float(rect.height()),
        )

    def _matches(self, el: Element, locator: Locator) -> bool:
        blob = " ".join([el.title, el.description, el.value])
        if locator.role and _norm(locator.role) not in _norm(el.role) and _norm(el.role) not in _norm(locator.role):
            return False
        if locator.title and not _any_match(blob, locator.title):
            return False
        if locator.description and not _any_match(blob, locator.description):
            return False
        if locator.contains and not any(_norm(v) in _norm(blob) for v in locator.contains):
            return False
        if locator.exclude_description and _any_match(el.description, locator.exclude_description):
            return False
        return True

    def _pick(self, matches: list[Element], locator: Locator) -> Element:
        if locator.prefer == "upper":
            matches = sorted(matches, key=lambda e: e.y)
        elif locator.prefer == "lower":
            matches = sorted(matches, key=lambda e: -e.y)
        return matches[0]
