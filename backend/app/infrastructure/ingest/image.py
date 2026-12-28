"""OCR for images and scanned pages: OpenCV clean-up + Tesseract with confidence scores."""
from __future__ import annotations

import logging

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageSequence, UnidentifiedImageError

from app.core.config import get_settings
from app.domain.pages import CorruptFileError, PageResult

log = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = 200_000_000  # guard against decompression bombs (~200MP)


def _to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        if img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_RGBA2RGB)
        return cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    return img


def _deskew(gray: np.ndarray) -> np.ndarray:
    """Estimate skew from the text block's min-area rectangle and rotate back (only for ±0.3°..15°)."""
    thr = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    pts = cv2.findNonZero(thr)
    if pts is None or len(pts) < 50:
        return gray
    angle = cv2.minAreaRect(pts)[-1]
    if angle > 45:
        angle -= 90
    if abs(angle) < 0.3 or abs(angle) > 15:
        return gray
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _normalize(img: np.ndarray) -> np.ndarray:
    """Grayscale, upscale small images so glyphs are ~30px tall, and deskew."""
    gray = _to_gray(img)
    h, w = gray.shape
    if max(h, w) < 1800:
        scale = 1800 / max(h, w)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return _deskew(gray)


def binarize_global(gray: np.ndarray) -> np.ndarray:
    """Light blur + Otsu: best for scans with even lighting (keeps thin single-digit columns)."""
    return cv2.threshold(cv2.GaussianBlur(gray, (3, 3), 0), 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]


def binarize_adaptive(gray: np.ndarray) -> np.ndarray:
    """Median denoise + adaptive threshold: copes with shadows / uneven lighting in phone photos."""
    return cv2.adaptiveThreshold(cv2.medianBlur(gray, 3), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15)


def preprocess(img: np.ndarray) -> np.ndarray:
    return binarize_adaptive(_normalize(img))


def _layout_text(data: dict) -> tuple[str, float, float]:
    """Rebuild reading-order lines from word boxes so table rows stay on one line.

    Tesseract's block segmentation often reads a table column by column; grouping words by their
    vertical centre and sorting by x restores 'Description  Qty  Unit  Amount' rows. Large horizontal
    gaps become 3 spaces so downstream parsers can still see column boundaries."""
    words, confs = [], []
    for i, w in enumerate(data["text"]):
        if not w or not w.strip():
            continue
        c = float(data["conf"][i])
        if c >= 0:
            confs.append(c)
        h = max(int(data["height"][i]), 1)
        words.append((data["top"][i] + h / 2, data["left"][i], data["width"][i], h, w))
    if not words:
        return "", 0.0, 0.0
    med_h = float(np.median([w[3] for w in words]))
    words.sort(key=lambda w: w[0])
    lines: list[list] = []
    centers: list[float] = []
    for w in words:
        if lines and abs(w[0] - centers[-1]) <= 0.8 * med_h:
            lines[-1].append(w)
            centers[-1] = float(np.mean([x[0] for x in lines[-1]]))
        else:
            lines.append([w])
            centers.append(w[0])
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w[1])
        parts = [ln[0][4]]
        for prev, cur in zip(ln, ln[1:]):
            gap = cur[1] - (prev[1] + prev[2])
            parts.append(("   " if gap > 1.5 * med_h else " ") + cur[4])
        out.append("".join(parts))
    # score = amount of confidently read text; mean confidence alone rewards a pass that read only
    # a few clean words and silently lost the rest of the page
    score = sum(len(w[4]) for w, c in zip(words, _word_confs(data)) if c >= 60)
    return "\n".join(out), (float(np.mean(confs)) if confs else 0.0), float(score)


def _word_confs(data: dict) -> list[float]:
    return [float(data["conf"][i]) for i, w in enumerate(data["text"]) if w and w.strip()]


def _tesseract(img: np.ndarray, psm: int = 6) -> tuple[str, float, float]:
    s = get_settings()
    data = pytesseract.image_to_data(img, lang=s.ocr_lang, config=f"--oem 1 --psm {psm}", output_type=pytesseract.Output.DICT)
    return _layout_text(data)


def ocr_array(img: np.ndarray) -> tuple[str, float]:
    """OCR a page image and return (text, mean word confidence).

    PSM 6/4 (block-level segmentation) plus the layout rebuild keep table rows and narrow columns
    (single-digit quantities) that automatic segmentation drops. Three passes run — Otsu-binarized
    (clean scans), plain grayscale (noise), adaptive threshold (uneven lighting in photos) — and the
    one with the most confidently-read text wins. Chosen empirically on the labelled set: this beat
    every single pass and mean-confidence selection (see docs/evaluation_report.md, OCR ablation)."""
    gray = _normalize(img)
    cands = [_tesseract(binarize_global(gray), 6), _tesseract(gray, 4), _tesseract(binarize_adaptive(gray), 6)]
    text, conf, _ = max(cands, key=lambda c: (c[2], c[1]))  # tie-break on mean confidence
    return text, round(conf, 2)


def read_image(path: str) -> list[PageResult]:
    """Read JPG/PNG/TIFF (multi-frame TIFF -> multiple pages)."""
    try:
        im = Image.open(path)
        im.load()
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise CorruptFileError(f"Cannot decode image: {e}") from e
    results: list[PageResult] = []
    for idx, frame in enumerate(ImageSequence.Iterator(im), start=1):
        try:
            arr = np.array(frame.convert("RGB"))
            text, conf = ocr_array(arr)
            results.append(PageResult(page_no=idx, text=text, ocr_used=True, ocr_confidence=conf))
        except Exception as e:  # one bad frame must not kill the whole file
            log.exception("OCR failed for frame %s", idx)
            results.append(PageResult(page_no=idx, error=f"OCR failed: {e}"))
    if not results:
        raise CorruptFileError("Image has no frames")
    return results
