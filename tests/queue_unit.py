# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Print-queue cases that need exact timing, without any server: the queue
gets a fake printer list and its IPP calls are replaced. Covers what the
audit found: a cancel while a run is handed over, a cancel arriving as the
run ends, Retry after a failure sending only what's left, a job id that now
belongs to someone else (other owner, printer server restarted), a cancel
refused when the printer server doesn't answer, damaged entries set aside,
reprints joined back together."""
import os, sys, tempfile, threading, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import ipp          # noqa: E402
import printqueue   # noqa: E402

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("ok " if cond else "BAD"), name, extra, flush=True)


PRINTERS = [{"name": "p1", "label": "P1", "uri": "ipp://localhost:1/ipp/print/p1", "wait": None,
             "why": "", "size": "40x30"}]


def doc(labels: int, tag: bytes = b"x"):
    """A fake PWG document of `labels` pages, with its label index."""
    pages = [tag * (10 + i) for i in range(labels)]
    index, at = [], 4
    for p in pages:
        index.append(at)
        at += len(p)
    return (b"RaS2" + b"".join(pages), labels, index)


class Fake:
    """Stands in for supvan-cups: records calls, answers as told."""

    def __init__(self):
        self.next_job = 1
        self.jobs = {}          # id -> state
        self.owner = "stickerbox"
        self.boot = 100
        self.progress = {}
        self.skips = []
        self.skip_answer = None
        self.block = None       # an Event print_job waits for
        self.unreachable = False
        self.canceled = []
        self.sent_docs = []

    def print_job(self, uri, document, name, *a, **k):
        if self.block:
            self.block.wait(5)
        if self.unreachable:
            raise ipp.IppError("no answer")
        j = self.next_job
        self.next_job += 1
        self.jobs[j] = "processing"
        self.sent_docs.append(document)
        return j

    def get_job(self, uri, job, timeout=5):
        if self.unreachable:
            raise ipp.IppError("no answer")
        if job not in self.jobs:
            raise ipp.IppError("not found", ipp.NOT_FOUND)
        return {"id": job, "state": self.jobs[job], "reasons": [], "message": "", "created": None,
                "owner": self.owner, "name": f"job-{job}"}

    def cancel_job(self, uri, job, timeout=5):
        if self.unreachable:
            raise ipp.IppError("no answer")
        if job not in self.jobs:
            raise ipp.IppError("not found", ipp.NOT_FOUND)
        if self.jobs[job] in ("completed", "canceled", "aborted"):
            raise ipp.IppError("not possible", 0x040C)
        self.canceled.append(job)
        self.jobs[job] = "canceled"

    def skip_labels(self, job, first, count):
        self.skips.append((job, first, count))
        return self.skip_answer or {"ok": True, "printed": 0, "running": True}

    def job_info(self, job):
        return {"printed": self.progress.get(job), "boot": self.boot}


def make(fake, logs=None, directory=None):
    ipp.print_job, ipp.get_job, ipp.cancel_job = fake.print_job, fake.get_job, fake.cancel_job
    d = Path(directory or tempfile.mkdtemp(prefix="sb-qunit."))
    q = printqueue.PrintQueue(d, lambda: PRINTERS, lambda: {"mode": "printer", "run": 0},
                              log=lambda lvl, msg: (logs if logs is not None else []).append((lvl, msg)),
                              job_progress=lambda j: fake.progress.get(j),
                              skip_labels=fake.skip_labels, job_info=fake.job_info)
    return q


def add(q, name, labels=1, **kw):
    return q.add(name, "40x30", [doc(labels, name[:1].encode())], "design", **kw)["id"]


# --- a cancel while its joined run is being handed over ----------------------
f = Fake(); q = make(f)
a, b = add(q, "A"), add(q, "B")
f.block = threading.Event()
t = threading.Thread(target=q._step); t.start()
time.sleep(0.3)
r = q.cancel(b)
check("cancel while its run is handed over: waits ('Cancelling…'), doesn't claim 'Cancelled' yet",
      r["state"] == "queued" and r["message"] == "Cancelling…", f"{r['state']} {r['message']!r}")
f.block.set(); t.join()
time.sleep(0.5)
check("... then its labels are left out of the run that has them",
      q.view(b)["state"] == "canceled" and f.skips == [(1, 1, 1)], f"{q.view(b)['state']} skips={f.skips}")
check("... and the other print stays in the run", q.view(a)["state"] == "printing")

# --- a part ends, and the next is due, just as the print is cancelled --------
f = Fake(); q = make(f)
m = q.add("M", "40x30", [doc(1, b"m"), doc(1, b"n")], "design")["id"]
n = add(q, "N")
q._step()                                   # part 1 of M is printing
real_cancel = ipp.cancel_job


def worker_meanwhile(uri, job, timeout=5):
    f.jobs[1] = "completed"                 # part 1 ends, the worker looks for more
    q._step()
    return real_cancel(uri, job, timeout)


ipp.cancel_job = worker_meanwhile
r = q.cancel(m)
check("cancel as the next part is due: that part isn't sent any more",
      r["state"] == "canceled" and [x[:5] for x in f.sent_docs] == [b"RaS2m", b"RaS2N"],
      f"{r['state']} sent={[x[:5] for x in f.sent_docs]}")
check("... and the next print goes on", q.view(n)["state"] == "printing")

# --- a refused cancel leaves the print going ---------------------------------
f = Fake(); q = make(f)
m = q.add("M", "40x30", [doc(1, b"m"), doc(1, b"n")], "design")["id"]
q._step()
f.unreachable = True
try:
    q.cancel(m)
    refused = False
except printqueue.QueueError:
    refused = True
f.unreachable = False
f.jobs[1] = "completed"; q._step()
check("a refused cancel: the print's next part is sent as usual", refused and len(f.sent_docs) == 2,
      f"refused={refused} sent={len(f.sent_docs)}")

# --- a cancel that arrives as the run ends -----------------------------------
f = Fake(); q = make(f)
a, b, c = add(q, "A"), add(q, "B"), add(q, "C")
q._step()                                   # one run: A, B, C
f.skip_answer = {"ok": False, "ended": True, "printed": 3}
r = q.cancel(b)
check("cancel arriving after the run ended: 'Already printed', not 'Cancelled' (Retry won't print it twice)",
      r["state"] == "done" and "Already printed" in r["message"], f"{r['state']} {r['message']!r}")

# --- Retry after a failure sends only what didn't print ----------------------
f = Fake(); q = make(f)
x = add(q, "X", labels=4)
q._step()
f.jobs[1] = "aborted"; f.progress[1] = 3
q._step()
v = q.view(x)
check("a failed job whose count says 3 of 4 labels came out: failed, 3 marked printed",
      v["state"] == "failed" and v["labels_done"] == 3, f"{v['state']} done={v['labels_done']}")
q.retry(x)
left = [p["labels"] for p in q.items[x]["parts"] if p["state"] == "queued"]
check("... Retry sends only the 1 label left", left == [1], str(left))

# --- a job id that now belongs to another print ------------------------------
f = Fake(); q = make(f)
y = add(q, "Y"); q._step()
f.owner = "alice"
q._step()
check("the job id answers with another owner: ours is interrupted, not 'printed'",
      q.view(y)["state"] == "interrupted", q.view(y)["state"])
f = Fake(); q = make(f)
z = add(q, "Z"); q._step()
f.boot = 200      # the printer server restarted; job 1 is someone else's now
f.jobs[1] = "completed"
q._step()
check("the printer server restarted (new boot id): interrupted, even if job 1 says 'completed'",
      q.view(z)["state"] == "interrupted" and "restarted" in q.view(z)["message"], q.view(z)["state"])

# --- cancelling its own job when the printer server doesn't answer ----------
f = Fake(); q = make(f)
w = add(q, "W"); q._step()
f.unreachable = True
try:
    q.cancel(w); code = None
except printqueue.QueueError as e:
    code = e.status
check("cancel with no answer from the printer server: refused (503), still printing",
      code == 503 and q.view(w)["state"] == "printing", f"{code} {q.view(w)['state']}")
f.unreachable = False
del f.jobs[1]
check("a job the printer server no longer has: cancelled", q.cancel(w)["state"] == "canceled")
v2 = add(q, "V"); q._step(); f.jobs[2] = "completed"
check("cancel of a job that already completed: 'Already printed'", q.cancel(v2)["state"] in ("done",),
      q.view(v2)["state"])

# --- damaged entries are set aside, not deleted ------------------------------
d = Path(tempfile.mkdtemp(prefix="sb-qunit."))
bad = d / ("0" * 32); bad.mkdir(); (bad / "item.json").write_text("{not json")
logs = []
q = make(Fake(), logs, d)
check("a damaged queue entry is moved to queue/damaged/ and logged",
      (d / "damaged" / ("0" * 32)).is_dir() and not bad.exists() and any(l == "error" for l, _ in logs))

# --- files are flushed to disk ----------------------------------------------
synced = []
real = os.fsync
os.fsync = lambda fd: (synced.append(fd), real(fd))
q2 = make(Fake())
add(q2, "S")
os.fsync = real
check("queuing a print flushes its files to disk (fsync)", len(synced) >= 3, f"{len(synced)} fsyncs")

# --- a reprint of a print split into runs goes as one job --------------------
f = Fake(); q = make(f)
m = add(q, "M", labels=6)
it = q.items[m]
q.shared = True
part = it["parts"][0]
q._split(it, part, 2); q._split(it, it["parts"][1], 2)
for p in it["parts"]:
    p["state"] = "done"
q._finish(it, "done", "")
r = q.reprint(m)
check("reprinting a print cut into 3 runs: one part again", len(q.items[r["id"]]["parts"]) == 1,
      str(len(q.items[r["id"]]["parts"])))

print(f"{sum(ok)}/{len(ok)} ok")
sys.exit(0 if all(ok) else 1)
