from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageOps


def _deskew(image: Image.Image) -> Image.Image:
    thumb = image.copy()
    thumb.thumbnail((1100, 1600), Image.Resampling.LANCZOS)
    pixels = np.asarray(thumb.convert("L"))
    best_angle, best_score = 0.0, -1.0
    # Horizontal staff-line energy gives a reliable small-angle estimate on ordinary scans.
    for step in range(-12, 13):
        angle = step * 0.25
        rotated = thumb.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False, fillcolor=255)
        projection = (np.asarray(rotated.convert("L")) < 165).sum(axis=1)
        score = float(np.sort(projection)[-max(12, int(len(projection)*0.025)):].sum())
        if score > best_score:
            best_score, best_angle = score, angle
    return image.rotate(best_angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255) if abs(best_angle) >= 0.35 else image


def preprocess_image(source: Path, target: Path) -> Path:
    """Normalize scan contrast, EXIF orientation, and small skew without binarizing noteheads."""
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("L")
    thumb = image.copy()
    thumb.thumbnail((1000, 1500), Image.Resampling.LANCZOS)
    probe = np.asarray(thumb)
    horizontal = (probe < 165).sum(axis=1)
    vertical = (probe < 165).sum(axis=0)
    hscore = float(np.sort(horizontal)[-max(12, int(len(horizontal)*0.025)):].sum())
    vscore = float(np.sort(vertical)[-max(12, int(len(vertical)*0.025)):].sum())
    if image.width > image.height * 1.25 and vscore > hscore * 1.2:
        image = image.rotate(90, expand=True, fillcolor=255)
    image = ImageOps.autocontrast(image, cutoff=0.5)
    image = _deskew(image)
    max_side = max(image.size)
    if max_side > 5200:
        scale = 5200 / max_side
        image = image.resize((round(image.width*scale), round(image.height*scale)), Image.Resampling.LANCZOS)
    elif 1200 <= max_side < 2600:
        # Audiveris rejects very small staff spacing; upscaling makes its geometry stage usable.
        scale = 2600 / max_side
        image = image.resize((round(image.width*scale), round(image.height*scale)), Image.Resampling.LANCZOS)
    image = ImageEnhance.Sharpness(image).enhance(1.2)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG", optimize=True)
    return target


def _staff_crop(path: Path) -> Path | None:
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert("L")
    image.thumbnail((1800, 2600), Image.Resampling.LANCZOS)
    a = np.asarray(image)
    h, w = a.shape
    projection = (a[: int(h*0.72), :] < 165).sum(axis=1)
    candidates = np.where(projection > w * 0.34)[0]
    if not len(candidates):
        return None
    # Long horizontal rules (usually the first staff) span far more width than text or symbols.
    first = int(candidates[0])
    top = max(0, first - max(90, round(h*0.105)))
    bottom = min(h, first + max(12, round(h*0.012)))
    left, right = 0, int(w*0.58)
    crop = image.crop((left, top, right, bottom))
    crop = ImageOps.autocontrast(crop, cutoff=0.4)
    crop = crop.resize((crop.width*3, crop.height*3), Image.Resampling.LANCZOS)
    tmp = Path(tempfile.gettempdir()) / f"score_to_midi_tempo_{path.stem}.png"
    crop.save(tmp, format="PNG")
    return tmp


def detect_tempo_hint(image_path: Path, tesseract: str | None) -> tuple[float, str] | None:
    """Find the initial tempo marking above the first staff and convert its beat unit to quarter BPM."""
    if not tesseract:
        return None
    crop = _staff_crop(image_path)
    if crop is None:
        return None
    try:
        result = subprocess.run([tesseract, str(crop), "stdout", "--psm", "6"], capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    recognized = " ".join(result.stdout.split())
    numeric = re.search(r"(?P<unit>[A-Za-z]{0,5}\.?)\s*=\s*(?P<bpm>\d{2,3})\b", recognized)
    if numeric:
        bpm = float(numeric.group("bpm"))
        unit = numeric.group("unit").lower().replace(" ", "")
        # OCR often renders an open half-note head as g/d; a stem plus an open head is a half note.
        if unit.endswith(".") and len(unit) <= 3 and unit[:1] in {"g", "d", "j", "h"}:
            bpm *= 3
            source = f"画像OCR: 付点2分音符={int(numeric.group('bpm'))} (四分音符換算)"
        elif unit in {"g", "gd", "d", "h", "j"}:
            bpm *= 2
            source = f"画像OCR: 2分音符={int(numeric.group('bpm'))} (四分音符換算)"
        elif unit.endswith(".") and unit[:1] in {"q", "c"}:
            bpm *= 1.5
            source = f"画像OCR: 付点4分音符={int(numeric.group('bpm'))} (四分音符換算)"
        elif unit[:1] in {"q", "c"}:
            source = f"画像OCR: 4分音符={int(numeric.group('bpm'))}"
        else:
            source = f"画像OCR: 数値テンポ={int(numeric.group('bpm'))} (音価を判定できず)"
        return bpm, source
    return None
