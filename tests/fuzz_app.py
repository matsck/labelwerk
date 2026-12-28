# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Attack Stickerbox's HTTP API (dev setup: port 18080, STICKERBOX_STATE=/tmp/ls). Every response must be a deliberate one
(2xx/4xx with a JSON error) — never a 500, a hang or a dead server."""
import base64, io, json, os, random, secrets, struct, subprocess, sys, time, zlib
import http.client
from PIL import Image

HOST, PORT = "localhost", 18080
random.seed(3)
results = []

# Access: a key for the requests below, and a known password so the auth
# checks can log in like a browser (the dev state is changed accordingly).
STATE = os.environ.get("STICKERBOX_STATE", "/tmp/ls")
ADMIN = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "stickerbox-admin"),
         "--state", STATE]
subprocess.run(ADMIN + ["setup"], check=True, capture_output=True)
KEY = subprocess.run(ADMIN + ["key", "create", "fuzz"], check=True, capture_output=True, text=True).stdout.split()[-1]
PASSWORD = "fz-" + secrets.token_hex(8)
subprocess.run(ADMIN + ["password", "--stdin"], input=PASSWORD + "\n", check=True, capture_output=True, text=True)
subprocess.run(ADMIN + ["login", "on"], check=True, capture_output=True)


def req(method, path, body=None, headers=None, raw=False, src=None, full=False):
    """src: a 127.0.0.x source address, so the failed-attempt limits of one
    attack group don't block the others. headers values None = leave out."""
    h = {"X-Stickerbox": "1", "Host": f"localhost:{PORT}", "Authorization": f"Bearer {KEY}"}
    h.update(headers or {})
    h = {k: v for k, v in h.items() if v is not None}
    if body is not None and not raw:
        body = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c = http.client.HTTPConnection(HOST, PORT, timeout=120, source_address=(src, 0) if src else None)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        j = json.loads(data)
    except ValueError:
        j = None
    if full:
        return r.status, j, data, r
    return r.status, j, data


def check(name, status, j, ok_codes, data=b""):
    alive = req("GET", "/api/settings")[0] == 200
    good = status in ok_codes and alive and status != 500
    results.append(good)
    msg = (j or {}).get("error", "") if isinstance(j, dict) else data[:80]
    print(f"{'ok ' if good else 'BAD'} {name:46s} {status}  {str(msg)[:95]}")


def png(w, h, color=255):
    b = io.BytesIO(); Image.new("L", (w, h), color).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def png_bomb(w, h):
    """A valid PNG header claiming w x h with a tiny zlib stream."""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    raw = zlib.compress(b"\x00" * 1000, 9)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(data).decode()


