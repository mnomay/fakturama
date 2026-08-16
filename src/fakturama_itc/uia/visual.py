"""Window-relative visual grounding for controls with weak accessibility.

Coordinates are computed from the current Fakturama window screenshot, never
from a stored screen position.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fakturama_itc.exceptions import ControlNotFound
from fakturama_itc.uia.protocol import Element, UIDriver


@dataclass
class VisualHit:
    text: str
    x: float
    y: float
    w: float
    h: float
    confidence: float = 1.0

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


def ocr_window(driver: UIDriver, screenshot: Path) -> list[VisualHit]:
    hits = _vision_hits(screenshot)
    if hits:
        return _to_desktop(driver, screenshot, hits)
    return _to_desktop(driver, screenshot, _tesseract_hits(screenshot))


def click_text(driver: UIDriver, screenshot: Path, variants: tuple[str, ...], prefer: str | None = None) -> VisualHit:
    hits = [h for h in ocr_window(driver, screenshot) if _match(h.text, variants)]
    if not hits:
        raise ControlNotFound(f"Visual text not found: {variants}")
    if prefer == "upper":
        hits.sort(key=lambda h: h.y)
    elif prefer == "lower":
        hits.sort(key=lambda h: -h.y)
    hit = hits[0]
    driver.click_xy_in_window(hit.cx, hit.cy)
    return hit


def click_near_label(
    driver: UIDriver,
    screenshot: Path,
    label_variants: tuple[str, ...],
    *,
    side: str = "right",
    offset: int = 28,
    prefer: str | None = None,
) -> None:
    hits = [h for h in ocr_window(driver, screenshot) if _match(h.text, label_variants)]
    if not hits:
        raise ControlNotFound(f"Visual label not found: {label_variants}")
    if prefer == "upper":
        hits.sort(key=lambda h: h.y)
    elif prefer == "lower":
        hits.sort(key=lambda h: -h.y)
    label = hits[0]
    if side == "right":
        x, y = label.x + label.w + offset, label.cy
    elif side == "left":
        x, y = label.x - offset, label.cy
    elif side == "above":
        x, y = label.cx, label.y - offset
    else:
        x, y = label.cx, label.y + label.h + offset
    driver.click_xy_in_window(x, y)


def header_xs(driver: UIDriver, screenshot: Path, headers: dict[str, tuple[str, ...]]) -> dict[str, float]:
    hits = ocr_window(driver, screenshot)
    found: dict[str, float] = {}
    for key, variants in headers.items():
        for hit in hits:
            if _match(hit.text, variants):
                found[key] = hit.cx
                break
    return found


def _match(text: str, variants: tuple[str, ...]) -> bool:
    hay = " ".join(text.split()).casefold()
    return any(" ".join(v.split()).casefold() in hay or hay in " ".join(v.split()).casefold() for v in variants)


def _vision_hits(path: Path) -> list[VisualHit]:
    try:
        import Vision
        from Foundation import NSURL
        from Quartz import CIImage
        from PIL import Image
    except ImportError:
        return []

    image = Image.open(path)
    width, height = image.size
    url = NSURL.fileURLWithPath_(str(path))
    ci_image = CIImage.imageWithContentsOfURL_(url)
    if ci_image is None:
        return []
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    handler = Vision.VNImageRequestHandler.alloc().initWithCIImage_options_(ci_image, None)
    ok, _error = handler.performRequests_error_([request], None)
    if not ok:
        return []
    hits: list[VisualHit] = []
    for obs in request.results() or []:
        cand = obs.topCandidates_(1)[0]
        box = obs.boundingBox()
        # Vision origin is bottom-left, normalized.
        w = box.size.width * width
        h = box.size.height * height
        x = box.origin.x * width
        y = (1.0 - box.origin.y - box.size.height) * height
        hits.append(VisualHit(str(cand.string()), x, y, w, h, float(cand.confidence())))
    return hits


def _tesseract_hits(path: Path) -> list[VisualHit]:
    import shutil
    import subprocess

    if not shutil.which("tesseract"):
        return []
    proc = subprocess.run(
        ["tesseract", str(path), "stdout", "tsv"],
        capture_output=True,
        text=True,
        check=False,
    )
    hits: list[VisualHit] = []
    lines = proc.stdout.splitlines()
    if not lines:
        return hits
    header = lines[0].split("\t")
    idx = {name: i for i, name in enumerate(header)}
    for line in lines[1:]:
        cols = line.split("\t")
        if len(cols) < len(header):
            continue
        text = cols[idx.get("text", -1)]
        if not text.strip():
            continue
        hits.append(
            VisualHit(
                text,
                float(cols[idx["left"]]),
                float(cols[idx["top"]]),
                float(cols[idx["width"]]),
                float(cols[idx["height"]]),
                float(cols[idx.get("conf", 0)] or 0) / 100.0,
            )
        )
    return hits


def _to_desktop(driver: UIDriver, screenshot: Path, hits: list[VisualHit]) -> list[VisualHit]:
    """Map screenshot pixels onto desktop points using the current window bounds."""
    bounds = None
    try:
        bounds = driver.window_bounds()
    except Exception:
        bounds = None
    if not bounds:
        return hits
    ox, oy, pw, ph = bounds
    pixel_w = pixel_h = 0.0
    try:
        from PIL import Image

        with Image.open(screenshot) as img:
            pixel_w, pixel_h = float(img.size[0]), float(img.size[1])
    except Exception:
        pixel_w = pw
        pixel_h = ph
    scale_x = (pw / pixel_w) if pixel_w else 1.0
    scale_y = (ph / pixel_h) if pixel_h else 1.0
    return [
        VisualHit(
            h.text,
            ox + h.x * scale_x,
            oy + h.y * scale_y,
            h.w * scale_x,
            h.h * scale_y,
            h.confidence,
        )
        for h in hits
    ]


def element_from_hit(hit: VisualHit) -> Element:
    return Element(
        handle=None,
        role="visual",
        title=hit.text,
        x=hit.x,
        y=hit.y,
        w=hit.w,
        h=hit.h,
    )
