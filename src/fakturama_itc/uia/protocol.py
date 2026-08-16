"""UI driver protocol. Implementations: macOS AX (UIA equivalent) and Windows UIA."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class Locator:
    """Semantic locator. Never a hard-coded screen coordinate."""

    role: str | None = None
    title: tuple[str, ...] = ()
    description: tuple[str, ...] = ()
    value: tuple[str, ...] = ()
    contains: tuple[str, ...] = ()
    near: str | None = None
    prefer: str | None = None  # "upper" | "lower" | "left" | "right"
    exclude_description: tuple[str, ...] = ()


@dataclass
class Element:
    handle: Any
    role: str = ""
    title: str = ""
    description: str = ""
    value: str = ""
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def label(self) -> str:
        return self.title or self.description or self.value or self.role


class UIDriver(Protocol):
    def attach(self) -> None: ...
    def dump_tree(self, path: Path | None = None) -> str: ...
    def screenshot(self, path: Path) -> Path: ...
    def find(self, locator: Locator, timeout: float = 8.0) -> Element: ...
    def find_all(self, locator: Locator, timeout: float = 2.0) -> list[Element]: ...
    def click(self, element: Element) -> None: ...
    def click_xy_in_window(self, x: float, y: float) -> None: ...
    def set_value(self, element: Element, value: str) -> None: ...
    def get_value(self, element: Element) -> str: ...
    def press_menu(self, path: list[tuple[str, ...]]) -> None: ...
    def type_text(self, text: str) -> None: ...
    def hotkey(self, *keys: str) -> None: ...
    def front_window_title(self) -> str: ...
    def activate_tab(self, title_substrings: tuple[str, ...]) -> None: ...
    def wait_idle(self, seconds: float = 0.4) -> None: ...
    def window_bounds(self) -> tuple[float, float, float, float] | None: ...