def multipart(fields, files):
    bnd = "----fuzz" + os.urandom(6).hex()
    out = b""
    for k, v in fields.items():
        out += f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    for k, (fn, data) in files.items():
        out += (f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{fn}\"\r\n"
                f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + b"\r\n"
    out += f"--{bnd}--\r\n".encode()
    return out, {"Content-Type": f"multipart/form-data; boundary={bnd}"}


# ---- request plumbing ------------------------------------------------------
JUNK = [None, 1, -1, 2**70, 1.5, float("nan") if False else 1e308, "x", "", [], {}, [1, 2], {"a": 1},
        True, "40x30", "9" * 400, ["40x30"] * 50]
ENDPOINTS = [("PUT", "/api/settings"), ("POST", "/api/print"), ("POST", "/api/test-print"),
             ("POST", "/api/darkness-test"), ("POST", "/api/batch/print"), ("POST", "/api/templates"),
             ("POST", "/api/uploads/" + "0" * 32 + "/print"), ("PUT", "/api/queue-paused"),
             ("POST", "/api/queue/" + "0" * 32 + "/move"), ("POST", "/api/queue-clear"),
             ("PUT", "/api/printers/supvan_mock/roll"), ("PUT", "/api/printers/nope/roll")]
FIELDS = ["size", "sizes", "rotation", "darkness", "labels", "copies", "png", "name", "items",
          "elements", "id", "thumbnail", "pages", "render", "mode", "paused", "where",
          "printer", "queue_mode", "run_labels"]
bad = 0
for method, path in ENDPOINTS:
    for body in [None, [], 5, "str", {"size": None}]:
        s, j, d = req(method, path, body)
        bad += s == 500
    for _ in range(60):
        body = {f: random.choice(JUNK) for f in random.sample(FIELDS, random.randint(1, 6))}
        if random.random() < .5:
            body["size"] = "40x30"
        s, j, d = req(method, path, body)
        if s == 500:
            bad += 1
            print("   500 on", method, path, json.dumps(body)[:150], j)
for path in ("/api/print", "/api/templates", "/api/batch/print"):
    s, j, d = req("POST", path, b"[" * 100000, raw=True)   # parser recursion
    bad += s == 500
s, j, d = req("GET", "/api/log?app_after=abc"); bad += s == 500
s, j, d = req("GET", "/api/log?printer_after=99999999999999999999"); bad += s == 500
s, j, d = req("POST", "/api/print", b"{not json", raw=True)
bad += s == 500
results.append(bad == 0)
print(f"{'ok ' if bad == 0 else 'BAD'} random typed junk on {len(ENDPOINTS)} endpoints ({len(ENDPOINTS)*65} requests)  500s: {bad}")

s, j, d = req("GET", "/api/geometry/40x30?rotation=abc"); check("geometry rotation=abc", s, j, (400,))
s, j, d = req("GET", "/api/geometry/inf"); check("geometry size=inf", s, j, (400,))
s, j, d = req("GET", "/api/geometry/40x30?rotation=45"); check("geometry rotation=45", s, j, (400,))

# ---- cross-site / rebinding -------------------------------------------------
# A browser session (cookie) must carry the app header; a key needn't.
_, _, _, r = req("POST", "/api/auth/login", {"password": PASSWORD}, headers={"Authorization": None}, full=True)
COOKIE = (r.getheader("Set-Cookie") or "").split(";")[0]
s, j, d = req("POST", "/api/test-print", {"size": "40x30"}, headers={"X-Stickerbox": None, "Authorization": None, "Cookie": COOKIE})
check("POST with session, without app header (CSRF)", s, j, (403,), d)
s, j, d = req("PUT", "/api/queue-paused", {"paused": False}, headers={"X-Stickerbox": None})
check("POST with key, without app header (allowed)", s, j, (200,), d)
for host in ["evil.example.com", "labels.local.evil.com", "attacker.com:80", "1.2.3.4.nip.io"]:
    s, j, d = req("GET", "/api/templates", headers={"Host": host})
    check(f"Host: {host} (rebinding)", s, j, (421,), d)
for host in ["localhost:18080", "labels.local", "192.168.1.50", "[::1]:18080", "labelvm", "printer.lan"]:
    s, j, d = req("GET", "/api/settings", headers={"Host": host})
    check(f"Host: {host} (allowed)", s, j, (200,), d)
s, j, d = req("GET", "/")
hdr_ok = True  # headers checked separately below
c = http.client.HTTPConnection(HOST, PORT); c.request("GET", "/", headers={"Host": "localhost"}); r = c.getresponse(); r.read()
csp = r.getheader("Content-Security-Policy") or ""
good = "script-src" not in csp and "default-src 'self'" in csp and r.getheader("X-Frame-Options") == "DENY"
results.append(good); print(f"{'ok ' if good else 'BAD'} security headers on /  CSP={csp[:60]}…")

# ---- images -----------------------------------------------------------------
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": png_bomb(60000, 60000), "copies": 1}]})
check("PNG claiming 60000x60000", s, j, (400,))
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": png_bomb(1000, 1000), "copies": 1}]})
check("PNG 3x the label size", s, j, (400,))
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": "data:image/png;base64,iVBORw0KGgo=", "copies": 1}]})
check("truncated PNG", s, j, (400,))
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": "data:image/png;base64,!!!", "copies": 1}]})
check("non-base64 PNG", s, j, (400,))
gif = io.BytesIO(); Image.new("L", (320, 240)).save(gif, "GIF")
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": "data:image/png;base64," + base64.b64encode(gif.getvalue()).decode()}]})
check("GIF posing as label PNG", s, j, (400,))
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": png(320, 240), "copies": 1}] * 301})
check("301 label entries", s, j, (400,))
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": "x", "copies": 100}] * 4})
check("400 labels refused before decoding", s, j, (400,))
s, j, d = req("POST", "/api/print", {"size": "40x30", "labels": [{"png": png(320, 240), "copies": "1e9"}]})
check("copies '1e9'", s, j, (400,))

# Big print: 100 noisy 50x80 labels (>2 MB raster) -> split into several jobs.
noisy = []
for i in range(100):
    im = Image.frombytes("L", (400, 640), os.urandom(400 * 640)).point(lambda v: 255 if v > 127 else 0)
    b = io.BytesIO(); im.save(b, "PNG"); noisy.append({"png": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode(), "copies": 1})
req("PUT", "/api/queue-paused", {"paused": False})  # the junk phase may have paused it
req("POST", "/api/queue-clear")
for q in (req("GET", "/api/queue")[1] or {}).get("pending", []):
    req("POST", f"/api/queue/{q['id']}/cancel")       # junk-phase test prints
s, j, d = req("POST", "/api/print", {"size": "50x80", "labels": noisy})
item = (j or {}).get("queued") or {}
check(f"100 noisy 50x80 labels -> one queue entry in {item.get('parts')} parts", s, j, (200,))
for _ in range(240):
    st = req("GET", f"/api/queue/{item.get('id')}")[1] or {}
    if st.get("state") in ("done", "failed", "canceled", "interrupted"):
        break
    time.sleep(0.5)
ok = st.get("state") == "done" and st.get("parts", 0) >= 2
results.append(ok); print(f"{'ok ' if ok else 'BAD'}   printed: {st.get('state')} ({st.get('parts_done')}/{st.get('parts')} parts)")

# ---- uploads ----------------------------------------------------------------
def upload(name, data, size="40x30"):
    body, h = multipart({"size": size}, {"file": (name, data)})
    return req("POST", "/api/uploads", body, headers=h, raw=True)

eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 100\n(pwned) print\n"
s, j, d = upload("x.eps", eps); check("EPS (would run Ghostscript)", s, j, (400,))
tif = io.BytesIO(); Image.new("L", (10, 10)).save(tif, "TIFF")
s, j, d = upload("x.tif", tif.getvalue()); check("TIFF (not offered)", s, j, (400,))
bomb = base64.b64decode(png_bomb(30000, 30000).split(",")[1])
s, j, d = upload("bomb.png", bomb); check("upload PNG bomb 900 MP", s, j, (400,))
s, j, d = upload("../../etc/passwd\x00.png", base64.b64decode(png(50, 50).split(",")[1]))
check("path-traversal file name", s, j, (200,))
print("      stored name:", (j or {}).get("name"))
uid = (j or {}).get("id")
s, j, d = upload("junk.pdf", b"%PDF-1.7\n" + os.urandom(5000)); check("broken PDF", s, j, (400,))
huge = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[" + \
       b" ".join(b"3 0 R" for _ in range(100)) + b"]/Count 100>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 2000 2000]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"
