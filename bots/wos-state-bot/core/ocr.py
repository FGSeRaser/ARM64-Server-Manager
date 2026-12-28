"""
Text recognition (Tesseract) for game screenshots: rankings, member lists, bear trap damage.
Every result is shown for checking before it is saved – OCR is never 100 % exact.
"""
import asyncio
import io
import os
import re
import shutil
import subprocess
import tempfile

from PIL import Image, ImageOps, ImageFilter

from .config import CONFIG
from .util import parse_number

NUMBER = re.compile(r"(?<![\w.,])(\d{1,3}(?:[.,'\s]\d{3})+|\d{4,}|\d+(?:[.,]\d+)?\s?[KkMmBb])(?![\w])")


WINDOWS_PATHS = [r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                 os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")]


def tesseract_path() -> str:
    cmd = CONFIG.get("tesseract_cmd", "tesseract")
    found = shutil.which(cmd)
    if found:
        return found
    if os.name == "nt":   # Windows: the normal install folder is not on the PATH
        for path in WINDOWS_PATHS:
            if os.path.exists(path):
                return path
    return cmd


def available() -> bool:
    try:
        subprocess.run([tesseract_path(), "--version"], capture_output=True, timeout=20)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _prepare(image: Image.Image, invert: bool) -> Image.Image:
    img = image.convert("L")
    # Upscale small phone screenshots, Tesseract likes ~30 px text height
    if img.width < 1600:
        factor = 1600 / img.width
        img = img.resize((int(img.width * factor), int(img.height * factor)), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=1)
    if invert:
        img = ImageOps.invert(img)
    return img.filter(ImageFilter.SHARPEN)


def _run_tesseract(img: Image.Image) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "shot.png")
        img.save(path)
        result = subprocess.run(
            [tesseract_path(), path, "stdout", "--psm", "6", "-l", CONFIG.get("ocr_languages", "eng")],
            capture_output=True, timeout=180)
        return result.stdout.decode("utf-8", errors="ignore")


def _read_sync(data: bytes) -> str:
    image = Image.open(io.BytesIO(data))
    # Game screens mix light text on dark panels and dark text on light panels:
    # read both ways and keep the version with more usable rows.
    texts = [_run_tesseract(_prepare(image, invert)) for invert in (False, True)]
    return max(texts, key=lambda t: len(parse_rows(t)))


async def read_image(data: bytes) -> str:
    return await asyncio.to_thread(_read_sync, data)


def _clean_label(text: str) -> str:
    t = text.strip(" \t|:;-—_=~*•·.,'\"")
    t = re.sub(r"^(?:#?\d{1,3}[.)]?\s+)", "", t)   # leading rank number
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip(" \t|:;-—_=~*•·.,'\"")


def parse_rows(text: str):
    """
    Lines like '3  [ABC] Spieler  12,345,678' -> [{'name': '[ABC] Spieler', 'value': 12345678}].
    Also pairs a name line with a following line that only holds the number.
    """
    rows = []
    pending_name = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        numbers = list(NUMBER.finditer(line))
        if numbers:
            last = numbers[-1]
            value = parse_number(re.sub(r"\s", "", last.group(1)))
            label = _clean_label(line[: last.start()])
            if value is not None and value >= 1000:
                if len(re.sub(r"\W", "", label)) >= 2:
                    rows.append({"name": label, "value": value})
                    pending_name = None
                    continue
                if pending_name:
                    rows.append({"name": pending_name, "value": value})
                    pending_name = None
                    continue
        label = _clean_label(line)
        if len(re.sub(r"\W", "", label)) >= 2 and not label.replace(" ", "").isdigit():
            pending_name = label[:40]
    # Remove exact duplicates (two screenshots that overlap)
    seen, unique = set(), []
    for row in rows:
        key = (row["name"].lower(), row["value"])
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def parse_names(text: str):
    """Only names (e.g. attendance lists): one per line, without numbers and noise."""
    names = []
    for raw in (text or "").splitlines():
        label = _clean_label(re.sub(r"\s\d{1,3}$", "", NUMBER.sub("", raw).strip()))
        if len(re.sub(r"\W", "", label)) >= 3 and label.lower() not in {n.lower() for n in names}:
            names.append(label[:40])
    return names


def rows_to_text(rows) -> str:
    return "\n".join(f"{r['name']} ; {r['value']}" for r in rows)


def text_to_rows(text: str):
    """Corrected text from the review dialog: 'Name ; 12345678' per line."""
    rows = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        if ";" in line:
            name, _, value = line.rpartition(";")
        else:
            match = list(NUMBER.finditer(line))
            if not match:
                continue
            name, value = line[: match[-1].start()], match[-1].group(1)
        number = parse_number(value.strip().replace(" ", ""))
        if name.strip() and number is not None:
            rows.append({"name": name.strip()[:40], "value": number})
    return rows
