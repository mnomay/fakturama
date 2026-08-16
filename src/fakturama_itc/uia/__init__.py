from __future__ import annotations

import sys
from pathlib import Path

from fakturama_itc.uia.protocol import UIDriver


def create_driver() -> UIDriver:
    if sys.platform == "darwin":
        from fakturama_itc.uia.macos_ax import MacOSAXDriver

        return MacOSAXDriver()
    if sys.platform == "win32":
        from fakturama_itc.uia.windows_uia import WindowsUIADriver

        return WindowsUIADriver()
    raise RuntimeError(f"No UI Automation driver for platform {sys.platform!r}. Use macOS or Windows.")


def dump_ui(path: Path | None = None) -> str:
    driver = create_driver()
    driver.attach()
    return driver.dump_tree(path)