s, j, d = upload("area.pdf", huge); check("PDF 100 pages of 700x700 mm", s, j, (400,))
if uid:
    s, j, d = req("POST", f"/api/uploads/{uid}/print", {"size": "40x30", "copies": "abc"}); check("upload print copies='abc'", s, j, (400,))
    s, j, d = req("POST", f"/api/uploads/{uid}/print", {"size": "40x30", "copies": [1], "pages": [{"rotate": "x"}]}); check("upload print rotate='x'", s, j, (400,))
    s, j, d = req("GET", f"/api/uploads/{uid}/pages/1.png?size=40x30&rotate=1e99"); check("preview rotate=1e99", s, j, (400,), d)
    s, j, d = req("GET", f"/api/uploads/{uid}/pages/99.png?size=40x30"); check("preview page 99", s, j, (404,), d)
    s, j, d = req("POST", "/api/batch/print", {"size": "40x30", "items": [{"id": uid, "copies": [100]}] * 4}); check("batch 4x100 labels", s, j, (400,))
    s, j, d = req("POST", "/api/batch/print", {"size": "40x30", "items": [{"id": uid}] * 51}); check("batch 51 files", s, j, (400,))
s, j, d = req("GET", "/api/uploads/..%2f..%2fetc"); check("upload id traversal", s, j, (404,), d)

# ---- queue ------------------------------------------------------------------
s, j, d = req("GET", "/api/queue"); check("queue listing", s, j, (200,), d)
s, j, d = req("POST", "/api/queue/..%2f..%2fetc/cancel"); check("queue id traversal", s, j, (404, 405), d)
s, j, d = req("POST", "/api/queue/" + "f" * 32 + "/retry"); check("unknown queue entry", s, j, (404,))
s, j, d = req("PUT", "/api/queue-paused", {"paused": 1}); check("paused=1 (not a boolean)", s, j, (400,))

