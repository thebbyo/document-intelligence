"""Two OCR engines: Tesseract for clean scans, PP-OCR when Tesseract is unsure."""

import re
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from ..config import settings
from ..errors import PermanentError
from .layout import Page, Word, clean

MIN_SIDE, MAX_SIDE = 1500, 3600


def frames(path: Path, start: int = 0, stop: int | None = None) -> Iterator[Image.Image]:
    """Every frame of an image file; TIFF scans often hold several pages."""
    Image.MAX_IMAGE_PIXELS = settings().max_image_pixels // 2  # Pillow raises at twice this.
    try:
        with Image.open(path) as im:
            for n, frame in enumerate(ImageSequence.Iterator(im)):
                if stop is not None and n >= stop:
                    return
                if n >= start:
                    yield ImageOps.exif_transpose(frame).convert("RGB")
    except Image.DecompressionBombError as e:
        raise PermanentError("The image is too large to process safely.") from e
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as e:
        raise PermanentError("The image is damaged and cannot be read.") from e


def frame_count(path: Path) -> int:
    Image.MAX_IMAGE_PIXELS = settings().max_image_pixels // 2
    try:
        with Image.open(path) as im:
            return getattr(im, "n_frames", 1)
    except Image.DecompressionBombError as e:
        raise PermanentError("The image is too large to process safely.") from e
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as e:
        raise PermanentError("The image is damaged and cannot be read.") from e


def read_image(image: Image.Image, no: int) -> tuple[Page, Image.Image]:
    """Returns the page and the upright image its boxes refer to."""
    rgb = _prepare(_resize(np.asarray(image)))
    words, score = _tesseract(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    if score < settings().ocr_retry_below:
        if turn := _orientation(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)):
            rgb = np.rot90(rgb, k=-turn // 90).copy()
            words, score = _tesseract(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    if score < settings().ocr_retry_below:
        flat, neural, sure = _neural(rgb)
        if sure > score:
            rgb, words, score = flat, neural, sure
    h, w = rgb.shape[:2]
    return Page(no, "ocr", w, h, words, confidence=round(score, 3)), Image.fromarray(rgb)


def _resize(a: np.ndarray) -> np.ndarray:
    side = max(a.shape[:2])
    scale = min(MAX_SIDE / side, max(1.0, min(MIN_SIDE / side, 3.0)))
    if abs(scale - 1) < 0.02:
        return a
    how = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    return cv2.resize(a, None, fx=scale, fy=scale, interpolation=how)


def _prepare(rgb: np.ndarray) -> np.ndarray:
    """Evens out shadows and levels the page, so table rows line up and narrow columns survive."""
    h, w = rgb.shape[:2]
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(grey, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    paper = cv2.GaussianBlur(cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8)), (0, 0), 15)
    # Only real shading is corrected; an evenly lit page is left exactly as it came.
    if np.percentile(paper, 5) < 0.85 * np.percentile(paper, 95):
        rgb = cv2.divide(rgb, cv2.cvtColor(cv2.resize(paper, (w, h)), cv2.COLOR_GRAY2RGB), scale=255)
        grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    angle = _tilt(grey)
    return _rotate(rgb, angle) if abs(angle) >= 0.2 else rgb


def _tilt(grey: np.ndarray) -> float:
    """The small rotation at which rows of text and the gaps between them are most distinct."""
    scale = 800 / max(grey.shape)
    ink = cv2.adaptiveThreshold(
        cv2.resize(grey, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA),
        255,
        cv2.ADAPTIVE_THRESH_MEAN_C,
        cv2.THRESH_BINARY_INV,
        31,
        12,
    )

    def contrast(angle: float) -> float:
        rows = _rotate(ink, angle, 0).sum(1, dtype=np.float64)
        return float(((rows[1:] - rows[:-1]) ** 2).sum())

    # Zero must be clearly beaten: a page with little text has no reliable tilt.
    coarse = max(np.arange(-6, 6.01, 0.5), key=contrast)
    best = float(max(np.arange(coarse - 0.5, coarse + 0.51, 0.1), key=contrast))
    return best if contrast(best) > 1.1 * contrast(0.0) else 0.0


def _rotate(a: np.ndarray, angle: float, fill: int = 255) -> np.ndarray:
    h, w = a.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(a, m, (w, h), flags=cv2.INTER_CUBIC if fill else cv2.INTER_LINEAR, borderValue=(fill,) * 3)


def _tesseract(grey: np.ndarray) -> tuple[list[Word], float]:
    cfg = settings()
    try:
        data = pytesseract.image_to_data(
            Image.fromarray(grey),
            lang=cfg.ocr_languages,
            config="--oem 1 --psm 6",
            output_type=pytesseract.Output.DICT,
            timeout=90,
        )
    except RuntimeError as e:
        raise PermanentError("OCR took too long on this page.") from e
    h, w = grey.shape
    words, weight, total = [], 0, 0.0
    for text, conf, x, y, bw, bh in zip(*(data[k] for k in ("text", "conf", "left", "top", "width", "height"))):
        text, conf = clean(text).strip(), float(conf)
        if not text or conf < 0 or not re.search(r"\w|[$€£¥₹%#&+@]", text):
            continue
        # No English word starts "lr" or "ln"; that is a capital I in a plain typeface.
        text = re.sub(r"^l(?=[bcdfghjkmnpqrstvwxz][a-z])", "I", text)
        # A "word" as tall as a paragraph is a rule or a stamp edge.
        if bh > 0.15 * h:
            continue
        words.append(Word(text, x / w, y / h, (x + bw) / w, (y + bh) / h, conf / 100))
        weight += len(text)
        total += conf / 100 * len(text)
    return words, (total / weight if weight else 0.0)


def _orientation(grey: np.ndarray) -> int:
    """Clockwise degrees needed to make the page upright, or 0 when unsure."""
    try:
        osd = pytesseract.image_to_osd(Image.fromarray(grey), output_type=pytesseract.Output.DICT)
    except (pytesseract.TesseractError, RuntimeError):
        return 0
    return int(osd["rotate"]) if osd["orientation_conf"] > 1.5 else 0


@lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR  # loads three models, so only when first needed

    from .. import onnx  # noqa: F401

    # One thread each: the worker pool already uses every core.
    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)


