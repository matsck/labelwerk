# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Several printers: three simulated printers (patch 15) with a 40x30 roll,
a 50x80 roll and an untagged roll. Per-printer queues in parallel, the shared
queue (routing by roll size, runs of a few labels, nothing to a printer whose
size isn't confirmed), roll sizes confirmed by hand and forgotten, pinned test
prints, cancelling a print spread over two printers, a removed printer.

Starts and kills its own supvan-cups (SUPVAN_BIN) and Stickerbox on ports
18631/18632/18080 with data in a temporary folder."""
import base64, http.client, io, json, os, shutil, subprocess, sys, tempfile, time
from PIL import Image

SUP = os.environ.get("SUPVAN_BIN", "supvan-printer-app")
HERE = os.path.dirname(os.path.abspath(__file__))
LSDIR = os.path.join(HERE, "..", "app")
WORK = tempfile.mkdtemp(prefix="sb-multi.")
STATE, SUPDIR = os.path.join(WORK, "state"), os.path.join(WORK, "supvan")
os.makedirs(STATE); os.makedirs(SUPDIR)
ADMIN = [sys.executable, os.path.join(HERE, "..", "tools", "stickerbox-admin"), "--state", STATE]
subprocess.run(ADMIN + ["setup", "--login", "off"], check=True, capture_output=True)
KEY = subprocess.run(ADMIN + ["key", "create", "multi scenarios"], check=True, capture_output=True,
                     text=True).stdout.strip().splitlines()[-1]
P1, P2, P3 = "supvan_mock", "supvan_mock_2", "supvan_mock_3"
L1, L2, L3 = "Supvan Mock", "Supvan Mock 2", "Supvan Mock 3"


def req(m, path, body=None):
    c = http.client.HTTPConnection("localhost", 18080, timeout=30)
    c.request(m, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": "localhost", "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    r = c.getresponse(); raw = r.read(); c.close()
    try:
        return r.status, json.loads(raw or b"null")
    except ValueError:
        return r.status, None


def start_sup(delay="4000", rolls="40x30,50x80,none", **extra):
    env = dict(os.environ, SUPVAN_MOCK="1", SUPVAN_PORT="18631", SUPVAN_INFO_PORT="18632",
               SUPVAN_HOST="127.0.0.1", XDG_STATE_HOME=SUPDIR, IPP_PRINTER_APP_RETRY_MS="300",
               IPP_PRINTER_APP_POLL_SECS="1", RUST_LOG="info", SUPVAN_MOCK_DELAY_MS=delay,
               SUPVAN_MOCK_PRINTERS="3", SUPVAN_MOCK_ROLLS=rolls, **extra)
    p = subprocess.Popen([SUP], cwd=SUPDIR, env=env, stdout=open(os.path.join(WORK, "supvan.log"), "a"),
                         stderr=subprocess.STDOUT)
    time.sleep(2.5)
    return p


def start_ls():
    env = dict(os.environ, STICKERBOX_STATE=STATE, STICKERBOX_PORT="18080",
               STICKERBOX_SUPVAN_URL="http://localhost:18631",
               STICKERBOX_SUPVAN_INFO_URL="http://127.0.0.1:18632/status.json")
    p = subprocess.Popen([sys.executable, "stickerbox.py"], cwd=LSDIR, env=env,
                         stdout=open(os.path.join(WORK, "stickerbox.log"), "a"), stderr=subprocess.STDOUT)
    for _ in range(50):
        try:
            req("GET", "/api/auth/status"); return p
        except OSError:
            time.sleep(0.2)
    return p


def state(q): return req("GET", f"/api/queue/{q}")[1]


def wait_for(q, states, t=60):
    end = time.time() + t
    while time.time() < end:
        s = state(q)
        if s["state"] in states: return s
        time.sleep(0.3)
    return state(q)


def until(fn, t=20):
    end = time.time() + t
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.3)
    return fn()


def label(dots):
    b = io.BytesIO(); Image.new("L", dots, 255).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


DOTS = {"40x30": (320, 240), "50x80": (400, 640)}


def design(name, size, n=1, printer=None):
    body = {"size": size, "name": name, "labels": [{"png": label(DOTS[size]), "copies": n}]}
    if printer:
        body["printer"] = printer
    st, d = req("POST", "/api/print", body)
    assert st == 200, (st, d)
    return d["queued"]["id"]


def printers(): return {p["name"]: p for p in req("GET", "/api/printers")[1]["printers"]}


def events(): return [l["message"] for l in req("GET", "/api/log")[1]["app"]["lines"]]


ok = []
def check(name, cond, extra=""):
    ok.append(bool(cond)); print(("ok " if cond else "BAD"), name, extra)


sup = start_sup(); ls = start_ls()
try:
    # -- the printers ----------------------------------------------------------
    ps = until(lambda: (lambda p: p if len(p) == 3 and p[P1]["size"] else None)(printers()))
    check("three printers listed, in order, with their names",
          list(ps) == [P1, P2, P3] and [p["label"] for p in ps.values()] == [L1, L2, L3], str(list(ps)))
    check("roll sizes: reported by the roll, unknown for the untagged one",
          (ps[P1]["size"], ps[P1]["size_source"], ps[P2]["size"], ps[P3]["size"], ps[P3]["size_source"])
          == ("40x30", "roll", "50x80", None, None),
          str([(p["size"], p["size_source"]) for p in ps.values()]))
    st = req("GET", f"/api/status?printer={P2}")[1]
    check("status: one printer on top (?printer=), all of them listed",
          st["printer"] == P2 and len(st["printers"]) == 3 and st["shared"] is False, st.get("printer"))

    env = dict(os.environ, STICKERBOX_SUPVAN_URL="http://localhost:18631",
               STICKERBOX_SUPVAN_INFO_URL="http://127.0.0.1:18632/status.json")
    out = subprocess.run(ADMIN + ["printer", "rename", P2, "Shelf <i>printer</i>"], capture_output=True, text=True, env=env)
    lst = subprocess.run(ADMIN + ["printer", "list"], capture_output=True, text=True, env=env).stdout
    time.sleep(1.6)
    check("stickerbox-admin printer rename: the app shows the new name (markup removed)",
          out.returncode == 0 and printers()[P2]["label"] == "Shelf iprinter/i", printers()[P2]["label"])
    check("stickerbox-admin printer list: all three, with roll sizes", all(n in lst for n in (P1, P2, P3))
          and "50x80 (reported)" in lst and "unknown" in lst, lst[:200])
    subprocess.run(ADMIN + ["printer", "rename", P2, ""], capture_output=True, env=env)
    time.sleep(1.6)

    # -- per printer ----------------------------------------------------------
    a = design("to two", "50x80", 2, printer=P2)
    b = design("default", "40x30", 2)
    sa, sb = wait_for(a, ("printing",), 20), wait_for(b, ("printing",), 20)
    check("per printer: a print goes to the printer it names; without one, to the first",
          sa["on"] == [L2] and sb["on"] == [L1], f"{sa['on']} {sb['on']}")
    check("... and both printers print at the same time",
          state(a)["state"] == "printing" and state(b)["state"] == "printing")
    check("... both finish", wait_for(a, ("done",))["state"] == "done" and wait_for(b, ("done",))["state"] == "done")
    bad = [req("POST", "/api/print", {"size": "40x30", "labels": [{"png": label((320, 240))}], "printer": p})[0]
           for p in ("nope", "../x", "A" * 80, 5, ["x"])]
    check("unknown or malformed printer names are refused", bad[0] == 404 and all(c in (400, 404) for c in bad),
          str(bad))
    c = design("for three", "40x30", 1, printer=P3)
    check("per printer: the untagged printer still prints what's sent to it (you chose it)",
          wait_for(c, ("done",), 30)["state"] == "done")

    # -- roll sizes by hand -----------------------------------------------------
    codes = [req("PUT", f"/api/printers/{P1}/roll", {"size": "50x80"})[0],
             req("PUT", f"/api/printers/{P3}/roll", {"size": "12x99"})[0],
             req("PUT", f"/api/printers/{P3}/roll", {"size": "40x30;"})[0],
             req("PUT", "/api/printers/nope/roll", {"size": "40x30"})[0],
             req("PUT", "/api/printers/..%2F/roll", {"size": "40x30"})[0]]
    check("confirming a size: refused for a roll that reports it, for sizes not in Settings, junk, unknown printers",
          codes[0] == 409 and all(300 <= x < 500 for x in codes), str(codes))

    # -- shared queue ---------------------------------------------------------
    st, s = req("PUT", "/api/settings", {"queue_mode": "shared", "run_labels": 5})
    check("shared mode and run size saved", st == 200 and s["queue_mode"] == "shared" and s["run_labels"] == 5)
    codes = [req("PUT", "/api/settings", {"queue_mode": x})[0] for x in ("both", None, 1)] + \
            [req("PUT", "/api/settings", {"run_labels": x})[0] for x in (-1, 51, "5x", True)]
    check("bad queue settings are refused", all(c == 400 for c in codes), str(codes))
    d = design("big 50x80", "50x80", 12, printer=P1)
    sd = wait_for(d, ("printing",), 20)
    check("shared: a 50x80 print goes to the printer with a 50x80 roll (its own printer choice doesn't count)",
          sd["on"] == [L2], str(sd["on"]))
    check("... in one piece: only one printer has that roll, so splitting wouldn't help",
          sd["parts"] == 1, f"parts={sd['parts']}")
    wait_for(d, ("done",), 30)
    e = design("40x30 batch", "40x30", 12)
    se = wait_for(e, ("printing",), 20)
    check("shared: the untagged printer gets nothing until its size is confirmed",
          se["on"] == [L1] and se["parts"] == 1, f"{se['on']} parts={se['parts']}")
    wait_for(e, ("done",), 30)
    st, _ = req("PUT", f"/api/printers/{P3}/roll", {"size": "40x30"})
    ps = printers()
    check("confirming the untagged roll by hand", st == 200 and ps[P3]["size"] == "40x30"
          and ps[P3]["size_source"] == "manual", str(ps[P3]["size"]))
    f = design("spread", "40x30", 12)
    both = until(lambda: len(state(f)["on"]) == 2, 20)
    sf = wait_for(f, ("done",), 60)
    check("shared: two printers with that roll share a long print, in runs of at most 5",
          both and sf["labels_done"] == 12 and sf["parts"] == 3, f"on both={both} parts={sf['parts']}")
    g1, g2 = design("g1", "40x30", 2), design("g2", "40x30", 2)
    s1 = wait_for(g1, ("printing",), 20); s2 = wait_for(g2, ("printing",), 20)
    check("shared: a print added while another prints goes to the other free printer",
          s1["on"] and s2["on"] and s1["on"] != s2["on"], f"{s1['on']} {s2['on']}")
    wait_for(g1, ("done",)); wait_for(g2, ("done",))
    req("PUT", "/api/settings", {"run_labels": 0})
    h = design("never split", "40x30", 12)
    sh = wait_for(h, ("done",), 60)
    check("shared, 'never split': the print goes whole", sh["parts"] == 1 and sh["state"] == "done",
          f"parts={sh['parts']}")
    req("PUT", "/api/settings", {"run_labels": 5})
    t = req("POST", "/api/darkness-test", {"size": "40x30", "printer": P2})[1]["queued"]["id"]
    stt = wait_for(t, ("printing",), 20)
    check("shared: a darkness test goes to the printer it tests (pinned), whatever its roll",
          stt["on"] == [L2] and stt["pinned"], str(stt["on"]))
    wait_for(t, ("done",), 30)

    # -- cancelling a print that's on two printers ------------------------------
    req("PUT", "/api/settings", {"run_labels": 3})
    sup.kill(); sup.wait(); sup = start_sup(delay="8000")
    req("PUT", f"/api/printers/{P3}/roll", {"size": "40x30"})
    k = design("to cancel", "40x30", 12)
    two = until(lambda: len(state(k)["on"]) == 2, 25)
    st, sk = req("POST", f"/api/queue/{k}/cancel")
    after = wait_for(k, ("canceled", "done"), 10)
    nxt = design("after cancel", "40x30", 1)
    check("cancelling a print running on two printers stops both runs and the rest",
          two and after["state"] == "canceled", f"two={two} state={after['state']}")
    check("... and the printers take the next print", wait_for(nxt, ("done",), 40)["state"] == "done")

    # -- a size forgotten, prints waiting with the reason ----------------------
    sup.kill(); sup.wait()
    sup = start_sup(delay="2000", rolls="40x30,none,none", SUPVAN_MOCK_UNREACHABLE="1",
                    SUPVAN_MOCK_RECOVER_AFTER_MS="12000")
    req("PUT", f"/api/printers/{P3}/roll", {"size": "40x30"})
    gone = until(lambda: printers().get(P3, {}).get("size") is None, 20)
    check("a confirmed size is forgotten when the printer is seen off (a new roll may be in)",
          gone and any("Roll size of" in m and "forgotten" in m for m in events()), str(printers().get(P3, {}).get("size")))
    until(lambda: printers().get(P1, {}).get("online"), 30)
    m = design("needs 50x80", "50x80", 1)
    msg = until(lambda: state(m)["message"] if "50 × 80" in state(m)["message"] else "", 20)
    check("shared: no printer with that roll -> it waits and says so, naming the printers to confirm",
          state(m)["state"] == "queued" and "Waiting for a printer with a 50 × 80 mm roll" in msg
          and L2 in msg and L3 in msg, msg[:120])
    req("PUT", f"/api/printers/{P2}/roll", {"size": "50x80"})
    sm = wait_for(m, ("printing", "done"), 20)
    check("... and goes as soon as one is confirmed", sm["on"] == [L2] or sm["state"] == "done", str(sm["on"]))
    wait_for(m, ("done",), 30)

    # -- a removed printer ----------------------------------------------------
    req("PUT", "/api/settings", {"queue_mode": "printer"})
    req("PUT", "/api/queue-paused", {"paused": True})
    r = design("for removed", "40x30", 1, printer=P3)
    envfile = os.path.join(WORK, "supvan.env")
    with open(envfile, "w") as fh:
        fh.write("RUST_LOG=info\n#SUPVAN_IGNORE=\n")
    out = subprocess.run(ADMIN + ["printer", "remove", P3, "--no-restart", "--supvan-env", envfile],
                         capture_output=True, text=True, env=dict(os.environ, STICKERBOX_SUPVAN_URL="http://localhost:18631",
                         STICKERBOX_SUPVAN_INFO_URL="http://127.0.0.1:18632/status.json"))
    ignore = [l.split("=", 1)[1] for l in open(envfile).read().splitlines() if l.startswith("SUPVAN_IGNORE=")]
    check("stickerbox-admin printer remove: puts it on the ignore list", out.returncode == 0 and ignore == [P3],
          out.stdout.strip()[-80:] + out.stderr.strip()[-80:])
    sup.kill(); sup.wait(); sup = start_sup(SUPVAN_IGNORE=ignore[0] if ignore else "")
    req("PUT", "/api/queue-paused", {"paused": False})
    until(lambda: len(printers()) == 2, 40)
    msg = until(lambda: state(r)["message"] if "doesn't offer" in state(r)["message"] else "", 40)
    check("per printer: a print for a printer that's gone waits and says why",
          state(r)["state"] == "queued" and "Supvan Mock 3" in msg or P3 in msg, msg[:120])
    req("POST", f"/api/queue/{r}/cancel")
    req("PUT", "/api/settings", {"queue_mode": "shared"})
    ps = printers()
    st = req("GET", "/api/status")[1]
    check("removed printer: gone from the list (supvan-cups ignore list)", list(ps) == [P1, P2], str(list(ps)))
    # -- found by the audit -----------------------------------------------------
    import signal
    req("PUT", "/api/settings", {"queue_mode": "printer"})
    sup.kill(); sup.wait(); sup = start_sup(delay="4000", rolls="40x30,40x30,40x30")
    until(lambda: len(printers()) == 3 and all(p["online"] for p in printers().values()), 30)
    t0 = time.time()
    a, b = design("parallel A", "40x30", 1, printer=P1), design("parallel B", "40x30", 1, printer=P2)
    wait_for(a, ("done",), 30); wait_for(b, ("done",), 30)
    took = time.time() - t0
    check("two printers really print at the same time (4 s runs: both done in under 7.5 s)", took < 7.5, f"{took:.1f} s")

    sup.kill(); sup.wait(); sup = start_sup(delay="6000", rolls="40x30,40x30,40x30")
    until(lambda: len(printers()) == 3, 30)
    x = design("X before restart", "40x30", 3, printer=P1)
    wait_for(x, ("printing",), 20); time.sleep(1)
    sup.kill(); sup.wait(); sup = start_sup(delay="6000", rolls="40x30,40x30,40x30")
    y = design("Y after restart", "40x30", 2, printer=P2)     # gets job id 1 again
    sx = wait_for(x, ("done", "interrupted", "failed", "canceled"), 40)
    sy = wait_for(y, ("done", "interrupted", "failed", "canceled"), 40)
    check("a print cut off by a printer-server restart is 'interrupted', not taken over by a new job with its old number",
          sx["state"] == "interrupted" and "restarted" in sx["message"] and sy["state"] == "done",
          f"X={sx['state']} Y={sy['state']}")

    req("PUT", "/api/settings", {"queue_mode": "shared", "run_labels": 5})
    long_, short = design("long", "40x30", 30), None
    wait_for(long_, ("printing",), 20); time.sleep(1.5)
    short = design("short", "40x30", 1)
    ss = wait_for(short, ("done",), 60); sl = state(long_)
    check("shared: a print added while a long one prints goes to a free printer, not after all of it",
          ss["state"] == "done" and sl["state"] != "done", f"short={ss['state']} long={sl['state']} {sl['labels_done']}/30")
    wait_for(long_, ("done",), 90)

    req("PUT", "/api/settings", {"queue_mode": "printer"})
    sup.kill(); sup.wait(); sup = start_sup(delay="5000", rolls="40x30,40x30,40x30")
    until(lambda: len(printers()) == 3, 30)
    f = design("frozen server", "40x30", 2, printer=P1)
    wait_for(f, ("printing",), 20)
    os.kill(sup.pid, signal.SIGSTOP)
    try:
        st, d = req("POST", f"/api/queue/{f}/cancel")
    finally:
        os.kill(sup.pid, signal.SIGCONT)
    after = wait_for(f, ("done", "canceled", "failed"), 30)
    # Refused, and honest about it: the request may still reach the frozen
    # server once it runs again (its system holds it), so the print ends up
    # printed or cancelled - whichever the server did, never both.
    msg = (d or {}).get("error", "")
    check("cancel while the printer server doesn't answer: refused, says it may still go either way, "
          "then shows what the server did",
          st == 503 and "may still" in msg and after["state"] in ("done", "canceled"), f"{st} -> {after['state']}")
finally:
    for p in (ls, sup):
        p.kill(); p.wait()
    print(f"{sum(ok)}/{len(ok)} ok")
    if all(ok):
        shutil.rmtree(WORK, ignore_errors=True)
    else:
        print("logs:", WORK)
sys.exit(0 if all(ok) else 1)