# ---- templates ----------------------------------------------------------------
base = {"name": "t", "size": "40x30"}
for name, els, codes in [
    ("external image URL", [{"type": "image", "x": 0, "y": 0, "w": 10, "h": 10, "src": "https://evil.example/x.png"}], (400,)),
    ("javascript: src", [{"type": "image", "x": 0, "y": 0, "w": 10, "h": 10, "src": "javascript:alert(1)"}], (400,)),
    ("svg data src", [{"type": "image", "x": 0, "y": 0, "w": 10, "h": 10, "src": "data:image/svg+xml;base64,PHN2Zz4="}], (400,)),
    ("unknown element type", [{"type": "script"}], (400,)),
    ("NaN-ish coordinate", [{"type": "rect", "x": 1e300, "y": 0, "w": 1, "h": 1}], (400,)),
    ("string where number", [{"type": "text", "x": "0", "y": 0, "w": 1, "h": 1, "text": "a"}], (400,)),
    ("201 elements", [{"type": "rect", "x": 0, "y": 0, "w": 1, "h": 1}] * 201, (400,)),
    ("bad font", [{"type": "text", "x": 0, "y": 0, "w": 1, "h": 1, "font": "../../x"}], (400,)),
    ("extra fields dropped", [{"type": "text", "x": 0, "y": 0, "w": 1, "h": 1, "text": "ok", "onclick": "x", "__proto__": {"a": 1}}], (200,)),
]:
    s, j, d = req("POST", "/api/templates", {**base, "elements": els}); check(f"template: {name}", s, j, codes)
    if s == 200:
        t = req("GET", f"/api/templates/{j['id']}")[1]
        print("      stored element:", t["elements"])
s, j, d = req("POST", "/api/templates", {**base, "name": "\x00\x1b[31mred" + "n" * 500, "elements": []})
check("template: control chars + long name", s, j, (200,))
print("      stored name:", repr((j or {}).get("name")))
s, j, d = req("GET", "/api/templates/" + "a" * 32); check("missing template", s, j, (404,), d)

# ---- template export / import ---------------------------------------------------
def imp(data, **kw):
    return req("POST", "/api/templates/import", {"data": data, **kw})
T = lambda name, text="A": {"name": name, "size": "40x30", "elements": [{"type": "text", "x": 1, "y": 1, "w": 100, "h": 40, "text": text}]}
for t in (T("Export me"), T("Other one", "B")):
    req("POST", "/api/templates", t)
s, j, d = req("GET", "/api/templates/export")
check("export all", s, j, (200,), d)
exp = j if isinstance(j, dict) else {}
results.append(exp.get("format") == "stickerbox-templates" and exp.get("version") == 1
               and all("id" not in t for t in exp.get("templates", [])) and len(exp.get("templates", [])) >= 2)
print(f"{'ok ' if results[-1] else 'BAD'} export: our format, version 1, no ids")
s, j, d = imp(exp, check=True)
results.append(s == 200 and not j["new"] and not j["conflicts"] and "Export me" in j["same"])
print(f"{'ok ' if results[-1] else 'BAD'} import of an unchanged export: everything 'already here'")
changed = json.loads(json.dumps(exp))
for t in changed["templates"]:
    if t["name"] == "Export me":
        t["elements"][0]["text"] = "changed"
changed["templates"].append(T("Brand new", "N"))
before = len(req("GET", "/api/templates")[1])
s, j, d = imp(changed)
results.append(s == 200 and j["checked"] and j["conflicts"] == ["Export me"] and j["new"] == ["Brand new"]
               and len(req("GET", "/api/templates")[1]) == before)
print(f"{'ok ' if results[-1] else 'BAD'} import with a name clash and no choice: asks, writes nothing")
s, j, d = imp(changed, conflict="keep")
names = [t["name"] for t in req("GET", "/api/templates")[1]]
results.append(s == 200 and j["imported"] == 2 and "Export me (2)" in names and "Brand new" in names)
print(f"{'ok ' if results[-1] else 'BAD'} keep both: the imported one is renamed “… (2)”")
changed["templates"][-1]["elements"][0]["text"] = "N2"
s, j, d = imp(changed, conflict="replace")
tid = next(t["id"] for t in req("GET", "/api/templates")[1] if t["name"] == "Export me")
text = req("GET", f"/api/templates/{tid}")[1]["elements"][0]["text"]
results.append(s == 200 and j["replaced"] == 2 and text == "changed" and len(req("GET", "/api/templates")[1]) == before + 2)
print(f"{'ok ' if results[-1] else 'BAD'} replace: existing templates get the imported design, same count")
changed["templates"][0]["elements"][0]["text"] = "again"
s, j, d = imp(changed, conflict="skip")
results.append(s == 200 and j["imported"] == 0 and j["replaced"] == 0)
print(f"{'ok ' if results[-1] else 'BAD'} skip: nothing changes")
s, j, d = req("GET", f"/api/templates/export?ids={tid}")
check("export one by id", s, j, (200,), d)
results.append(len((j or {}).get("templates", [])) == 1); print(f"{'ok ' if results[-1] else 'BAD'} ... exactly that one")
for q in ("ids=../../etc", "ids=" + "0" * 32, "ids=,,,", "ids=" + ",".join(["a" * 32] * 2000)):
    s, j, d = req("GET", f"/api/templates/export?{q}"); check(f"export {q[:30]}", s, j, (404,), d)
