# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Queue scenarios against a mock supvan-cups that this script starts and
kills itself: printer server restarting mid-print, printer server down,
Stickerbox restarting with prints waiting, damaged queue files.

Uses ports 18631 (IPP), 18632 (printer details) and 18080 (Stickerbox), and
temporary folders - never the real printer server's ports. SUPVAN_BIN = path
of the supvan-printer-app binary (default: from PATH). Both servers are
stopped when the script ends, also when it fails."""
import atexit, json, os, shutil, subprocess, sys, tempfile, time, http.client
SUP = os.environ.get("SUPVAN_BIN", "supvan-printer-app")
LSDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
WORK = tempfile.mkdtemp(prefix="sb-queue.")
STATE, SCEN = os.path.join(WORK, "state"), os.path.join(WORK, "supvan")
os.makedirs(STATE); os.makedirs(SCEN)
INFO_PORT = os.environ.get("SUPVAN_INFO_PORT", "18632")
if INFO_PORT == "8632":
    sys.exit("refusing to use the real printer server's info port 8632")
RUNNING = []


@atexit.register
def _stop_all():
    for p in RUNNING:
        if p.poll() is None:
            p.kill()
# Every API request needs a key: enroll access and make one for this script.
ADMIN = [os.sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "stickerbox-admin"),
         "--state", STATE]
subprocess.run(ADMIN + ["setup", "--login", "off"], check=True, capture_output=True)
KEY = subprocess.run(ADMIN + ["key", "create", "queue scenarios"], check=True, capture_output=True,
                     text=True).stdout.strip().splitlines()[-1]
def req(m, path, body=None):
    c = http.client.HTTPConnection("localhost", 18080, timeout=30)
    c.request(m, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": "localhost", "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    r = c.getresponse(); d = json.loads(r.read() or b"null"); c.close(); return r.status, d
def start_sup(delay="6000", **extra):
    env = dict(os.environ, SUPVAN_MOCK="1", SUPVAN_PORT="18631", IPP_PRINTER_APP_RETRY_MS="300",
               RUST_LOG="info", SUPVAN_MOCK_DELAY_MS=delay, SUPVAN_HOST="127.0.0.1", XDG_STATE_HOME=SCEN,
               **{"SUPVAN_INFO_PORT": INFO_PORT, **extra})
    p = subprocess.Popen([SUP], cwd=SCEN, env=env, stdout=open(os.path.join(SCEN, "supvan.log"), "a"),
                         stderr=subprocess.STDOUT)
    RUNNING.append(p)
    return p
def start_ls():
    env = dict(os.environ, STICKERBOX_STATE=STATE, STICKERBOX_PORT="18080", STICKERBOX_SUPVAN_URL="http://localhost:18631",
               STICKERBOX_SUPVAN_INFO_URL=f"http://127.0.0.1:{INFO_PORT}/status.json")
    p = subprocess.Popen([sys.executable, "stickerbox.py"], cwd=LSDIR, env=env,
                         stdout=open(os.path.join(SCEN, "stickerbox.log"), "a"), stderr=subprocess.STDOUT)
    RUNNING.append(p)
    for _ in range(50):
        try:
            req("GET", "/api/settings"); return p
        except OSError: time.sleep(0.2)
    return p
def state(q): return req("GET", f"/api/queue/{q}")[1]
def wait_for(q, states, t=60):
    end = time.time() + t
    while time.time() < end:
        s = state(q)
        if s["state"] in states: return s
        time.sleep(0.5)
    return state(q)
ok = []
def check(name, cond, extra=""):
    ok.append(cond); print(("ok " if cond else "BAD"), name, extra)

sup = start_sup(); time.sleep(2); ls = start_ls()
# 1. supvan restarts mid-print -> interrupted, Retry prints it
a = req("POST", "/api/test-print", {"size": "40x30"})[1]["queued"]["id"]
wait_for(a, ("printing",))
sup.kill(); sup.wait(); time.sleep(1); sup = start_sup("500")
s = wait_for(a, ("interrupted", "failed", "done"), 40)
check("supvan restart mid-print -> interrupted", s["state"] == "interrupted", s["message"][:70])
req("POST", f"/api/queue/{a}/retry")
s = wait_for(a, ("done", "failed", "interrupted"), 30)
check("retry after interruption prints it", s["state"] == "done", s["state"])

# 2. supvan down when printing is requested -> waits, prints once it's back
sup.kill(); sup.wait()
b = req("POST", "/api/test-print", {"size": "40x30"})[1]["queued"]["id"]
time.sleep(7)
s = state(b)
check("printer server down -> print waits in the queue", s["state"] == "queued", s["message"][:80])
sup = start_sup("500")
s = wait_for(b, ("done", "failed"), 40)
check("... and prints once the server is back", s["state"] == "done", s["state"])

# 3. Stickerbox restarts with prints waiting -> they survive and print
req("PUT", "/api/queue-paused", {"paused": True})
ids = [req("POST", "/api/test-print", {"size": "40x30"})[1]["queued"]["id"] for _ in range(3)]
ls.terminate(); ls.wait(); ls = start_ls()
st, lst = req("GET", "/api/queue")
check("queue + pause survive a Stickerbox restart", lst["paused"] and [i["id"] for i in lst["pending"]] == ids)
req("PUT", "/api/queue-paused", {"paused": False})
states = [wait_for(i, ("done", "failed"), 40)["state"] for i in ids]
check("... and print in order after resuming", states == ["done"] * 3, str(states))

# 4. damaged queue entries are dropped at start, the rest is kept
req("PUT", "/api/queue-paused", {"paused": True})
keep = req("POST", "/api/test-print", {"size": "40x30"})[1]["queued"]["id"]
ls.terminate(); ls.wait()
qd = os.path.join(STATE, "queue")
os.makedirs(f"{qd}/junk1"); open(f"{qd}/junk1/item.json", "w").write("{not json")
os.makedirs(f"{qd}/" + "a" * 32); open(f"{qd}/{'a'*32}/item.json", "w").write(json.dumps({"id": "a" * 32, "parts": [{"file": "../../../etc/passwd", "state": "queued"}]}))
open(f"{qd}/state.json", "w").write("[1,2")
ls = start_ls()
st, lst = req("GET", "/api/queue")
check("damaged queue files: app starts, good entry kept", st == 200 and [i["id"] for i in lst["pending"]] == [keep],
      f"pending={[i['id'][:6] for i in lst['pending']]} dirs={sorted(os.listdir(qd))}")
# 5. bad requests
codes = [req("POST", "/api/queue/zzz/cancel")[0], req("POST", f"/api/queue/{keep}/move", {"where": "sideways"})[0],
         req("POST", f"/api/queue/{keep}/explode")[0], req("PUT", "/api/queue-paused", {"paused": "yes"})[0],
         req("DELETE", f"/api/queue/{keep}")[0], req("POST", f"/api/queue/{'b'*32}/retry")[0],
         req("POST", f"/api/queue/{keep}/retry")[0]]
check("bad queue requests are refused cleanly", all(400 <= c < 500 for c in codes), str(codes))
req("POST", f"/api/queue/{keep}/cancel"); req("PUT", "/api/queue-paused", {"paused": False})
# 6. Prints added while another prints go out together as one run; test
#    prints and other sizes don't join; cancelling one stops its run.
import base64, io
from PIL import Image
def label(size):
    b = io.BytesIO(); Image.new("L", size, 255).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
def design(name, size, dots, n=1):
    return req("POST", "/api/print", {"size": size, "name": name,
               "labels": [{"png": label(dots), "copies": n}]})[1]["queued"]["id"]
sup.kill(); sup.wait(); sup = start_sup("4000")
time.sleep(1)
first = design("first", "40x30", (320, 240))
wait_for(first, ("printing",))
b = design("b", "40x30", (320, 240), 2)
t = req("POST", "/api/test-print", {"size": "40x30"})[1]["queued"]["id"]
c = design("c", "40x30", (320, 240))
d = design("d", "50x80", (400, 640))
e = design("e", "40x30", (320, 240))
s_b = wait_for(b, ("printing", "waiting", "done"), 30)
check("prints added while busy join into one run (up to the first that can't join)",
      s_b["together"] == 0 and state(t)["state"] == "queued", f"b together={s_b['together']}")
wait_for(t, ("printing", "done"), 30)
s_c = wait_for(c, ("printing", "waiting", "done"), 30)
check("after the test print, c joins nothing it can't (d is another size)",
      s_c["together"] == 0 and state(d)["state"] in ("queued",), f"c together={s_c['together']} d={state(d)['state']}")
for q in (b, t, c, d, e):
    wait_for(q, ("done", "failed", "canceled"), 60)
check("all of them printed, in order", all(state(q)["state"] == "done" for q in (first, b, t, c, d, e)))
sup.kill(); sup.wait(); sup = start_sup("6000")
time.sleep(1)
x = design("x", "40x30", (320, 240))
wait_for(x, ("printing",))
y = design("y", "40x30", (320, 240), 2); z = design("z", "40x30", (320, 240), 2); w = design("w", "40x30", (320, 240), 2)
s_y = wait_for(y, ("printing",), 30)
time.sleep(3.0)                       # about half of the 6 labels out (mock: 6 s run)
req("POST", f"/api/queue/{w}/cancel")
sy, sz, sw = state(y), state(z), state(w)
check("cancelling one print of a run leaves only it out; the others stay in the same job",
      s_y["together"] == 2 and sw["state"] == "canceled" and sy["state"] in ("printing", "done")
      and sz["state"] in ("printing", "done"),
      f"y={sy['state']} z={sz['state']} w={sw['state']}")
s_z = wait_for(z, ("done", "failed", "canceled"), 30)
check("... and the run finishes with the others printed", s_z["state"] == "done" and state(y)["state"] == "done")
log = open(os.path.join(SCEN, "supvan.log")).read()
check("... through the lid-open path: stop, skip what's out, blank label, continue",
      "leaving out labels 5..6" in log and "run stopped to leave labels out" in log and "after a blank lead-in label" in log)

def joined_run():
    """A blocker, then three prints of 2 labels each that join into one run
    (6 labels, mock: 6 s); returns them once the run is printing."""
    x = design("blocker", "40x30", (320, 240))
    wait_for(x, ("printing",))
    trio = [design(n, "40x30", (320, 240), 2) for n in ("p1", "p2", "p3")]
    wait_for(trio[0], ("printing",), 30)
    return trio
def run_done(trio):
    for q in trio:
        wait_for(q, ("done", "failed", "canceled"), 40)

p1, p2, p3 = joined_run()
time.sleep(3.5)                       # labels 1-3 out: p1's two are done
req("POST", f"/api/queue/{p1}/cancel")
time.sleep(3)                         # the corrected state comes once the run has stopped
s1 = state(p1)
check("cancelling a print whose labels were already out: 'already printed'",
      s1["state"] == "done" and "Already printed" in s1["message"], f"{s1['state']} {s1['message']!r}")
run_done((p1, p2, p3))
check("... and the others print", state(p2)["state"] == "done" and state(p3)["state"] == "done")

# The cancel must land while label 3 (p2's first) is out and label 4 isn't:
# a one-second window. On a busy machine it can arrive late - then all of
# p2's labels are out and "already printed" is the right answer, but not what
# this checks; try again a little earlier (at most three times).
for delay in (3.5, 3.3, 3.1):
    p1, p2, p3 = joined_run()
    time.sleep(delay)                     # labels 1-3 out: p2 is half-way
    req("POST", f"/api/queue/{p2}/cancel")
    time.sleep(3)
    s2 = state(p2)
    late = s2["state"] == "done" and "Already printed" in s2["message"]
    run_done((p1, p2, p3))
    others = state(p1)["state"] == "done" and state(p3)["state"] == "done"
    if not late:
        break
    print(f"   (the cancel came too late after {delay} s - trying again)", flush=True)
check("cancelling a half-printed print: cancelled, says how many came out",
      s2["state"] == "canceled" and "had already printed" in s2["message"], f"{s2['state']} {s2['message']!r}")
check("... and the others print", others)

# The printer server's info port can't be reached: the cancel is refused and
# nothing changes - no run stopped, nothing sent twice.
sup.kill(); sup.wait(); sup = start_sup("6000", SUPVAN_INFO_PORT="0")
time.sleep(1)
p1, p2, p3 = joined_run()
time.sleep(2)
log0 = open(os.path.join(SCEN, "supvan.log")).read()
before, skips_before = log0.count("in one run"), log0.count("leaving out")
status, body = req("POST", f"/api/queue/{p2}/cancel")
check("info port unreachable: the cancel is refused with a reason (503)",
      status == 503 and "try again" in (body or {}).get("error", "").lower(), f"{status} {body}")
check("... and nothing changed", state(p2)["state"] in ("printing", "waiting"), state(p2)["state"])
run_done((p1, p2, p3))
log = open(os.path.join(SCEN, "supvan.log")).read()
check("... all three print exactly once, in the same run",
      all(state(q)["state"] == "done" for q in (p1, p2, p3))
      and log.count("in one run") == before and log.count("leaving out") == skips_before,
      f"runs before {before}, after {log.count('in one run')}")

print(f"\n{sum(ok)}/{len(ok)} ok")
ls.terminate(); sup.kill()
if all(ok):
    shutil.rmtree(WORK, ignore_errors=True)
else:
    print("logs:", WORK)
sys.exit(0 if all(ok) else 1)
