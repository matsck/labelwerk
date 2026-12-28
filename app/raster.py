# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Label geometry, image processing and PWG raster encoding.

Coordinates: a label "WxH" (e.g. 40x30) is designed on screen W wide and H
tall — the way you read it. `rotation` (0/90/180/270, clockwise, set by
calibration) turns that design into the printer's own layout, whose width
runs across the 48 mm printhead and whose height runs along the feed.
"""

from __future__ import annotations

import io
import struct

from PIL import Image, ImageDraw, ImageFont

DPI = 203
DOTS_PER_MM = 8  # the T50 series: 203 dpi, 384-dot (48 mm) printhead
PRINTHEAD_DOTS = 384
MAX_ACROSS_MM = 50  # widest roll the T50 family takes (1 mm/side unprintable)
MAX_FEED_MM = 120   # longest label the roll tags describe (custom_max 50x120)

FONT_DIR = "/usr/share/fonts/truetype/dejavu"


# --------------------------------------------------------------------------
# Geometry


def parse_size(key: str) -> tuple[int, int]:
    """'40x30' -> (40, 30) in mm."""
    w, _, h = key.lower().partition("x")
    w_mm, h_mm = int(float(w)), int(float(h))
    if not (5 <= w_mm <= 200 and 5 <= h_mm <= 200):
        raise ValueError(f"unreasonable label size {key}")
    return w_mm, h_mm


def canvas_dots(key: str) -> tuple[int, int]:
    """Design canvas size in dots, in reading orientation."""
    w_mm, h_mm = parse_size(key)
    return w_mm * DOTS_PER_MM, h_mm * DOTS_PER_MM


def allowed_rotations(key: str) -> list[int]:
    """Rotations whose across-the-head dimension fits the printer."""
    w_mm, h_mm = parse_size(key)
    out = []
    if w_mm <= MAX_ACROSS_MM and h_mm <= MAX_FEED_MM:
        out += [0, 180]
    if h_mm <= MAX_ACROSS_MM and w_mm <= MAX_FEED_MM:
        out += [90, 270]
    return sorted(out)


def unprintable_margin_dots(key: str, rotation: int) -> int:
    """Dots lost on each side across the head (1 mm/side on a 50 mm roll)."""
    w_mm, h_mm = parse_size(key)
    across = (w_mm if rotation in (0, 180) else h_mm) * DOTS_PER_MM
    return max(0, (across - PRINTHEAD_DOTS + 1) // 2)


def to_printer_layout(img: Image.Image, rotation: int) -> Image.Image:
    """Design (reading orientation) -> printer layout, cropped to the head."""
    if rotation:
        # PIL rotates counter-clockwise; calibration angles are clockwise.
        img = img.rotate(-rotation, expand=True)
    if img.width > PRINTHEAD_DOTS:
        left = (img.width - PRINTHEAD_DOTS) // 2
        img = img.crop((left, 0, left + PRINTHEAD_DOTS, img.height))
    return img


# --------------------------------------------------------------------------
# Black and white


def to_bilevel(img: Image.Image, render: str = "sharp") -> Image.Image:
    """Grayscale -> 'L' image holding only 0 (ink) and 255 (paper)."""
    gray = img.convert("L") if img.mode != "L" else img
    if render == "dither":
        return gray.convert("1").convert("L")  # Floyd–Steinberg
    return gray.point(lambda v: 0 if v < 128 else 255)


def flatten(img: Image.Image) -> Image.Image:
    """Composite transparency onto white, return grayscale."""
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    return img.convert("L")


# --------------------------------------------------------------------------
# Fitting uploaded pages onto a label

FIT_MODES = ("exact", "trim_fit", "fit", "actual")
TRIM_THRESHOLD = 160  # lighter than this is "paper" when looking for content


def content_box(gray: Image.Image) -> tuple[int, int, int, int] | None:
    mask = gray.point(lambda v: 255 if v < TRIM_THRESHOLD else 0)
    return mask.getbbox()


def page_mm(img: Image.Image) -> tuple[float, float]:
    return img.width * 25.4 / DPI, img.height * 25.4 / DPI


def matches_label(img: Image.Image, key: str, tol_mm: float = 1.5) -> bool:
    w_mm, h_mm = parse_size(key)
    pw, ph = page_mm(img)
    return abs(pw - w_mm) <= tol_mm and abs(ph - h_mm) <= tol_mm


def should_rotate(img: Image.Image, key: str) -> bool:
    """Would turning the page 90° match the label's shape better?"""
    w_mm, h_mm = parse_size(key)
    if w_mm == h_mm or img.width == img.height:
        return False
    return (img.width > img.height) != (w_mm > h_mm)