bad_files = [None, [], "x", 5, {}, {"format": "other"}, {"format": "stickerbox-templates"},
             {"format": "stickerbox-templates", "version": 2, "templates": [T("x")]},
             {"format": "stickerbox-templates", "version": "1", "templates": [T("x")]},
             {"format": "stickerbox-templates", "version": True, "templates": [T("x")]},
             {"format": "stickerbox-templates", "version": 1, "templates": []},
             {"format": "stickerbox-templates", "version": 1, "templates": "x"},
             {"format": "stickerbox-templates", "version": 1, "templates": [T("x")] * 501}]
for f in bad_files:
    s, j, d = imp(f, check=True); check(f"import file {json.dumps(f)[:40]}", s, j, (400,), d)
junk = {"format": "stickerbox-templates", "version": 1, "templates": [
    5, None, [], {"name": ""}, {"name": "x" * 500, "size": "40x30", "elements": []},
    {"name": "badsize", "size": "999x999", "elements": []},
    {"name": "badel", "size": "40x30", "elements": [{"type": "script", "x": 1}]},
    {"name": "badimg", "size": "40x30", "elements": [{"type": "image", "src": "http://evil.example/x.png"}]},
    {"name": "many", "size": "40x30", "elements": [{"type": "text", "text": "a"}] * 5000},
    {"name": "../../etc/passwd", "size": "40x30", "elements": [], "thumbnail": "javascript:alert(1)"},
    {"name": "\u202e<b>evil", "size": "40x30", "elements": [], "id": "../../x"}]}
s, j, d = imp(junk, check=True)
check("import file full of junk templates (check)", s, j, (200,), d)
results.append(s == 200 and j["invalid_count"] >= 8); print(f"{'ok ' if results[-1] else 'BAD'} ... unusable ones listed: {j and j.get('invalid_count')}")
s, j, d = imp(junk, conflict="keep")
check("import file full of junk templates (import)", s, j, (200,), d)
stored = [t["name"] for t in req("GET", "/api/templates")[1]]
results.append("../../etc/passwd" in stored and "<b>evil" in stored and not any("\u202e" in n for n in stored)
               and not os.path.exists(os.path.join(os.environ.get("STICKERBOX_STATE", "/tmp/ls"), "x.json")))
print(f"{'ok ' if results[-1] else 'BAD'} ... only the usable ones stored; names are just text (no paths, no direction overrides)")
for v in ("all", "", 1, None, ["keep"]):
    s, j, d = imp(changed, conflict=v); check(f"import conflict={v!r}", s, j, (400,), d) if v is not None else None
s, j, d = req("POST", "/api/templates/import", b'{"data": ' + b"[" * 100000 + b"}", raw=True)
check("import: deeply nested JSON", s, j, (400,), d)
s, j, d = req("POST", "/api/templates/import", b'{"data": "' + b"x" * (34 * 1024 * 1024) + b'"}', raw=True)
check("import: file over the limit", s, j, (413,), d)
for t in req("GET", "/api/templates")[1]:
    req("DELETE", f"/api/templates/{t['id']}")

# ---- settings file damage ------------------------------------------------------
sf = os.path.join(os.environ.get("STICKERBOX_STATE", "/tmp/ls"), "settings.json")
for content in ['{"sizes": "40x30", "rotation": [], "darkness": "x"}', "[1,2,3]", "{", "[" * 100000, '{"sizes": [1e999], "rotation": {"40x30": "abc"}}']:
    open(sf, "w").write(content)
    s, j, d = req("GET", "/api/settings"); check(f"settings.json = {content[:40]}", s, j, (200,), d)
    s, j, d = req("GET", "/api/status"); check("  ... /api/status still works", s, j, (200,), d)
os.remove(sf)

# ---- printers --------------------------------------------------------------
s, j, d = req("GET", "/api/printers"); check("printer list", s, j, (200,), d)
for name in ["../x", "a" * 70, "UPPER", "%00", "supvan_mock%2F..", "x%20y"]:
    s, j, d = req("PUT", f"/api/printers/{name}/roll", {"size": "40x30"}); check(f"roll size for printer {name[:20]!r}", s, j, (308, 400, 404, 405), d)
