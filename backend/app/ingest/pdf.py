"""Digital PDF text with word positions, and page rendering, through PDFium."""

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as c
from PIL import Image

from ..errors import PermanentError
from .layout import Page, Word, clean

MIN_CHARS = 25


@contextmanager
def open_pdf(path: Path) -> Iterator[pdfium.PdfDocument]:
    try:
        doc = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise PermanentError("The PDF is password protected. Upload an unlocked copy.") from e
        raise PermanentError("The PDF is damaged and cannot be opened.") from e
    try:
        yield doc
    finally:
        doc.close()


def page_count(path: Path) -> int:
    with open_pdf(path) as doc:
        return len(doc)


def render(page: pdfium.PdfPage, dpi: int, max_side: int = 5000) -> Image.Image:
    scale = min(dpi / 72, max_side / max(*page.get_size(), 1))
    return page.render(scale=scale).to_pil().convert("RGB")


def read_digital(page: pdfium.PdfPage, no: int) -> Page | None:
    """Returns None when the page has no trustworthy text layer and needs OCR."""
    width, height = page.get_size()
    words = _words(page, width, height)
    chars = sum(len(w.text) for w in words)
    if chars < MIN_CHARS or _garbled(words, chars):
        return None
    if chars < 250 and _image_cover(page, width * height) > 0.6:
        return None
    return Page(no, "digital", width, height, words, confidence=1.0)


def _words(page: pdfium.PdfPage, width: float, height: float) -> list[Word]:
    textpage = page.get_textpage()
    tp = textpage.raw
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    boxes: list[tuple[str, float, float, float, float]] = []
    chars: list[str] = []
    x0 = y0 = x1 = y1 = 0.0

    def flush() -> None:
        text = clean("".join(chars)).strip()
        if text:
            boxes.append((text, x0, y0, x1, y1))
        chars.clear()

    try:
        for i in range(c.FPDFText_CountChars(tp)):
            code = c.FPDFText_GetUnicode(tp, i)
            if code <= 32 or code in (0xA0, 0x2007, 0x202F):
                flush()
                continue
            if not c.FPDFText_GetCharBox(tp, i, left, right, bottom, top):
                continue
            a, b, d, e = left.value, bottom.value, right.value, top.value
            if not chars:
                x0, y0, x1, y1 = a, b, d, e
            else:
                x0, y0, x1, y1 = min(x0, a), min(y0, b), max(x1, d), max(y1, e)
            chars.append(chr(code))
        flush()
    finally:
        textpage.close()
    return [w for w in (_place(page, box, width, height) for box in boxes) if w]


def _place(page: pdfium.PdfPage, box: tuple, width: float, height: float) -> Word | None:
    """PDF space to page units. PDFium's own transform handles rotation and crop boxes."""
    text, x0, y0, x1, y1 = box
    unit = 10_000
    px, py = ctypes.c_int(), ctypes.c_int()
    c.FPDF_PageToDevice(page.raw, 0, 0, unit, unit, 0, x0, y1, px, py)
    ax, ay = px.value / unit, py.value / unit
    c.FPDF_PageToDevice(page.raw, 0, 0, unit, unit, 0, x1, y0, px, py)
    bx, by = px.value / unit, py.value / unit
    left, right, top, bottom = min(ax, bx), max(ax, bx), min(ay, by), max(ay, by)
    if right < 0 or left > 1 or bottom < 0 or top > 1:
        return None
    return Word(text, left, top, right, max(bottom, top + 4 / height))


def _garbled(words: list[Word], chars: int) -> bool:
    """Fonts without a Unicode map come out as private-use or replacement characters."""
    bad = sum(1 for w in words for ch in w.text if ch == "\ufffd" or "\ue000" <= ch <= "\uf8ff")
    return bad > 0.1 * chars


def _image_cover(page: pdfium.PdfPage, area: float) -> float:
    covered = 0.0
    for obj in page.get_objects(filter=[c.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        x0, y0, x1, y1 = obj.get_pos() if hasattr(obj, "get_pos") else obj.get_bounds()
        covered = max(covered, abs((x1 - x0) * (y1 - y0)) / max(area, 1))
    return covered
