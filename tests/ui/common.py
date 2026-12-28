# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Shared settings for the browser tests. tests/run_tests.sh sets them; to
run one test by hand, start the test setup the same way and export:

  SB_URL       Stickerbox, e.g. http://localhost:18080
  SB_KEY_FILE  file with an API key (scripts use it to queue prints)
  SB_IPP       the mock printer's IPP address (ipp://localhost:18631/ipp/print/supvan_mock)
  SB_SHOTS     folder for screenshots (default /tmp/ls-shots)
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent                       # the stickerbox package
APP = PKG / "app"
ADMIN = PKG / "tools" / "stickerbox-admin"
BASE = os.environ.get("SB_URL", "http://localhost:18080").rstrip("/")
HOST = urlsplit(BASE).hostname or "localhost"
PORT = urlsplit(BASE).port or 80
IPP = os.environ.get("SB_IPP", "ipp://localhost:18631/ipp/print/supvan_mock")
SHOTS = Path(os.environ.get("SB_SHOTS", "/tmp/ls-shots"))
SHOTS.mkdir(parents=True, exist_ok=True)
FIXTURES = Path(os.environ.get("SB_FIXTURES", "/tmp/ls-fixtures"))
sys.path.insert(0, str(APP))


def key() -> str:
    return Path(os.environ.get("SB_KEY_FILE", "/tmp/sb-state/test.key")).read_text().strip()


def fixture(name: str) -> str:
    """PDFs for the upload tests, made on first use: 'label.pdf' (one 40x30 mm
    page) and 'a4.pdf' (one A4 page with a frame and text)."""
    from PIL import Image, ImageDraw
    FIXTURES.mkdir(parents=True, exist_ok=True)
    path = FIXTURES / name
    if not path.exists():
        if name == "label.pdf":
            img = Image.new("L", (320, 240), 255)           # 40 x 30 mm at 203 dpi
            d = ImageDraw.Draw(img)
            d.rectangle((8, 8, 311, 231), outline=0, width=4); d.text((40, 100), "PLA 1.75 mm", fill=0)
            img.save(path, resolution=203)
        elif name == "a4.pdf":
            img = Image.new("L", (1240, 1754), 255)         # A4 at 150 dpi
            d = ImageDraw.Draw(img)
            d.rectangle((60, 60, 1179, 1693), outline=0, width=6); d.text((200, 800), "A4 test page", fill=0)
            img.save(path, resolution=150)
        else:
            raise ValueError(name)
    return str(path)


RESULTS: list[bool] = []


def check(name: str, cond, extra="") -> bool:
    """One check: printed as "ok" or "BAD" (the test runner looks for BAD)."""
    RESULTS.append(bool(cond))
    print(("ok " if cond else "BAD"), name, extra, flush=True)
    return bool(cond)


def finish(errors=()) -> None:
    """End a test: browser console errors count as a failure; exit code 1
    when any check failed."""
    check("no errors in the browser console", not errors, str(list(errors))[:300])
    sys.exit(0 if all(RESULTS) else 1)