def _neural(rgb: np.ndarray, turned: bool = False) -> tuple[np.ndarray, list[Word], float]:
    """PP-OCR: slower, but reads photos, creases and thermal paper that Tesseract cannot."""
    found, _ = _engine()(rgb[:, :, ::-1])
    if not found:
        return rgb, [], 0.0
    quads = np.array([f[0] for f in found], dtype=np.float32)
    along = quads[:, 1] - quads[:, 0]
    down = quads[:, 3] - quads[:, 0]
    wordy = np.array([len(f[1]) >= 4 for f in found])
    if not turned and wordy.sum() >= 4 and np.mean(np.abs(down[wordy, 1]) > 1.5 * np.abs(along[wordy, 0])) > 0.6:
        options = [_neural(np.rot90(rgb, k=k).copy(), turned=True) for k in (1, 3)]
        return max(options, key=lambda o: o[2])

    # Level the page using the tilt of the text itself, moving boxes and picture together.
    h, w = rgb.shape[:2]
    angle = float(np.median(np.degrees(np.arctan2(along[:, 1], along[:, 0]))))
    if 0.3 < abs(angle) < 30:
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
        rgb = cv2.warpAffine(rgb, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
        quads = cv2.transform(quads, m)

    words, weight, total = [], 0, 0.0
    for quad, (_, text, conf) in zip(quads, found):
        # It often puts a space beside the thousands mark: "28 ,000".
        text, conf = re.sub(r"(?<=\d)(?: ([.,]) ?|([.,]) )(?=\d{3}(?!\d))", r"\1\2", clean(text).strip()), float(conf)
        if not text:
            continue
        x0, x1 = quad[:, 0].min() / w, quad[:, 0].max() / w
        mid, half = quad[:, 1].mean() / h, (np.linalg.norm(quad[3] - quad[0]) / 2 * 0.8) / h
        # The engine boxes whole lines; share the width out by character count.
        for m in re.finditer(r"\S+", text):
            a, b = (x0 + (x1 - x0) * i / len(text) for i in m.span())
            words.append(Word(m.group(), float(a), float(mid - half), float(b), float(mid + half), conf))
        weight += len(text)
        total += conf * len(text)
    return rgb, words, total / weight if weight else 0.0
