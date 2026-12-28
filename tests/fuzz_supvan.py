# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Throw hostile and malformed documents at a (mock) supvan-printer-app.

Every case must end with the server still answering, the job in a terminal
state (or refused up front), and memory staying bounded.
Usage: python3 fuzz_supvan.py <server pid>   (mock server on port 18631)
"""
import os
import random
import struct
import sys
import time
import threading
import urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import ipp, raster
from PIL import Image

URI = "ipp://127.0.0.1:18631/ipp/print/supvan_mock"
HTTP = "http://127.0.0.1:18631/ipp/print/supvan_mock"
PID = int(sys.argv[1])
random.seed(7)


def rss_mb():
    for line in open(f"/proc/{PID}/status"):
        if line.startswith("VmRSS"):
            return int(line.split()[1]) // 1024
    return -1


def header(w, h, bpp=1, bpl=None, copies=1, space=3, vendor=b""):
    hd = bytearray(1796)
    hd[0:9] = b"PwgRaster"
    u = lambda o, v: struct.pack_into(">I", hd, o, v & 0xFFFFFFFF)
    u(276, 203); u(280, 203); u(340, copies)
    u(352, w * 72 // 203); u(356, h * 72 // 203)
    u(372, w); u(376, h); u(384, 1 if bpp == 1 else 8); u(388, bpp)
    u(392, bpl if bpl is not None else (w * bpp + 7) // 8)
    u(400, space); u(420, 1 if bpp != 24 else 3)
    if vendor:
        hd[580:580 + len(vendor)] = vendor[:1796 - 580]
        u(512, len(vendor) + 64)
    return bytes(hd)


def blank_lines(w, h, bpp=1, value=0):
    """Run-length data for h identical lines (256 lines per record)."""
    unit = 3 if bpp == 24 else 1          # PWG runs count pixels for 24 bpp
    left = w if bpp == 24 else (w * bpp + 7) // 8
    line = bytearray()
    while left:
        n = min(128, left)
        line += bytes((n - 1,)) + bytes((value,)) * unit
        left -= n
    out = bytearray()
    while h > 0:
        r = min(256, h)
        out.append(r - 1)
        out += line
        h -= r
    return bytes(out)


def doc(*pages):
    return b"RaS2" + b"".join(pages)


def label(i=0):
    return raster.to_printer_layout(Image.new("L", raster.canvas_dots("40x30"), 255), 0)


def wait(jid, timeout=40):
    t = time.time()
    while time.time() - t < timeout:
        j = ipp.get_job(URI, jid)
        if j["state"] in ("completed", "aborted", "canceled"):
            return j
        time.sleep(0.25)
    return ipp.get_job(URI, jid)


def alive():
    try:
        ipp.get_printer_attributes(URI, ["printer-state"], timeout=5)
        return True
    except Exception as e:
        print("   !! server not answering:", e)
        return False


results = []


def case(name, body, fmt="image/pwg-raster", expect=("completed", "aborted", "refused")):
    t = time.time()
    try:
        jid = ipp.print_job(URI, body, name, fmt=fmt)
        j = wait(jid)
        outcome, msg = j["state"], j["message"]
    except Exception as e:
        outcome, msg = "refused", str(e)[:120]
    ok = outcome in expect and alive()
    results.append(ok)
    print(f"{'ok ' if ok else 'BAD'} {name:42s} {outcome:9s} {time.time()-t:5.1f}s rss={rss_mb()}MB  {msg[:90]}")


good = raster.pwg_document([label()])
print("baseline rss", rss_mb(), "MB")
case("valid label", good, expect=("completed",))
case("bomb 8000x16000 8bpp", doc(header(8000, 16000, 8) + blank_lines(8000, 16000, 8)), expect=("aborted", "refused"))
case("bomb 4000x2e9 1bpp", doc(header(4000, 2_000_000_000) + blank_lines(4000, 4096)), expect=("aborted", "refused"))
case("width 2^32-1", doc(header(0xFFFFFFFF, 10, 1, 0xFFFFFFFF)), expect=("aborted", "refused"))
case("16 bpp", doc(header(320, 240, 16) + blank_lines(320, 240, 16)), expect=("aborted", "refused"))
case("bpl too short", doc(header(320, 240, 1, 10) + blank_lines(80, 240)), expect=("aborted", "refused"))
case("bpl huge", doc(header(320, 240, 1, 1 << 30)), expect=("aborted", "refused"))
case("zero height", doc(header(320, 0)), expect=("aborted", "refused", "completed"))
case("truncated data", doc(header(320, 240) + blank_lines(320, 10)), expect=("aborted", "refused"))
case("header only, no data", doc(header(320, 240)), expect=("aborted", "refused"))
case("bad sync word", b"XXXX" + good[4:], expect=("aborted", "refused"))
case("random bytes as PWG", os.urandom(50_000), expect=("aborted", "refused"))
case("empty document", b"", expect=("aborted", "refused", "completed"))
case("random bytes as JPEG", os.urandom(50_000), fmt="image/jpeg", expect=("aborted", "refused"))
case("unknown format (valid raster)", good, fmt="application/x-evil", expect=("aborted", "refused", "completed"))
case("copies 100000 in header", doc(header(320, 240, copies=100000) + blank_lines(320, 240)),
     expect=("completed", "aborted"))
case("2100 tiny pages", doc(*[header(320, 8) + blank_lines(320, 8)] * 2100), expect=("aborted", "refused"))
case("3 pages x 999 copies (label cap)", doc(*[header(320, 240, copies=999) + blank_lines(320, 240)] * 3), expect=("aborted", "refused"))
case("600 pages (chunked runs)", doc(*[header(320, 240) + blank_lines(320, 240)] * 600), expect=("completed",))
case("mixed page sizes", doc(header(320, 240) + blank_lines(320, 240),
                              header(384, 640) + blank_lines(384, 640),
                              header(200, 100) + blank_lines(200, 100)), expect=("completed",))
case("sGray 8bpp label", doc(header(320, 240, 8, space=18) + blank_lines(320, 240, 8, 0xFF)), expect=("completed",))
case("24 bpp label", doc(header(320, 240, 24, space=19) + blank_lines(320, 240, 24, 0xFF)), expect=("completed",))
case("A4 600dpi sheet (fit path)", doc(header(4960, 7016, 1) + blank_lines(4960, 7016)), expect=("completed",))
case("garbage vendor data", doc(header(320, 240, vendor=os.urandom(1000)) + blank_lines(320, 240)), expect=("completed",))
case("hostile density bands", doc(header(320, 240, vendor=b"supvan:density-bands=" + b"15:65535," * 100) + blank_lines(320, 240)),
     expect=("completed", "aborted"))
case("bands of 0 rows", doc(header(320, 240, vendor=b"supvan:density-bands=3:0,4:0,99:-1") + blank_lines(320, 240)),
     expect=("completed", "aborted"))
for n in range(30):
    b = bytearray(good)
    for _ in range(random.randint(1, 40)):
        b[random.randrange(len(b))] = random.randrange(256)
    case(f"bit-flipped valid doc #{n}", bytes(b), expect=("completed", "aborted", "refused"))

# Raw protocol abuse.
def post(body, ctype="application/ipp"):
    req = urllib.request.Request(HTTP, data=body, headers={"Content-Type": ctype})
    try:
        return urllib.request.urlopen(req, timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return str(e)[:60]

for name, body in [("garbage IPP", os.urandom(3000)), ("empty IPP", b""),
                   ("IPP header only", b"\x02\x00\x00\x02\x00\x00\x00\x01"),
                   ("3 MB body", os.urandom(3 << 20)),
                   ("deep attr nesting", b"\x02\x00\x00\x02\x00\x00\x00\x01" + b"\x01" + b"\x34\x00\x01a\x00\x00" * 20000 + b"\x03")]:
    code = post(body)
    ok = alive()
    results.append(ok)
    print(f"{'ok ' if ok else 'BAD'} raw: {name:37s} HTTP {code}  rss={rss_mb()}MB")

# Requests a web page could make a browser send (patch 21): refused before
# the IPP parser; IPP clients (application/ipp, local host name) still pass.
BASE = HTTP.rsplit("/ipp/", 1)[0]
def http(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=headers or {})
    try:
        return urllib.request.urlopen(req, timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return str(e)[:60]
IPP_PATH = "/ipp/print/supvan_mock"
for name, method, path, body, headers, want in [
        ("text/plain print (no preflight)", "POST", IPP_PATH, good, {"Content-Type": "text/plain"}, 415),
        ("form-encoded print", "POST", IPP_PATH, good, {"Content-Type": "application/x-www-form-urlencoded"}, 415),
        ("print from another site", "POST", IPP_PATH, good, {"Content-Type": "application/ipp", "Origin": "http://evil.example"}, 403),
        ("print with origin null", "POST", IPP_PATH, good, {"Content-Type": "application/ipp", "Origin": "null"}, 403),
        ("rebinding: public host name", "POST", IPP_PATH, good, {"Content-Type": "application/ipp", "Host": "evil.example:18631"}, 421),
        ("rebinding: read the index", "GET", "/", None, {"Host": "evil.example"}, 421),
        ("media form (off)", "GET", "/media/supvan_mock", None, {}, 404),
        ("media form post (off)", "POST", "/media/supvan_mock", b"width_mm=40&height_mm=30",
         {"Content-Type": "application/x-www-form-urlencoded", "Origin": "http://evil.example"}, 403),
        ("index under a .local name", "GET", "/", None, {"Host": "labels.local:18631"}, 200)]:
    code = http(method, path, body, headers)
    ok = code == want and alive()
    results.append(ok)
    print(f"{'ok ' if ok else 'BAD'} web page: {name:32s} HTTP {code} (want {want})")

# Flood: many jobs at once — some get refused, the server stays up.
ids, refused = [], 0
def submit():
    global refused
    try:
        ids.append(ipp.print_job(URI, raster.pwg_document([label()] * 3), "flood"))
    except Exception:
        refused += 1
th = [threading.Thread(target=submit) for _ in range(60)]
[t.start() for t in th]; [t.join() for t in th]
states = [wait(j, 120)["state"] for j in ids]
msgs = {ipp.get_job(URI, j)["message"] for j in ids if ipp.get_job(URI, j)["state"] != "completed"}
ok = alive() and all(s in ("completed", "aborted") for s in states)
results.append(ok)
print(f"{'ok ' if ok else 'BAD'} flood 60 jobs: {states.count('completed')} completed, "
      f"{states.count('aborted')} aborted, {refused} refused  rss={rss_mb()}MB  {list(msgs)[:2]}")
# Info server: odd request lines.
import socket
INFO = int(os.environ.get("SUPVAN_INFO_PORT", "8632"))
def info_raw(line):
    try:
        with socket.create_connection(("127.0.0.1", INFO), timeout=10) as c:
            c.sendall(line)
            return c.recv(4096).split(b"\r\n", 1)[0].decode(errors="replace")
    except OSError as e:
        return f"error {e}"
for name, line in [("binary junk", b"POST /job/skip?\xff\xfe\x00 HTTP/1.1\r\n\r\n"),
                   ("5000-char path", b"GET /" + b"a" * 5000 + b" HTTP/1.1\r\n\r\n"),
                   ("skip with huge numbers", b"POST /job/skip?id=1&from=99999999999999999999&count=1 HTTP/1.1\r\n\r\n"),
                   ("skip with negative id", b"POST /job/skip?id=-1&from=0&count=1 HTTP/1.1\r\n\r\n")]:
    status = info_raw(line)
    ok = alive() and not status.startswith("error")
    results.append(ok)
    print(f"{'ok ' if ok else 'BAD'} info: {name:36s} {status}")
print(f"\n{sum(results)}/{len(results)} cases ok, final rss {rss_mb()} MB")

import sys as _sys
_sys.exit(0 if all(results) else 1)