for size in ["40x30x1", "-1x5", "9999x1", "40x30\n", ["40x30"], {"a": 1}, 7, True]:
    s, j, d = req("PUT", "/api/printers/supvan_mock/roll", {"size": size}); check(f"roll size {str(size)[:16]!r}", s, j, (400, 409), d)
for printer in ["nope", "../../etc", "A", "a" * 65, 7, ["supvan_mock"], {"x": 1}, True]:
    s, j, d = req("POST", "/api/test-print", {"size": "40x30", "printer": printer}); check(f"print to printer {str(printer)[:16]!r}", s, j, (400, 404), d)
for mode in ["both", "", None, 1, ["shared"]]:
    s, j, d = req("PUT", "/api/settings", {"queue_mode": mode}); check(f"queue mode {mode!r}", s, j, (400,), d)
for run in [-1, 51, 2**70, 1.5, "5x", "", True, None]:
    s, j, d = req("PUT", "/api/settings", {"run_labels": run}); check(f"run size {run!r}", s, j, (400,), d)
s, j, d = req("PUT", "/api/settings", {"run_labels": "5"}); check("run size '5' (numbers as text are read, like everywhere)", s, j, (200,), d)
pf = os.path.join(os.environ.get("STICKERBOX_STATE", "/tmp/ls"), "printers.json")
for content in ["{", "[]", '{"printers": []}', '{"printers": {"../x": {"size": "40x30"}, "supvan_mock": {"size": "40x30;rm", "label": 5}}}',
                '{"printers": {"supvan_mock": {"size": "40x30", "size_at": "yesterday", "label": "' + "\u202e" * 50 + '"}}}', "[" * 100000]:
    open(pf, "w").write(content)
    s, j, d = req("GET", "/api/printers"); check(f"printers.json = {content[:40]}", s, j, (200,), d)
    s, j, d = req("GET", "/api/status"); check("  ... /api/status still works", s, j, (200,), d)
os.remove(pf)
s, j, d = req("PUT", "/api/settings", {"queue_mode": "printer", "run_labels": 5}); check("queue settings back", s, j, (200,), d)

# ---- queue pictures --------------------------------------------------------
q = req("GET", "/api/queue")[1]
qid = next((i["id"] for i in q["pending"] + q["finished"] if i.get("previews")), None)
if qid:
    s, j, d = req("GET", f"/api/queue/{qid}/preview/1"); check("queue picture 1 is a PNG", s, j, (200,), d)
    results.append(d.startswith(b"\x89PNG")); print(f"{'ok ' if results[-1] else 'BAD'} ... starts with the PNG signature")
    for n in ("0", "13", "-1", "1.5", "99999999999999999999", "..%2F..%2Fitem.json"):
        s, j, d = req("GET", f"/api/queue/{qid}/preview/{n}"); check(f"queue picture {n[:22]}", s, j, (404,), d)
for bad in ("../../etc", "a" * 32, "%00"):
    s, j, d = req("GET", f"/api/queue/{bad}/preview/1"); check(f"queue picture of {bad[:20]}", s, j, (404,), d)

# ---- access: keys, sessions, password -----------------------------------------
def expect(name, status, ok_codes, extra=True):
    good = status in ok_codes and status != 500 and extra and req("GET", "/api/settings")[0] == 200
    results.append(good)
    print(f"{'ok ' if good else 'BAD'} {name:46s} {status}")

for method, path in ENDPOINTS + [("GET", "/api/status"), ("GET", "/api/queue"), ("GET", "/api/log"), ("GET", "/docs/technical.md")]:
    s, j, d = req(method, path, {}, headers={"Authorization": None}, src="127.0.0.2")
    expect(f"no credentials: {method} {path[:30]}", s, (401,))
for name, value in [("Bearer", "Bearer"), ("Bearer ", "Bearer "), ("Basic", "Basic Zm9vOmJhcg=="),
                    ("bearer lowercase", "bearer " + KEY), ("5000-char key", "Bearer ls_" + "A" * 5000),
                    ("key + junk", f"Bearer {KEY}x"), ("unicode", "Bearer ls_\u00e4\u00f6\u00fc" * 10),
                    ("two keys", f"Bearer {KEY}, Bearer {KEY}")]:
    try:
        s, j, d = req("GET", "/api/status", headers={"Authorization": value}, src="127.0.0.3")
    except (UnicodeEncodeError, ValueError):
        s = 401   # the client library refuses to send it at all
    expect(f"bad key header: {name}", s, (401, 429))