def fit_page(gray: Image.Image, key: str, mode: str, rotate: int | str = "auto") -> Image.Image:
    """Turn a rendered page (203 dpi, grayscale) into a label-sized design."""
    cw, ch = canvas_dots(key)
    if mode == "trim_fit":
        box = content_box(gray)
        if box:
            pad = max(4, int(max(box[2] - box[0], box[3] - box[1]) * 0.02))
            box = (max(0, box[0] - pad), max(0, box[1] - pad),
                   min(gray.width, box[2] + pad), min(gray.height, box[3] + pad))
            gray = gray.crop(box)
    if rotate == "auto":
        # Only when scaling: "exact" is already right, "actual" means as-is.
        rotate = 90 if mode in ("trim_fit", "fit") and should_rotate(gray, key) else 0
    if rotate:
        gray = gray.rotate(-int(rotate), expand=True, fillcolor=255)
    canvas = Image.new("L", (cw, ch), 255)
    if mode == "actual":
        canvas.paste(gray.crop((0, 0, min(cw, gray.width), min(ch, gray.height))), (0, 0))
        return canvas
    if mode == "exact":
        return gray.resize((cw, ch), Image.LANCZOS) if gray.size != (cw, ch) else gray
    scale = min(cw / gray.width, ch / gray.height)
    size = (max(1, round(gray.width * scale)), max(1, round(gray.height * scale)))
    fitted = gray.resize(size, Image.LANCZOS)
    canvas.paste(fitted, ((cw - size[0]) // 2, (ch - size[1]) // 2))
    return canvas


# --------------------------------------------------------------------------
# Calibration test print


def _font(size: int, bold: bool = False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(f"{FONT_DIR}/{name}", size)
    except OSError:
        return ImageFont.load_default(size=size)


def test_pattern(key: str, rotation: int) -> Image.Image:
    """A design (reading orientation) that shows direction and clipping.

    The frame sits on the printable edge: on a 50 mm roll that is 1 mm in
    from the sides that run across the head. If any side of the frame is
    missing on paper, that side is being clipped.
    """
    cw, ch = canvas_dots(key)
    img = Image.new("L", (cw, ch), 255)
    d = ImageDraw.Draw(img)
    margin = unprintable_margin_dots(key, rotation)
    mx, my = (margin, 0) if rotation in (0, 180) else (0, margin)
    d.rectangle((mx, my, cw - 1 - mx, ch - 1 - my), outline=0, width=3)
    # Corner ticks 2 mm inside the frame, to judge how much is clipped.
    t = 2 * DOTS_PER_MM
    for x, y in ((mx + t, my + t), (cw - mx - t, my + t), (mx + t, ch - my - t), (cw - mx - t, ch - my - t)):
        d.line((x - 6, y, x + 6, y), fill=0, width=2)
        d.line((x, y - 6, x, y + 6), fill=0, width=2)
    short = min(cw, ch)
    big = _font(max(14, short // 7), bold=True)
    small = _font(max(10, short // 15))
    ax = cw // 2
    shaft = short // 4
    lines = [("TOP", big), (f"{key.replace('x', ' × ')} mm", small), (f"setting {rotation}°", small)]
    block = shaft + 6 + sum(f.size + 4 for _, f in lines)
    top = max(my + t + 8, (ch - block) // 2)
    d.polygon([(ax, top), (ax - shaft // 3, top + shaft // 2), (ax + shaft // 3, top + shaft // 2)], fill=0)
    d.rectangle((ax - shaft // 10, top + shaft // 2, ax + shaft // 10, top + shaft), fill=0)
    y = top + shaft + 6
    for text, font in lines:
        d.text((ax, y), text, font=font, fill=0, anchor="ma")
        y += font.size + 4
    # Left/right markers, so a mirror image or a swap would be obvious.
    d.text((mx + t + 4, ch // 2), "L", font=big, fill=0, anchor="lm")
    d.text((cw - mx - t - 4, ch // 2), "R", font=big, fill=0, anchor="rm")
    return img


# --------------------------------------------------------------------------
# Darkness test: one label, strips at different densities (supvan-cups patch 4)

LEAD_IN_MM = 2


def darkness_levels(center: int, feed_mm: float) -> list[int]:
    """5 levels (7 on labels ≥ 50 mm along the feed), 2 apart, around center."""
    n = 7 if feed_mm >= 50 else 5
    step = 2
    span = step * (n - 1)
    start = max(1, min(15 - span, center - step * (n // 2)))
    return [start + step * i for i in range(n)]


def _strip_tile(w: int, h: int, level: int) -> Image.Image:
    """One strip in reading orientation: number, solid patch, fine detail."""
    tile = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(tile)
    gap = 3  # white separator at the leading edge of each strip
    wide = w >= h
    short = (h if wide else w) - gap
    num_font = _font(max(10, int(short * 0.62)), bold=True)
    small = _font(max(8, int(short * 0.22)))
    if wide:
        x, y0, y1 = 4, gap, h - 1
        d.text((x, (y0 + y1) // 2), str(level), font=num_font, fill=0, anchor="lm")
        x += int(d.textlength("15", font=num_font)) + 8  # room for two digits
        patch = int((w - x) * 0.38)
        d.rectangle((x, y0 + 2, x + patch, y1 - 2), fill=0)
        x += patch + 8
        # fine lines: 1, 2 and 3 dots wide, then small text
        for lw in (1, 2, 3):
            d.rectangle((x, y0 + 2, x + lw - 1, y1 - 2), fill=0)
            x += lw + 4
        d.text((x + 2, (y0 + y1) // 2), "Aa8", font=small, fill=0, anchor="lm")
    else:
        y, x0, x1 = gap + 4, 2, w - 3
        d.text(((x0 + x1) // 2, y), str(level), font=num_font, fill=0, anchor="ma")
        y += int(num_font.size * 1.15) + 4
        patch = int((h - y) * 0.42)
        d.rectangle((x0 + 2, y, x1 - 2, y + patch), fill=0)
        y += patch + 8
        for lw in (1, 2, 3):
            d.rectangle((x0 + 2, y, x1 - 2, y + lw - 1), fill=0)
            y += lw + 4
        d.text(((x0 + x1) // 2, y + 2), "Aa8", font=small, fill=0, anchor="ma")
    return tile


def darkness_test(key: str, rotation: int, center: int) -> tuple[Image.Image, str, list[int]]:
    """Printer-layout page with one strip per level along the feed.

    Returns (page, vendor text for supvan-cups, levels). Each strip's
    content is drawn in reading orientation and turned with the calibration
    rotation, so numbers read correctly however the roll is fed. A blank
    lead-in comes first so the head's warm-up doesn't flatter strip 1.
    """
    cw, ch = canvas_dots(key)
    pw, ph = (cw, ch) if rotation in (0, 180) else (ch, cw)
    pw = min(pw, PRINTHEAD_DOTS)
    feed_mm = ph / DOTS_PER_MM
    levels = darkness_levels(center, feed_mm)
    lead = LEAD_IN_MM * DOTS_PER_MM
    strip = (ph - lead) // len(levels)
    rows = [strip] * len(levels)
    rows[-1] += ph - lead - strip * len(levels)
    page = Image.new("L", (pw, ph), 255)
    y = lead
    for level, r in zip(levels, rows):
        tw, th = (pw, r) if rotation in (0, 180) else (r, pw)
        tile = _strip_tile(tw, th, level)
        if rotation:
            tile = tile.rotate(-rotation, expand=True)
        page.paste(tile, (0, y))
        y += r
    bands = ",".join([f"{center}:{lead}"] + [f"{lv}:{r}" for lv, r in zip(levels, rows)])
    return page, f"supvan:density-bands={bands}", levels


# --------------------------------------------------------------------------
# PWG raster (PWG 5102.4), black_1: 1 bit per pixel, 1 = ink


def _encode_line(row: bytes) -> bytes:
    out = bytearray()
    i, n = 0, len(row)
    while i < n:
        j = i + 1
        while j < n and row[j] == row[i] and j - i < 128:
            j += 1
        if j - i >= 2:
            out += bytes((j - i - 1, row[i]))
            i = j
            continue
        k = i + 1
        while k < n and k - i < 128 and not (k + 1 < n and row[k] == row[k + 1]):
            k += 1
        if k - i == 1:
            out += bytes((0, row[i]))
        else:
            out += bytes((257 - (k - i),)) + row[i:k]
        i = k
    return bytes(out)


def _header(width: int, height: int) -> bytes:
    bpl = (width + 7) // 8
    h = bytearray(1796)
    h[0:9] = b"PwgRaster"

    def u32(off, v):
        struct.pack_into(">I", h, off, v)

    u32(276, DPI)  # HWResolution
    u32(280, DPI)
    u32(340, 1)  # NumCopies
    u32(352, round(width * 72 / DPI))  # PageSize (points)
    u32(356, round(height * 72 / DPI))
    u32(372, width)
    u32(376, height)
    u32(384, 1)  # BitsPerColor
    u32(388, 1)  # BitsPerPixel
    u32(392, bpl)  # BytesPerLine
    u32(396, 0)  # ColorOrder: chunky
    u32(400, 3)  # ColorSpace: black (K) — 1 = ink
    u32(420, 1)  # NumColors
    return bytes(h)


# Darkness: the printer's density 1-15 travels as cupsCompression 1-100 (the
# CUPS label-driver convention supvan-cups reads; 0 = printer default).
DARKNESS_LEVELS = range(1, 16)


def darkness_header_value(level: int | None) -> int:
    """Density level 1-15 -> cupsCompression 1-100 (0 = printer default)."""
    if not level:
        return 0
    return round(max(1, min(15, int(level))) * 100 / 15)


# Per-page vendor text (supvan-cups patch 4) goes into PWG VendorData from
# offset 580, in 64-byte NUL-terminated slots (63 characters each).
VENDOR_TEXT_OFFSET = 580
VENDOR_SLOT = 64


def _set_vendor_text(h: bytearray, text: str) -> None:
    data = text.encode("ascii")
    slots = [data[i:i + VENDOR_SLOT - 1] for i in range(0, len(data), VENDOR_SLOT - 1)]
    if len(slots) > 16:
        raise ValueError("vendor text too long")
    for i, chunk in enumerate(slots):
        off = VENDOR_TEXT_OFFSET + i * VENDOR_SLOT
        h[off:off + len(chunk)] = chunk
    # VendorLength covers VendorData (starts at 516) up to the end of our text.
    struct.pack_into(">I", h, 512, VENDOR_TEXT_OFFSET - 516 + len(slots) * VENDOR_SLOT)


def pwg_document(pages: list[Image.Image], darkness: int | None = None,
                 vendor: list[str | None] | None = None) -> bytes:
    """Encode printer-layout bilevel 'L' pages (0 = ink) as PWG black_1.

    darkness: density level 1-15 for every page (None = printer default).
    vendor: optional per-page vendor text, e.g. supvan:density-bands=…
    """
    out = bytearray(b"RaS2")
    dark = darkness_header_value(darkness)
    for i, page in enumerate(pages):
        ink = page.point(lambda v: 255 if v < 128 else 0).convert("1")
        width, height = ink.size
        bpl = (width + 7) // 8
        data = ink.tobytes()  # MSB first, rows padded to bytes, set bit = 255 = ink
        header = bytearray(_header(width, height))
        struct.pack_into(">I", header, 404, dark)  # cupsCompression = darkness
        if vendor and i < len(vendor) and vendor[i]:
            _set_vendor_text(header, vendor[i])
        out += header
        y = 0
        while y < height:
            row = data[y * bpl : (y + 1) * bpl]
            repeat = 1
            while (y + repeat < height and repeat < 256
                   and data[(y + repeat) * bpl : (y + repeat + 1) * bpl] == row):
                repeat += 1
            out.append(repeat - 1)
            out += _encode_line(row)
            y += repeat
    return bytes(out)


def preview_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
