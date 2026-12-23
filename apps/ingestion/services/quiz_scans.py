"""Read scanned single-question quiz tables without the header or radio buttons."""
from itertools import groupby

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont


def rules(mask, axis, coverage):
    """Collapse adjacent pixels of the same table border into one coordinate."""
    pixels = np.flatnonzero(mask.mean(axis=axis) > coverage)
    return [int(group.mean()) for group in np.split(pixels, np.where(np.diff(pixels) > 6)[0] + 1)
            if 0 < group.size < 0.04 * mask.shape[1 - axis]]


def quiz_boxes(mask):
    # A narrow selector column, four equally spaced option rows and a
    # taller prompt above them distinguish a quiz from ordinary ruled text.
    height, width = mask.shape
    columns = rules(mask, 0, 0.32)
    if len(columns) != 2 or columns[1] > width / 4:
        return
    left, divider = columns
    rows = rules(mask, 1, 0.5)
    for j in range(1, len(rows) - 3):
        first = rows[j]
        pitch = (rows[j + 3] - first) / 3
        if not height * 0.08 < pitch < height * 0.2 or not 0.4 * pitch < divider - left < pitch:
            continue
        if any(abs(rows[j + k] - first - k * pitch) > 0.06 * pitch for k in (1, 2)):
            continue
        # Either prompt border can be obscured by a text selection or an overlay.
        top = first - 1.85 * pitch
        bottom = first - 0.43 * pitch
        if not any(abs(y - top) < 0.1 * pitch or abs(y - bottom) < 0.06 * pitch for y in rows[:j]):
            continue
        pad = round(0.034 * pitch)
        boxes = [(left + pad + 2, max(0, round(top) + pad), round(bottom) - pad)]
        for k in range(4):
            boxes.append((divider + pad, rows[j + k] + pad, round(first + (k + 1) * pitch) - pad))
        return boxes


def clean_cell(rgb):
    """Keep dark print and recover inverse text inside a colored selection."""
    light = rgb.max(axis=2)
    colored = light - rgb.min(axis=2) > 50
    gray = np.where(colored, 255, light)
    # A filled selection spans many consecutive columns, unlike colored lettering.
    for y in np.flatnonzero(colored.sum(axis=1) > 100):
        pixels = np.flatnonzero(colored[y])
        for run in np.split(pixels, np.where(np.diff(pixels) > 1)[0] + 1):
            if len(run) > 100:
                x = slice(run[0], run[-1] + 1)
                band = np.flatnonzero(colored[:, x].mean(axis=1) > 0.5)
                region = slice(band.min(), band.max() + 1)
                gray[region, x] = np.where(rgb[region, x, 0] > 150, 0, 255)
                gray[band[:2], x] = gray[band[-2:], x] = 255
                colored[region, x] = False
    ink = np.flatnonzero((gray < 170).any(axis=1))
    if ink.size:
        return gray[max(0, ink[0] - 3):ink[-1] + 4]


def read_cells(cells, dpi, tessdata):
    """Recognize all cells in one pass, then assign words by their coordinates."""
    margin = round(dpi / 4)
    left = 4 * margin
    image = Image.new("L", (left + max(a.shape[1] for a in cells) + margin,
                            sum(len(a) + margin for a in cells) + margin), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=round(dpi * 0.17))
    starts = []
    offset = margin
    for i, cell in enumerate(cells):
        starts.append(offset)
        image.paste(Image.fromarray(cell), (left, offset))
        # Give OCR context for very short choices, including single characters.
        label = f"Option {chr(64 + i)}:" if i else "Question:"
        draw.text((left - 12, offset + 4), label, anchor="rt", font=font, fill=0)
        offset += len(cell) + margin
    pix = pymupdf.Pixmap(pymupdf.csRGB, *image.size, image.convert("RGB").tobytes(), False)
    pix.set_dpi(dpi, dpi)
    result = [[] for _ in cells]
    with pymupdf.open("pdf", pix.pdfocr_tobytes(language="eng", tessdata=tessdata)) as doc:
        words = doc[0].get_text("words")
        for _, line in groupby(words, key=lambda w: w[5:7]):
            line = [word for word in line if word[0] * dpi / 72 >= left - 12]
            if line:
                y = (line[0][1] + line[0][3]) * dpi / 144
                index = sum(y >= start - margin / 2 for start in starts) - 1
                if index >= 0:
                    result[index].append(" ".join(w[4] for w in line))
    if not all(result):
        return ""
    stem, *options = ["\n".join(lines) for lines in result]
    return "\n".join([stem, *(f"{label}. {value}" for label, value in zip("ABCD", options))])


def quiz_scan(page, tessdata):
    """None requests ordinary OCR. An empty string flags an unreadable quiz."""
    dpi = min(200, int(2500 * 72 / max(page.rect.width, page.rect.height)))
    if dpi < 1:
        return ""
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB)
    rgb = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    mask = np.asarray(Image.fromarray(rgb).convert("L")) < 225
    if not mask.any():
        return ""
    for turns in (0, -1, 1, 2):
        boxes = quiz_boxes(np.rot90(mask, turns))
        if boxes:
            upright = np.rot90(rgb, turns)
            cells = [clean_cell(upright[start:end, x:]) for x, start, end in boxes]
            if any(cell is None for cell in cells):
                return ""
            return read_cells(cells, dpi, tessdata)
    return None