for name, cookie in [("random", "sb_session=" + secrets.token_urlsafe(32)), ("the key as cookie", "sb_session=" + KEY),
                     ("10 kB cookie", "sb_session=" + "x" * 10000), ("junk", "sb_session=\x7f;;=;"),
                     ("two cookies", f"sb_session=junk; {COOKIE}")]:
    try:
        s, j, d, r = req("GET", "/api/status", headers={"Authorization": None, "Cookie": cookie}, src="127.0.0.4", full=True)
    except ValueError:
        s, r = 401, None
    expect(f"forged cookie: {name}", s, (200, 401, 431) if name == "two cookies" else (400, 401, 431))
codes = [req("POST", "/api/auth/login", {"password": f"wrong-{i}-password"}, headers={"Authorization": None}, src="127.0.0.5")[0] for i in range(11)]
expect("11 wrong passwords: the 11th is refused", codes[-1], (429,), codes[:10] == [401] * 10)
s, j, d = req("POST", "/api/auth/login", {"password": PASSWORD}, headers={"Authorization": None}, src="127.0.0.5")
expect("... then the right one is refused too (blocked)", s, (429,))
s, j, d = req("POST", "/api/auth/login", {"password": PASSWORD}, headers={"Authorization": None}, src="127.0.0.6")
expect("right password from another address", s, (200,))
for name, body in [("password = number", {"password": 12345678}), ("password = list", {"password": ["a"] * 9}),
                   ("200 kB password", {"password": "p" * 200000}), ("nested", {"password": {"a": {"b": 1}}}),
                   ("no JSON", None)]:
    s, j, d = req("POST", "/api/auth/login", body, headers={"Authorization": None}, src="127.0.0.7")
    expect(f"login with {name}", s, (400, 401, 413))
for method, path, body in [("POST", "/api/auth/keys", {"name": "more"}), ("GET", "/api/auth/keys", None),
                           ("GET", "/api/auth/sessions", None), ("POST", "/api/auth/password", {"current": PASSWORD, "new": "x" * 12}),
                           ("POST", "/api/auth/sessions/end-others", {})]:
    s, j, d = req(method, path, body)
    expect(f"key can't manage access: {method} {path}", s, (403,))
s, j, d = req("POST", "/api/auth/keys", {"name": "temp"}, headers={"Authorization": None, "Cookie": COOKIE})
new_key = (j or {}).get("key", "")
expect("session creates a key", s, (200,), new_key.startswith("sb_"))
s2 = req("GET", "/api/status", headers={"Authorization": f"Bearer {new_key}"})[0]
kid = (j or {}).get("entry", {}).get("id", "")
req("DELETE", f"/api/auth/keys/{kid}", headers={"Authorization": None, "Cookie": COOKIE})
s3 = req("GET", "/api/status", headers={"Authorization": f"Bearer {new_key}"}, src="127.0.0.8")[0]
expect("new key works, revoked key doesn't", s3, (401,), s2 == 200)
for kid_ in ["../../auth.json", "k_" + "0" * 12, "k_ZZZZZZZZZZZZ", "x" * 300]:
    s, j, d = req("DELETE", f"/api/auth/keys/{kid_}", headers={"Authorization": None, "Cookie": COOKIE})
    expect(f"revoke key id {kid_[:20]}", s, (400, 404, 405))
s, j, d = req("POST", "/api/auth/keys", {"name": "\x00\u202e<b>" * 50}, headers={"Authorization": None, "Cookie": COOKIE})
expect("key name with control chars / markup", s, (200, 400), "<" not in str((j or {}).get("entry", {}).get("name", "")))
log = open(os.path.join(STATE, "events.log")).read() + open(os.path.join(STATE, "auth.json")).read()
expect("no password or key in events.log / auth.json", 200, (200,), PASSWORD not in log and KEY not in log and new_key not in log)
af = os.path.join(STATE, "auth.json"); saved = open(af).read()
for junk in ["{", "[]", '{"keys": "x", "login": false}', '{"keys": [{"id": "k_000000000000", "hash": "0", "kind": "app"}], "login": false}']:
    open(af, "w").write(junk)
    s = req("GET", "/api/status")[0]
    sl = req("POST", "/api/auth/login", {}, headers={"Authorization": None}, src="127.0.0.9")[0]
    results.append(s == 401 and sl in (401, 403)); print(f"{'ok ' if results[-1] else 'BAD'} damaged auth.json {junk[:30]!r}: closed ({s}, login {sl})")
