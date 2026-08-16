"""Typed failures that stop the agent instead of guessing."""

from __future__ import annotations


class ImageToCashError(Exception):
    """Base error for the automation."""


class ManualReviewRequired(ImageToCashError):
    """Ambiguous or low-confidence situation. Do not continue."""


class VerificationFailed(ImageToCashError):
    """A mutation could not be confirmed by re-observation."""


class ControlNotFound(ImageToCashError):
    """An expected Fakturama control was not in the accessibility tree or screenshot."""


class ExtractionError(ImageToCashError):
    """The order image could not be turned into a reliable structured record."""


ACCESSIBILITY_HELP = """
macOS is blocking this script from controlling Fakturama.

Do this, then run the same command again:

  1. Open System Settings → Privacy & Security → Accessibility
  2. Click +, add Terminal (or iTerm), and turn it ON
     (the app you type python in — not Cursor)
  3. Put the Fakturama window on THIS desktop, in front, not covered
  4. Quit and reopen Terminal so the permission applies
  5. python -m fakturama_itc run samples/sample_order.png --from-json samples/sample_order.json

Until step 2 is done, the script cannot click menus or buttons.
""".strip()


WINDOW_NOT_VISIBLE_HELP = """
Fakturama is running, but its window is not on this desktop.

The last run captured the wallpaper instead of the Order editor
(step 1.3 expected 'New Order editor', observed '').

Do this, then run the same command again:

  1. Move Fakturama onto the same Space as this Terminal
     (Mission Control: drag the Fakturama window onto this desktop)
  2. Click the Fakturama window so it is in front, not minimized
  3. Leave it visible — do not switch Spaces while the script runs
  4. python -m fakturama_itc run samples/sample_order.png --from-json samples/sample_order.json
""".strip()