open(af, "w").write(saved)
s, j, d = req("POST", "/api/auth/logout", {}, headers={"Authorization": None, "Cookie": COOKIE})
s2 = req("GET", "/api/status", headers={"Authorization": None, "Cookie": COOKIE}, src="127.0.0.10")[0]
expect("after logout the cookie is dead", s2, (401,), s == 200)
# ---- from under the earlier names (Labelwerk, Label Studio) ---------------------
import hashlib, secrets as _secrets, time as _time
for prefix, cookie_name, header, fmt, title in (("lw_", "lw_session", "X-Labelwerk", "labelwerk-templates", "Labelwerk"),
                                                ("ls_", "ls_session", "X-Label-Studio", "labelstudio-templates", "Label Studio")):
    old_key = prefix + _secrets.token_urlsafe(32)
    saved = open(af).read()
    data = json.loads(saved)
    data["keys"].append({"id": "k_" + _secrets.token_hex(6), "hash": hashlib.sha256(old_key.encode()).hexdigest(),
                         "kind": "client", "name": "old key", "created": _time.time(), "last_used": None})
    open(af, "w").write(json.dumps(data))
    s1 = req("GET", "/api/status", headers={"Authorization": f"Bearer {old_key}"}, src="127.0.0.11")[0]
    s2 = req("PUT", "/api/queue-paused", {"paused": False}, headers={"Authorization": f"Bearer {old_key}"}, src="127.0.0.11")[0]
    expect(f"a key made under the name {title} ({prefix}…) still works", s1, (200,), s2 == 200)
    open(af, "w").write(saved)
    _, _, _, r = req("POST", "/api/auth/login", {"password": PASSWORD}, headers={"Authorization": None}, full=True, src="127.0.0.12")
    tok = (r.getheader("Set-Cookie") or "").split(";")[0].split("=", 1)[-1]
    s2 = req("PUT", "/api/queue-paused", {"paused": False}, headers={"Authorization": None, "Cookie": f"{cookie_name}={tok}",
             "X-Stickerbox": None, header: "1"}, src="127.0.0.12")[0]
    expect(f"an open browser from {title} (old cookie + header)", s2, (200,), bool(tok))
    s = req("PUT", "/api/queue-paused", {"paused": False}, headers={"Authorization": None, "Cookie": f"{cookie_name}={tok}",
            "X-Stickerbox": None}, src="127.0.0.12")[0]
    expect(f"... from {title}: still needs one of the headers (CSRF)", s, (403,))
    old_file = {"format": fmt, "version": 1, "templates": [{"name": f"From {title}", "size": "40x30", "elements": []}]}
    s, j, d = req("POST", "/api/templates/import", {"data": old_file, "check": True})
    expect(f"template files exported from {title} can be imported", s, (200,), (j or {}).get("new") == [f"From {title}"])
saved = open(af).read()
s, j, d = req("POST", "/api/auth/keys", {"name": "new"}, headers={"Authorization": None, "Cookie": COOKIE})
expect("new keys start with sb_", s, (200, 401), True if s == 401 else str((j or {}).get("key", "")).startswith("sb_"))
open(af, "w").write(saved)

# ---- keys made while the login is off ------------------------------------------
# Any device on the network can make one then; they must not outlive the login
# being switched on (stickerbox-admin asks on a terminal, revokes otherwise).
subprocess.run(ADMIN + ["login", "off"], check=True, capture_output=True)
_, _, _, r = req("POST", "/api/auth/login", {}, headers={"Authorization": None}, full=True, src="127.0.0.13")
otok = (r.getheader("Set-Cookie") or "").split(";")[0].split("=", 1)[-1]
s, j, d = req("POST", "/api/auth/keys", {"name": "from anywhere"}, headers={"Authorization": None, "Cookie": f"sb_session={otok}"},
              src="127.0.0.13")
open_key, flagged = (j or {}).get("key", ""), (j or {}).get("entry", {}).get("without_login")
s1 = req("GET", "/api/status", headers={"Authorization": f"Bearer {open_key}"}, src="127.0.0.13")[0]
out = subprocess.run(ADMIN + ["login", "on"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
s2 = req("GET", "/api/status", headers={"Authorization": f"Bearer {open_key}"}, src="127.0.0.14")[0]
s3 = req("GET", "/api/status")[0]
expect("key made without a login: revoked when it goes on", s2, (401,),
       s == 200 and flagged is True and s1 == 200 and "Revoked 1 key" in out and s3 == 200)

subprocess.run(ADMIN + ["login", "off"], check=True, capture_output=True)   # back to the dev setup

print(f"\n{sum(results)}/{len(results)} checks ok")

import sys as _sys
_sys.exit(0 if all(results) else 1)
