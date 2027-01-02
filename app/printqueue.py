# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Stickerbox's print queue.

Every print goes into this queue first; one worker thread hands the prints to
supvan-cups and follows each to its end. Prints wait here — visible,
reorderable, cancellable — while a printer is off or busy, and survive
restarts of Stickerbox, of supvan-cups and of the whole server (they are
files in STATE/queue).

Each printer is a lane: it prints one job at a time and, when it is free,
takes the next print meant for it. Which prints a printer takes depends on
the queue mode (a global setting, see `config` below):

- per printer: each print goes to the printer it was sent to (the device's
  default printer); the printers work in parallel, each through its own
  prints in order. With one printer this is the only mode.
- shared (two or more printers): a free printer takes the next print whose
  label size matches its roll — the size its roll tag reports, or one
  confirmed by hand in Settings. A printer whose roll size is unknown gets
  nothing. A print is handed out in runs of at most `run` labels (0 = never
  split), so a long batch is spread over the free printers.

Prints waiting next to each other that can share a run — same printer (or
roll size), same label size and darkness, single part, not test prints,
together within the request limit (and the run size) — go out as ONE job, so
the printer prints them in one continuous run instead of pausing between
prints. While a printer is off or needs attention (lid open, no roll),
nothing is handed to it: its prints collect here and go out together once
supvan-cups reports it ready (it checks every ~30 s).

Darkness test prints are pinned to the printer they test.

Item states:
  queued       waiting its turn (or for a printer / the printer server)
  printing     (partly) handed to supvan-cups, which is printing it
  waiting      handed to supvan-cups, which holds it (printer off, lid open…)
  done         printed
  failed       supvan-cups gave up (message says why) — can be retried
  canceled     canceled here or on the printer server
  interrupted  supvan-cups lost the print (restarted mid-print) — can be retried
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Callable

import ipp

ACTIVE = ("printing", "waiting")
FINISHED = ("done", "failed", "canceled", "interrupted")
RETRYABLE = ("failed", "canceled", "interrupted")

MAX_PENDING = 100              # unfinished prints
MAX_FINISHED_KEPT = 50         # finished prints shown (and re-printable)
FINISHED_TTL_S = 24 * 3600
MAX_STORE_BYTES = 600 * 1024 * 1024
POLL_S = 1.0                   # follow active prints this often
SERVER_RETRY_S = 5.0           # printer server unreachable: try again after
LOST_AFTER_MISSES = 15         # Get-Job failures in a row before a print counts as lost
JOB_CLOCK_SLACK_S = 60         # a job id created far from our submit time is someone else's
OUR_OWNERS = ("stickerbox", "labelwerk", "labelstudio")   # job owner names we send (and sent under the earlier names)
MAX_DAMAGED_KEPT = 20          # damaged queue entries set aside in queue/damaged/
MAX_JOIN = 50                  # prints joined into one run at most
WAIT_RECHECK_S = 5.0           # printer not ready: look again after
IDLE_S = 30.0
MAX_PARTS = 1000               # a print split into runs of 1 label: up to its label count
MAX_RUN = 50                   # largest run size setting

NAME_RE = re.compile(r"^[a-z0-9_]{1,64}$")


def _labels(n: int) -> str:
    return "1 label" if n == 1 else f"{n} labels"


def _size_words(size: str) -> str:
    return size.replace("x", " × ") + " mm"


def _write_durable(path: Path, data: bytes) -> None:
    """Write a file and make sure it is on disk (a power cut right after a
    print was queued must not leave an empty file)."""
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _fsync_dir(d: Path) -> None:
    try:
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


class QueueError(Exception):
    """Refused by the queue; the message is shown to the person."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


PART_FILE_RE = re.compile(r"^part-\d{1,4}\.pwg$")
MAX_PREVIEWS = 12          # pictures kept per print: its first different labels
MAX_PREVIEW_BYTES = 64 * 1024
STATES = ("queued",) + ACTIVE + FINISHED
PART_STATES = ("queued", "sent", "done", "failed", "canceled", "lost")


def _checked(item, d: Path) -> dict:
    """An item read from disk, every field checked (ValueError if damaged).
    Part files must be our own part-N.pwg names inside the item's folder."""
    if not isinstance(item, dict):
        raise ValueError
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    name_or_none = lambda v: v is None or (isinstance(v, str) and NAME_RE.match(v))
    if not (isinstance(item.get("name"), str) and isinstance(item.get("size"), str)
            and isinstance(item.get("source"), str) and item.get("state") in STATES
            and isinstance(item.get("message"), str) and num(item.get("created"))
            and num(item.get("order")) and isinstance(item.get("labels"), int)
            and (item.get("finished") is None or num(item.get("finished")))
            and (item.get("darkness") is None or isinstance(item.get("darkness"), int))
            and (item.get("previews") is None or (isinstance(item.get("previews"), int)
                                                  and 0 <= item["previews"] <= MAX_PREVIEWS))
            and name_or_none(item.get("printer"))
            and isinstance(item.get("pin", False), bool)):
        raise ValueError
    parts = item.get("parts")
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS:
        raise ValueError
    for p in parts:
        if not (isinstance(p, dict) and isinstance(p.get("file"), str) and PART_FILE_RE.match(p["file"])
                and p.get("state") in PART_STATES and isinstance(p.get("labels"), int) and p["labels"] > 0
                and (p.get("ipp") is None or isinstance(p.get("ipp"), int))
                and (p.get("sent_at") is None or num(p.get("sent_at")))
                and (p.get("group") is None or (isinstance(p.get("group"), str) and len(p["group"]) <= 40))
                and (p.get("offset") is None or (isinstance(p.get("offset"), int) and p["offset"] >= 0))
                and name_or_none(p.get("printer"))
                and (p.get("boot") is None or (isinstance(p.get("boot"), int) and not isinstance(p.get("boot"), bool)))):
            raise ValueError
        index = p.get("index")
        if index is not None and not (
                isinstance(index, list) and len(index) == p["labels"]
                and all(isinstance(o, int) and not isinstance(o, bool) for o in index)
                and index[0] == 4 and all(a < b for a, b in zip(index, index[1:]))):
            raise ValueError
        if p["state"] != "done" and not (d / p["file"]).is_file():
            raise ValueError
    item.setdefault("printer", None)
    item.setdefault("pin", False)
    for p in parts:
        p.setdefault("printer", None)
        p.setdefault("index", None)
        p.setdefault("boot", None)
    return item


class PrintQueue:
    def __init__(self, directory: Path, printers: Callable[[], list[dict]],
                 config: Callable[[], dict] = lambda: {},
                 log: Callable[[str, str], None] = lambda level, message: None,
                 on_idle: Callable[[], None] = lambda: None,
                 join_bytes: int = 1_900_000,
                 job_progress: Callable[[int], int | None] = lambda job: None,
                 skip_labels: Callable[[int, int, int], dict | None] = lambda job, first, count: None,
                 watch: Callable[[], bool] = lambda: False,
                 job_info: Callable[[int], dict | None] = lambda job: None):
        """printers() -> the printers, in a fixed order, each a dict with
        name, label, uri, wait (None when ready, else why the queue holds
        its prints), why (what holds a job at the printer, in words) and
        size (its confirmed roll size, "40x30", or None); raises
        ipp.IppError when the printer server can't be reached.
        config() -> {"mode": "printer"|"shared", "run": labels per run in
        shared mode (0 = never split)}.
        log(level, message) records what the queue does; join_bytes =
        largest joined job; watch() -> True while printers need looking at
        even with an empty queue (a roll size confirmed by hand).
        job_info(job) -> {"printed", "boot"} from supvan-cups' job.json: the
        boot id tells which run of the printer server knows the job, so a
        job id handed out again after a restart isn't taken for ours."""
        self.printers = printers
        self.config = config
        self.join_bytes = join_bytes
        self.job_progress = job_progress
        self.skip_labels = skip_labels
        self.watch = watch
        self.job_info = job_info
        self.log = log
        self.on_idle = on_idle
        self.was_busy = False
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.items: dict[str, dict] = {}
        self.paused = False
        self.misses: dict[int, int] = {}
        self.server_message = ""
        self.known: list[dict] = []      # the printers as last seen
        self.shared = False              # shared mode in effect (as last seen)
        self.waiting_logged: dict = {}
        self.errors: list[str] = []      # printer-server errors in this pass
        self.send_errors: dict[str, str] = {}   # item id -> why sending it failed
        self.sending: set[str] = set()           # items whose run is being handed over right now
        self.cancel_after_send: set[str] = set()  # ... and cancelled meanwhile
        self.canceling: dict[str, int] = {}      # items -> cancels under way; no more of them is sent
        self._load()
        self.thread = threading.Thread(target=self._run, name="print-queue", daemon=True)

    def start(self) -> None:
        if not self.thread.is_alive():
            self.thread.start()

    # ------------------------------------------------------------- storage

    def _load(self) -> None:
        try:
            state = json.loads((self.dir / "state.json").read_text())
            self.paused = bool(state.get("paused")) if isinstance(state, dict) else False
        except (OSError, ValueError, RecursionError):
            self.paused = False
        damaged = self.dir / "damaged"
        for d in self.dir.iterdir():
            if not d.is_dir() or d == damaged:
                continue
            try:
                item = json.loads((d / "item.json").read_text())
                if not isinstance(item, dict) or item.get("id") != d.name:
                    raise ValueError
                self.items[d.name] = _checked(item, d)
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                self._set_aside(d)

    def _set_aside(self, d: Path) -> None:
        """A half-written or damaged entry: moved to queue/damaged/ (the last
        few are kept for a look) instead of deleted, and logged."""
        damaged = self.dir / "damaged"
        try:
            damaged.mkdir(exist_ok=True)
            old = sorted(damaged.iterdir(), key=lambda x: x.stat().st_mtime)
            for x in old[:max(0, len(old) - MAX_DAMAGED_KEPT + 1)]:
                shutil.rmtree(x, ignore_errors=True)
            target = damaged / d.name
            shutil.rmtree(target, ignore_errors=True)
            d.rename(target)
            where = f"queue/damaged/{d.name}"
        except OSError:
            shutil.rmtree(d, ignore_errors=True)
            where = "deleted"
        self.log("error", f"A damaged queue entry couldn't be read and was set aside ({where})")

    def _save(self, item: dict) -> None:
        d = self.dir / item["id"]
        tmp = d / "item.json.tmp"
        _write_durable(tmp, json.dumps(item).encode())
        tmp.replace(d / "item.json")
        _fsync_dir(d)

    def _save_state(self) -> None:
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps({"paused": self.paused}))
        tmp.replace(self.dir / "state.json")

    def _store_bytes(self) -> int:
        total = 0
        for f in self.dir.rglob("*.pwg"):
            try:
                total += f.stat().st_size
            except OSError:
                pass
        return total

    # ------------------------------------------------------------- adding

    def add(self, name: str, size: str, parts: list[tuple], source: str,
            darkness: int | None = None, previews: list[bytes] | None = None,
            printer: str | None = None, pin: bool = False) -> dict:
        """Queue a print made of PWG documents (each ≤ the printer server's
        request limit) with their label counts — and optionally where each
        label starts in the document, so a run can take only some of them —
        and PNG pictures of its first different labels for the queue view.
        printer = where it goes in per-printer mode (None: the first
        printer); pin = there in every mode (darkness tests)."""
        previews = [p for p in (previews or []) if isinstance(p, bytes) and len(p) <= MAX_PREVIEW_BYTES
                    and p.startswith(b"\x89PNG\r\n\x1a\n")][:MAX_PREVIEWS]
        if not parts:
            raise QueueError("Nothing to print.")
        if printer is not None and not (isinstance(printer, str) and NAME_RE.match(printer)):
            raise QueueError("No such printer.")
        with self.lock:
            self._prune()
            pending = [i for i in self.items.values() if i["state"] not in FINISHED]
            if len(pending) >= MAX_PENDING:
                raise QueueError(f"The queue already holds {MAX_PENDING} prints — wait or cancel some.", 429)
            if self._store_bytes() + sum(len(p[0]) for p in parts) > MAX_STORE_BYTES:
                self._prune(force=True)
                if self._store_bytes() + sum(len(p[0]) for p in parts) > MAX_STORE_BYTES:
                    raise QueueError("The queue is full (disk space) — wait or cancel some prints.", 507)
            qid = uuid.uuid4().hex
            d = self.dir / qid
            d.mkdir()
            try:
                files = []
                for n, part in enumerate(parts, 1):
                    doc, labels = part[0], part[1]
                    index = list(part[2]) if len(part) > 2 and part[2] is not None else None
                    if index is not None and (len(index) != labels or not index or index[0] != 4):
                        index = None
                    _write_durable(d / f"part-{n}.pwg", doc)
                    files.append({"file": f"part-{n}.pwg", "labels": labels, "state": "queued",
                                  "ipp": None, "sent_at": None, "group": None, "printer": None,
                                  "index": index})
                for n, png in enumerate(previews, 1):
                    (d / f"preview-{n}.png").write_bytes(png)
                order = max((i["order"] for i in self.items.values()), default=0) + 1
                item = {"id": qid, "name": name, "size": size, "source": source,
                        "labels": sum(p[1] for p in parts), "parts": files, "state": "queued",
                        "message": "", "created": time.time(), "finished": None, "order": order,
                        "darkness": darkness, "previews": len(previews),
                        "printer": printer, "pin": bool(pin and printer)}
                self._save(item)
                _fsync_dir(self.dir)
            except OSError:
                shutil.rmtree(d, ignore_errors=True)
                raise QueueError("Could not store the print (disk full?).", 507)
            self.items[qid] = item
            ahead = self._ahead(item)
        where = self._label(printer) if printer and (pin or not self.shared) and len(self.known) > 1 else ""
        self.log("info", f"Queued “{name}” — {_labels(item['labels'])}, {size} mm"
                 + (f", for {where}" if where else "")
                 + (f", {ahead} ahead" if ahead else "") + (f", {len(parts)} parts" if len(parts) > 1 else ""))
        self.wake.set()
        return self.view(qid)

    # ------------------------------------------------------------- printers

    def _label(self, name: str | None) -> str:
        for p in self.known:
            if p["name"] == name:
                return p.get("label") or name
        return name or "the printer"

    def _names(self) -> list[str]:
        return [p["name"] for p in self.known]

    def _uri(self, name: str | None) -> str:
        """The printer's IPP address; any printer's will do for a job (job ids
        are unique across the printer server)."""
        for p in self.known:
            if p["name"] == name:
                return p["uri"]
        if self.known:
            return self.known[0]["uri"]
        self.known = self.printers()   # raises IppError when unreachable
        if not self.known:
            raise ipp.IppError("supvan-cups is running but has no printer registered.")
        return self._uri(name)

    def _target(self, item: dict) -> str | None:
        """The printer a print goes to in per-printer mode (or pinned)."""
        names = self._names()
        if item.get("printer"):
            return item["printer"] if item["printer"] in names else None
        return names[0] if names else None

    def _eligible(self, item: dict, printer: dict) -> bool:
        if item.get("pin"):
            return item.get("printer") == printer["name"]
        if self.shared:
            return printer.get("size") is not None and printer["size"] == item["size"]
        return self._target(item) == printer["name"]

    # ------------------------------------------------------------- views

    def _lane(self, item: dict) -> tuple:
        """Which printer (or, shared, which roll size) a print waits for."""
        if item.get("pin"):
            return ("printer", item.get("printer"))
        if self.shared:
            return ("size", item["size"])
        return ("printer", self._target(item) or item.get("printer"))

    def _ahead(self, item: dict) -> int:
        if item["state"] not in ("queued",) + ACTIVE:
            return 0
        lane = self._lane(item)
        return sum(1 for i in self.items.values()
                   if i["state"] in ("queued",) + ACTIVE and i["order"] < item["order"] and self._lane(i) == lane)

    def _public(self, item: dict) -> dict:
        parts = item["parts"]
        done = sum(1 for p in parts if p["state"] == "done")
        current = next((n for n, p in enumerate(parts, 1) if p["state"] != "done"), len(parts))
        on = []
        for p in parts:
            if p["state"] == "sent":
                label = self._label(p.get("printer"))
                if label not in on:
                    on.append(label)
        return {
            "id": item["id"], "name": item["name"], "size": item["size"], "source": item["source"],
            "labels": item["labels"], "state": item["state"], "message": item["message"],
            "created": item["created"], "finished": item["finished"],
            "parts": len(parts), "parts_done": done, "part": current,
            "labels_done": sum(p["labels"] for p in parts if p["state"] == "done"),
            "printer": item.get("printer"), "pinned": bool(item.get("pin")),
            "on": on,
            "ahead": self._ahead(item),
            "previews": item.get("previews") or 0,
            "together": max(0, max((len(self._members(item, p)) for p in parts if p["state"] == "sent"),
                                   default=1) - 1),
            "can_cancel": item["state"] not in FINISHED,
            "can_move": item["state"] == "queued",
            "can_retry": item["state"] in RETRYABLE,
            "can_reprint": item["state"] == "done" and self._files_present(item),
            "can_remove": item["state"] in FINISHED,
        }

    def _files_present(self, item: dict) -> bool:
        d = self.dir / item["id"]
        return all((d / p["file"]).is_file() for p in item["parts"])

    def preview(self, qid: str, n: int) -> Path:
        """The file of picture `n` (1-based) of a print."""
        with self.lock:
            item = self._get(qid)
            if not (isinstance(n, int) and 1 <= n <= (item.get("previews") or 0)):
                raise QueueError("No such picture.", 404)
            path = self.dir / item["id"] / f"preview-{n}.png"
        if not path.is_file():
            raise QueueError("No such picture.", 404)
        return path

    def view(self, qid: str) -> dict:
        with self.lock:
            item = self.items.get(qid)
            if not item:
                raise QueueError("That print is no longer in the queue.", 404)
            return self._public(item)

    def listing(self) -> dict:
        with self.lock:
            self._prune()
            items = sorted(self.items.values(), key=lambda i: i["order"])
            pending = [self._public(i) for i in items if i["state"] not in FINISHED]
            finished = sorted((self._public(i) for i in items if i["state"] in FINISHED),
                              key=lambda i: i["finished"] or 0, reverse=True)
            return {"paused": self.paused, "pending": pending, "finished": finished,
                    "server": self.server_message, "shared": self.shared}

    def counts(self) -> dict:
        with self.lock:
            pending = [i for i in self.items.values() if i["state"] not in FINISHED]
            return {"pending": len(pending),
                    "labels": sum(i["labels"] for i in pending),
                    "paused": self.paused}

    # ------------------------------------------------------------- actions

    def _get(self, qid: str) -> dict:
        item = self.items.get(qid)
        if not item:
            raise QueueError("That print is no longer in the queue.", 404)
        return item

    def cancel(self, qid: str) -> dict:
        """Cancel a print. Its jobs that hold only its labels are cancelled
        at the printer server; from a run it shares with other prints, only
        its labels are left out (see _cancel_in_run). When that can't be
        done safely (the printer server doesn't answer), nothing is changed
        and the cancel is refused — rather than showing "Cancelled" for a
        print that may still come out (and print again on Retry)."""
        with self.lock:
            item = self._get(qid)
            if item["state"] in FINISHED:
                return self._public(item)
            if qid in self.sending:      # being handed over right now: cancelled right after
                self.cancel_after_send.add(qid)
                item["message"] = "Cancelling…"
                self._save(item)
                return self._public(item)
            own, shared_runs = [], []
            for p in item["parts"]:
                if p["state"] != "sent":
                    continue
                members = self._members(item, p)
                if len(members) > 1:
                    shared_runs.append((p, members))
                else:
                    own.append(p)
            # The printer server is asked without the lock: until that's
            # settled, the worker must not send another part (see _pick).
            self.canceling[qid] = self.canceling.get(qid, 0) + 1
        try:
            return self._cancel_sent(item, own, shared_runs)
        finally:
            with self.lock:
                self.canceling[qid] -= 1
                if not self.canceling[qid]:
                    del self.canceling[qid]
            self.wake.set()

    def _cancel_sent(self, item: dict, own: list[dict], shared_runs: list[tuple]) -> dict:
        """The part of cancel() that talks to the printer server."""
        qid = item["id"]
        for p, members in shared_runs:
            self._cancel_in_run(item, p, members)   # raises QueueError: refused, nothing more changed
        printed = []
        for p in own:
            if self._cancel_own(item, p):
                printed.append(p)
        with self.lock:
            self.send_errors.pop(qid, None)
            for p in printed:
                p["state"] = "done"
            if item["state"] not in FINISHED:
                for p in item["parts"]:
                    if p["state"] in ("queued", "sent"):
                        p["state"] = "canceled"
                if printed and all(p["state"] == "done" for p in item["parts"]):
                    self._finish(item, "done", "Already printed when you cancelled")
                    self.log("info", f"Too late to cancel “{item['name']}”: it had already printed")
                else:
                    self._finish(item, "canceled", "")
                    self.log("info", f"Cancelled “{item['name']}”")
        return self.view(qid)

    def _cancel_own(self, item: dict, part: dict) -> bool:
        """Cancel the job that holds only this part. True if it turned out to
        have printed completely already. QueueError (503) when the printer
        server doesn't answer: the entry is left as it is then. (The request
        may still reach the server once it answers again - a frozen server's
        system keeps it - so the message doesn't promise that nothing
        happens; the queue follows the server's own state either way.)"""
        refuse = ("Couldn't confirm the cancel: the printer server isn't answering. The print may "
                  "still come out, or the cancel may still go through once the server answers — "
                  "the queue will show which. Try again in a moment.")
        if part["state"] != "sent" or not part["ipp"]:
            return False
        uri = self._uri(part.get("printer"))
        try:
            ipp.cancel_job(uri, part["ipp"])
            return False
        except ipp.IppError as e:
            if e.status == ipp.NOT_FOUND:
                return False      # gone already: nothing more to stop
            try:
                state = ipp.get_job(uri, part["ipp"])["state"]
            except ipp.IppError as e2:
                if e2.status == ipp.NOT_FOUND:
                    return False
                raise QueueError(refuse, 503)
        if state == "completed":
            return True
        if state in ("canceled", "aborted"):
            return False
        raise QueueError(refuse, 503)

    def _cancel_in_run(self, item: dict, part: dict, members: list[tuple[dict, dict]]) -> None:
        """Cancel one print of a joined run: supvan-cups leaves its labels out
        of the running job and continues it the way it does after an opened
        lid (patch 12) - the others keep printing in the same job.

        If that can't be done (the printer server isn't answering), the
        entry is left as it is and the cancel is refused: stopping the run and sending
        the rest again could print labels twice, because whether and how far
        the run got can't be known then."""
        refuse = ("Couldn't confirm leaving just this print out: the printer server isn't "
                  "answering. It may still print, or still be left out once the server answers. "
                  "Try again in a moment.")
        job, first, count = part["ipp"], part.get("offset"), part["labels"]
        try:
            job_state = ipp.get_job(self._uri(part.get("printer")), job)["state"]
        except ipp.IppError:
            raise QueueError(refuse, 503)
        if job_state == "completed":   # the run ended before the cancel arrived
            with self.lock:
                for m, p in members:
                    if p["state"] == "sent":
                        p["state"] = "done"
                        self._after_part(m, "Already printed when you cancelled" if m is item else "")
            self.log("info", f"Too late to cancel \u201c{item['name']}\u201d: its run had already finished")
            return
        answer = self.skip_labels(job, first, count) if first is not None else None
        if answer and answer.get("ended") and isinstance(answer.get("printed"), int):
            # The run had ended (just now): its count tells whether this
            # print's labels came out.
            out = max(0, min(answer["printed"] - first, count))
            with self.lock:
                if part["state"] == "sent":
                    if out >= count:
                        part["state"] = "done"
                        self._after_part(item, "Already printed when you cancelled")
                    else:
                        part["state"] = "canceled"
                        self._mark_printed(item, part, out)
                        if not [p for p in item["parts"] if p["state"] in ("queued", "sent")]:
                            self._finish(item, "canceled",
                                         f"{out} of its {_labels(count)} had already printed" if out else "")
            self.log("info", f"Cancel of \u201c{item['name']}\u201d came as its run ended"
                     + (": it had already printed" if out >= count else ""))
            return
        if not (answer and answer.get("ok")):
            raise QueueError(refuse, 503)
        with self.lock:
            if part["state"] != "sent":
                return
            part["state"] = "canceled"
            others = [p for p in item["parts"] if p is not part and p["state"] in ("queued", "sent")]
            if not others:
                self._finish(item, "canceled", "")
        self.log("info", f"Cancelled \u201c{item['name']}\u201d — the printer leaves its labels out "
                         "and continues the run with the others")
        # How far the run had got is recorded when it stops (supvan-cups
        # counts at run boundaries, not live): look a moment later and say
        # whether this print's labels were already out.
        if len(item["parts"]) == 1:
            threading.Thread(target=self._settle_cancel, args=(item["id"], job, first, count,
                                                               answer.get("printed"), answer.get("running")),
                             daemon=True, name="cancel-settle").start()

    def _settle_cancel(self, qid: str, job: int, first: int, count: int, before, running) -> None:
        position = before if isinstance(before, int) else None
        if running:
            until = time.time() + 8
            while time.time() < until:
                time.sleep(0.4)
                now = self.job_progress(job)
                if isinstance(now, int) and now != before:
                    position = now
                    break
        if position is None or position <= first:
            return   # none of its labels had come out: "Cancelled" is right
        out = min(position - first, count)
        with self.lock:
            item = self.items.get(qid)
            if not item or item["state"] != "canceled" or item["message"]:
                return
            if out >= count:
                for p in item["parts"]:
                    if p["state"] == "canceled":
                        p["state"] = "done"
                self._finish(item, "done", "Already printed when you cancelled")
                self.log("info", f"Too late to cancel \u201c{item['name']}\u201d: its labels were already out")
            else:
                part = next((p for p in item["parts"] if p["state"] == "canceled"), None)
                if part is not None:
                    self._mark_printed(item, part, out)   # so Retry prints only the rest
                self._finish(item, "canceled", f"{out} of its {_labels(count)} had already printed")

    def retry(self, qid: str) -> dict:
        """Queue the unfinished parts of a failed/canceled/interrupted print again."""
        with self.lock:
            item = self._get(qid)
            if item["state"] not in RETRYABLE:
                raise QueueError("Only failed, canceled or interrupted prints can be retried.")
            if not self._files_present(item):
                raise QueueError("This print's data is gone — print it again from the design or upload.")
            for p in item["parts"]:
                if p["state"] != "done":
                    p.update(state="queued", ipp=None, sent_at=None, group=None, offset=None, printer=None,
                             boot=None)
            item.update(state="queued", message="", finished=None,
                        order=max(i["order"] for i in self.items.values()) + 1)
            self._save(item)
            left = sum(p["labels"] for p in item["parts"] if p["state"] != "done")
            self.log("info", f"Retrying “{item['name']}” ({_labels(left)} not known to have printed)")
        self.wake.set()
        return self.view(qid)

    def reprint(self, qid: str) -> dict:
        """A finished print, once more, as a new queue entry."""
        with self.lock:
            item = self._get(qid)
            if item["state"] not in FINISHED or not self._files_present(item):
                raise QueueError("This print can't be repeated from here any more.")
            d = self.dir / item["id"]
            parts = self._merged([((d / p["file"]).read_bytes(), p["labels"], p.get("index"))
                                  for p in item["parts"]])
            name, size, source, dark = item["name"], item["size"], item["source"], item.get("darkness")
            printer, pin = item.get("printer"), bool(item.get("pin"))
            previews = []
            for n in range(1, (item.get("previews") or 0) + 1):
                try:
                    previews.append((d / f"preview-{n}.png").read_bytes())
                except OSError:
                    break
        return self.add(name, size, parts, source, dark, previews, printer=printer, pin=pin)

    def _merged(self, parts: list[tuple]) -> list[tuple]:
        """Consecutive parts (with label indexes) joined back up to the request
        limit — a print the shared queue cut into runs of a few labels is
        reprinted as few jobs as possible."""
        out: list[tuple] = []
        for doc, labels, index in parts:
            if (out and index and out[-1][2] and len(out[-1][0]) + len(doc) - 4 <= self.join_bytes
                    and len(out[-1][2]) + labels <= MAX_PARTS):
                pdoc, plabels, pindex = out[-1]
                shift = len(pdoc) - 4
                out[-1] = (pdoc + doc[4:], plabels + labels, pindex + [o + shift for o in index])
            else:
                out.append((doc, labels, list(index) if index else None))
        return out

    def move(self, qid: str, where: str) -> dict:
        """Reorder a waiting print: up, down, top or bottom among the queued ones."""
        with self.lock:
            item = self._get(qid)
            if item["state"] != "queued":
                raise QueueError("Only prints that haven't started can be moved.")
            queued = sorted((i for i in self.items.values() if i["state"] == "queued"),
                            key=lambda i: i["order"])
            idx = queued.index(item)
            target = {"up": idx - 1, "down": idx + 1, "top": 0, "bottom": len(queued) - 1}.get(where)
            if target is None:
                raise QueueError("Move where? (up, down, top or bottom)")
            target = max(0, min(len(queued) - 1, target))
            queued.insert(target, queued.pop(idx))
            orders = sorted(i["order"] for i in queued)
            for i, o in zip(queued, orders):
                if i["order"] != o:
                    i["order"] = o
                    self._save(i)
            self.log("info", f"Moved “{item['name']}” {where} in the queue")
        self.wake.set()
        return self.view(qid)

    def remove(self, qid: str) -> None:
        with self.lock:
            item = self._get(qid)
            if item["state"] not in FINISHED:
                raise QueueError("Cancel the print first.")
            self._delete(item)

    def clear_finished(self) -> int:
        with self.lock:
            done = [i for i in self.items.values() if i["state"] in FINISHED]
            for i in done:
                self._delete(i)
            if done:
                self.log("info", f"Cleared {len(done)} finished print{'s' if len(done) != 1 else ''} from the list")
            return len(done)

    def set_paused(self, paused: bool) -> None:
        with self.lock:
            changed = self.paused != bool(paused)
            self.paused = bool(paused)
            self._save_state()
        if changed:
            self.log("info", "Queue paused" if paused else "Queue resumed")
        self.wake.set()

    # ------------------------------------------------------------- internals

    def _delete(self, item: dict) -> None:
        self.items.pop(item["id"], None)
        self.send_errors.pop(item["id"], None)
        shutil.rmtree(self.dir / item["id"], ignore_errors=True)

    def _finish(self, item: dict, state: str, message: str) -> None:
        item.update(state=state, message=message, finished=time.time())
        self._save(item)

    def _after_part(self, item: dict, message: str = "") -> None:
        """A part of `item` ended: finish the print once none is printing or
        waiting to be sent, else keep it going."""
        states = [p["state"] for p in item["parts"]]
        if item["state"] in FINISHED:
            self._save(item)
            return
        if "sent" in states or "queued" in states:
            item["message"] = message or ("" if "sent" in states else item["message"])
            self._save(item)
            return
        if all(s == "done" for s in states):
            self._finish(item, "done", message)
            self.log("info", f"Printed “{item['name']}” — {_labels(item['labels'])}")
        elif "failed" in states:
            self._finish(item, "failed", message or item["message"] or "The printer server gave up on this print.")
        elif "lost" in states:
            self._finish(item, "interrupted", message or item["message"])
        else:
            self._finish(item, "canceled", message or item["message"])

    def _prune(self, force: bool = False) -> None:
        finished = sorted((i for i in self.items.values() if i["state"] in FINISHED),
                          key=lambda i: i["finished"] or 0, reverse=True)
        now = time.time()
        for n, item in enumerate(finished):
            old = now - (item["finished"] or now) > FINISHED_TTL_S
            if old or n >= MAX_FINISHED_KEPT or (force and item["state"] == "done"):
                self._delete(item)

    def _run(self) -> None:
        while True:
            delay = POLL_S
            try:
                delay = self._step()
            except Exception:  # never let the worker die
                print("print queue: unexpected error:\n" + traceback.format_exc(), flush=True)
                delay = SERVER_RETRY_S
            self.wake.wait(delay)
            self.wake.clear()

    def _members(self, item: dict, part: dict | None = None) -> list[tuple[dict, dict]]:
        """(item, part) of every print in the same sent job as `part` (default:
        the item's first part at the printer) — just itself unless joined."""
        if part is None:
            part = next((p for p in item["parts"] if p["state"] == "sent"), None)
        if part is None or part["state"] != "sent":
            return []
        if not part.get("group"):
            return [(item, part)]
        out = []
        for other in self.items.values():
            for p in other["parts"]:
                if p["state"] == "sent" and p.get("group") == part["group"] and p["ipp"] == part["ipp"]:
                    out.append((other, p))
        return sorted(out, key=lambda m: m[0]["order"])

    def _job_members(self, job: int) -> list[tuple[dict, dict]]:
        out = [(i, p) for i in self.items.values() for p in i["parts"]
               if p["state"] == "sent" and p["ipp"] == job]
        return sorted(out, key=lambda m: (m[1].get("offset") or 0, m[0]["order"]))

    def _active_jobs(self) -> dict[int, str | None]:
        """Jobs at the printer server -> the printer each was sent to."""
        return {p["ipp"]: p.get("printer") for i in self.items.values() for p in i["parts"]
                if p["state"] == "sent" and p["ipp"]}

    def _joinable(self, item: dict) -> bool:
        return (item["state"] == "queued" and item["source"] != "test" and not item.get("pin")
                and len(item["parts"]) == 1 and item["parts"][0]["state"] == "queued")

    def _split(self, item: dict, part: dict, n: int) -> dict:
        """Cut the first n labels of a queued part off into a part of its
        own, in front of the rest; returns the new first part. Needs the
        part's label index; new files are written before the item is saved,
        the old one removed after, so a crash leaves at worst a stray file."""
        index = part["index"]
        d = self.dir / item["id"]
        doc = (d / part["file"]).read_bytes()
        cut = index[n]
        taken = {int(p["file"][5:-4]) for p in item["parts"]}
        a, b = (max(taken) + 1, max(taken) + 2)
        if len(item["parts"]) + 1 > MAX_PARTS or b > 9999:
            raise OSError("too many parts")
        head = {**part, "file": f"part-{a}.pwg", "labels": n, "index": index[:n]}
        tail = {**part, "file": f"part-{b}.pwg", "labels": part["labels"] - n,
                "index": [4 + (o - cut) for o in index[n:]]}
        _write_durable(d / head["file"], doc[:cut])
        _write_durable(d / tail["file"], b"RaS2" + doc[cut:])
        at = item["parts"].index(part)
        item["parts"][at:at + 1] = [head, tail]
        self._save(item)
        try:
            (d / part["file"]).unlink()
        except OSError:
            pass
        return head

    def _mark_printed(self, item: dict, part: dict, n: int) -> None:
        """The first n labels of `part` are known to have come out: they
        become a done part of their own, so Retry sends only the rest."""
        if n <= 0:
            return
        if n >= part["labels"]:
            part["state"] = "done"
            return
        if not part.get("index"):
            return
        try:
            head = self._split(item, part, n)
        except OSError:
            return
        head["state"] = "done"
        self._save(item)

    def _pick(self, printer: dict, run: int) -> list[tuple[dict, dict, bytes]] | None:
        """What this printer prints next: the first print meant for it (prints
        already started first, so a multi-part print stays together), plus
        the prints right behind it that can share its run."""
        def has_queued(i):
            return any(p["state"] == "queued" for p in i["parts"])
        def at_printer(i):
            return any(p["state"] == "sent" for p in i["parts"])
        # Per printer: a started print first, so its parts stay together.
        # Shared: a print that is printing on another printer right now comes
        # after the prints still waiting — a new print doesn't wait until a
        # long one is handed out completely.
        key = ((lambda i: (at_printer(i), i["order"])) if self.shared
               else (lambda i: (i["state"] == "queued", i["order"])))
        candidates = sorted((i for i in self.items.values()
                             if i["state"] not in FINISHED and has_queued(i) and self._eligible(i, printer)
                             and i["id"] not in self.canceling),
                            key=key)
        for front in candidates:
            if not self.shared and any(p["state"] == "sent" for p in front["parts"]):
                continue       # per printer: a print's parts go one after another
            part = next(p for p in front["parts"] if p["state"] == "queued")
            # Split only where it helps: another printer has this roll too.
            # A print pinned to one printer, or a size only one printer has,
            # goes as a whole (each run is a job of its own, with a pause).
            twins = [p for p in self.known if p.get("size") == front["size"]]
            limit = run if self.shared and run > 0 and not front.get("pin") and len(twins) > 1 else 0
            if limit and part["labels"] > limit and part.get("index"):
                part = self._split(front, part, limit)
            doc = (self.dir / front["id"] / part["file"]).read_bytes()
            group = [(front, part, doc)]
            rest = [p for p in front["parts"] if p["state"] == "queued" and p is not part]
            if front["source"] == "test" or front.get("pin") or rest:
                return group
            size, labels = len(doc), part["labels"]
            behind = sorted((i for i in self.items.values()
                             if i["state"] == "queued" and i["order"] > front["order"]
                             and i["id"] not in self.canceling),
                            key=lambda i: i["order"])
            for other in behind:
                if not self._eligible(other, printer):
                    continue          # another printer's (or roll size's) print
                if (len(group) >= MAX_JOIN or not self._joinable(other) or other["size"] != front["size"]
                        or other.get("darkness") != front.get("darkness")):
                    break
                p = other["parts"][0]
                if limit and labels + p["labels"] > limit:
                    break
                try:
                    d = (self.dir / other["id"] / p["file"]).read_bytes()
                except OSError:
                    break
                if size + len(d) - 4 > self.join_bytes:
                    break
                group.append((other, p, d))
                size += len(d) - 4
                labels += p["labels"]
            return group
        return None

    def _step(self) -> float:
        """One pass over the printers: follow what they print, hand out what
        waits. Returns the delay until the next pass."""
        with self.lock:
            unfinished = [i for i in self.items.values() if i["state"] not in FINISHED]
            if not unfinished:
                if self.was_busy:  # just went idle: give memory back
                    self.was_busy = False
                    self.on_idle()
                if not self.watch():
                    return IDLE_S
            else:
                self.was_busy = True
        try:
            printers = self.printers()
        except ipp.IppError as e:
            return self._server_down(str(e))
        cfg = self.config() or {}
        with self.lock:
            self.known = printers
            self.shared = cfg.get("mode") == "shared" and len(printers) >= 2
            if not printers:
                return self._server_down("No printer found yet. Turn it on: through Home Assistant it shows up "
                                         "by itself within half a minute, otherwise restart supvan-printer-app.")
            if not unfinished:
                return WAIT_RECHECK_S
            run = cfg.get("run", 0) if isinstance(cfg.get("run"), int) else 0
            run = max(0, min(MAX_RUN, run))
            jobs = self._active_jobs()
        self.errors = []
        delays = [IDLE_S]
        for job, where in jobs.items():
            pr = next((p for p in printers if p["name"] == where), printers[0])
            delays.append(self._follow(job, pr))
        with self.lock:
            busy = set(self._active_jobs().values())
        for pr in printers:
            if pr["name"] in busy or self.paused or pr.get("wait"):
                continue
            with self.lock:
                try:
                    group = self._pick(pr, run)
                    if group:
                        self.sending.update(i["id"] for i, _, _ in group)
                except OSError:
                    group = None
                    self._fail_missing(pr)
            if group:
                delays.append(self._send(group, pr))
                busy.add(pr["name"])
        with self.lock:
            delays.append(self._explain(printers))
            self.server_message = self.errors[0] if self.errors else ""
        return min(delays)

    def _fail_missing(self, printer: dict) -> None:
        for i in self.items.values():
            if i["state"] not in FINISHED and self._eligible(i, printer) and not self._files_present(i):
                for p in i["parts"]:
                    if p["state"] == "queued":
                        p["state"] = "failed"
                self._after_part(i, "The print's data is missing on the server.")

    def _server_down(self, text: str) -> float:
        """The printer server can't be reached: prints wait; prints at the
        printer count as lost after a while."""
        with self.lock:
            if self.server_message != text:
                front = min((i for i in self.items.values() if i["state"] == "queued"),
                            key=lambda i: i["order"], default=None)
                if front or self._active_jobs():
                    self.log("warn", f"Printer server not reachable — prints wait: {text}")
            self.server_message = text
            for i in self.items.values():
                if i["state"] == "queued":
                    message = "Waiting for the printer server: " + text
                    if i["message"] != message:
                        i["message"] = message
                        self._save(i)
            for job in list(self._active_jobs()):
                self._missed(job)
        return SERVER_RETRY_S

    def _missed(self, job: int) -> None:
        self.misses[job] = self.misses.get(job, 0) + 1
        if self.misses[job] >= LOST_AFTER_MISSES:
            self._lost(job, "The printer server lost this print (restarted?).")

    def _lost(self, job: int, why: str) -> None:
        """The printer server no longer has this job: its prints are interrupted."""
        self.misses.pop(job, None)
        for member, p in self._job_members(job):
            p.update(state="lost", ipp=None, group=None)
            for x in member["parts"]:
                if x["state"] == "queued":
                    x["state"] = "lost"
            self._after_part(member, why + " Some labels may have come out — Retry sends what wasn't "
                                     "known to have printed again, so those may print twice.")
            self.log("error", f"“{member['name']}”: {why[0].lower() + why[1:]} Marked interrupted")

    def _explain(self, printers: list[dict]) -> float:
        """Say why prints that haven't gone out yet are waiting (in the
        print's message, and once per printer/roll size in the log)."""
        delay = IDLE_S
        multi = len(printers) > 1
        logged_now = set()
        for item in sorted(self.items.values(), key=lambda i: i["order"]):
            if (item["state"] in FINISHED or item["id"] in self.send_errors
                    or not any(p["state"] == "queued" for p in item["parts"])
                    or any(p["state"] == "sent" for p in item["parts"])):
                continue
            message, short, lane = ("", "", None) if self.paused else self._why_waiting(item, printers, multi)
            if message:
                delay = WAIT_RECHECK_S
                if lane not in logged_now and self.waiting_logged.get(lane) != short:
                    self.log("info", f"Holding the queue: {short}" if not multi else short)
                    self.waiting_logged[lane] = short
                logged_now.add(lane)
            if item["message"] != message:
                item["message"] = message
                self._save(item)
        for lane in [k for k in self.waiting_logged if k not in logged_now]:
            del self.waiting_logged[lane]
        return delay

    def _why_waiting(self, item: dict, printers: list[dict], multi: bool) -> tuple[str, str, object]:
        """(message for the print, short reason for the log, lane) — empty
        when it's simply its turn soon."""
        collect = " — prints collect here and go out together, in one run where they fit, once it's ready"
        lane = self._lane(item)
        if lane[0] == "printer":
            pr = next((p for p in printers if p["name"] == lane[1]), None)
            if pr is None:
                label = self._label(item.get("printer"))
                return (f"Waiting for the printer “{label}”: the printer server doesn't offer it "
                        "(it was off when the server started, or it was removed)",
                        f"“{label}” isn't available", lane)
            if pr.get("wait"):
                who = f"“{pr.get('label') or pr['name']}”" if multi else "the printer"
                short = f"{who}: {pr['wait']}" if multi else pr["wait"]
                return f"Waiting for {who}: {pr['wait']}{collect}", short, lane
            return "", "", lane
        matching = [p for p in printers if p.get("size") == item["size"]]
        if not matching:
            unknown = [p.get("label") or p["name"] for p in printers if not p.get("size")]
            text = f"Waiting for a printer with a {_size_words(item['size'])} roll"
            if unknown:
                text += " — confirm the roll size of " + ", ".join(f"“{u}”" for u in unknown) + " in Settings"
            return text, f"no printer has a {_size_words(item['size'])} roll", lane
        ready = [p for p in matching if not p.get("wait")]
        if not ready:
            p = matching[0]
            who = f"“{p.get('label') or p['name']}”"
            return f"Waiting for {who}: {p['wait']}{collect}", f"{who}: {p['wait']}", lane
        return "", "", lane

    def _send(self, group: list[tuple[dict, dict, bytes]], printer: dict) -> float:
        with self.lock:
            item, part = group[0][0], group[0][1]
            if item["state"] in FINISHED:
                self.sending.difference_update(i["id"] for i, _, _ in group)
                return 0.05
            n = item["parts"].index(part) + 1
            total = len(item["parts"])
            if len(group) > 1:
                name = f"{item['name']} + {len(group) - 1} more"
                doc = b"RaS2" + b"".join(d[4:] for _, _, d in group)  # one stream of pages
            else:
                name = item["name"] if total == 1 else f"{item['name']} ({n}/{total})"
                doc = group[0][2]
            uri = printer["uri"]
        try:
            job = ipp.print_job(uri, doc, name)
            info = self.job_info(job)     # which run of the printer server took it
        except ipp.IppError as e:
            text = str(e)
            with self.lock:
                self.sending.difference_update(i["id"] for i, _, _ in group)
                for qid in self.cancel_after_send & {i["id"] for i, _, _ in group}:
                    self.cancel_after_send.discard(qid)
                    threading.Thread(target=self._cancel_quietly, args=(qid,), daemon=True).start()
                if "refused the request" in text:
                    # The printer server looked at it and said no — retrying won't help.
                    for p in item["parts"]:
                        if p["state"] == "queued":
                            p["state"] = "failed"
                    self._after_part(item, text)
                    self.log("error", f"The printer server refused “{item['name']}”: {text}")
                    return 0.05
                if self.server_message != text:
                    self.log("warn", f"Printer server not reachable — “{item['name']}” waits: {text}")
                self.errors.append(text)
                self.send_errors[item["id"]] = text
                item["message"] = "Waiting for the printer server: " + text
                self._save(item)
            return SERVER_RETRY_S
        with self.lock:
            self.send_errors.pop(item["id"], None)
            ids = {i["id"] for i, _, _ in group}
            self.sending.difference_update(ids)
            cancel_now = self.cancel_after_send & ids
            self.cancel_after_send -= cancel_now
            # Finished another way while we were sending (shouldn't happen:
            # cancel waits): drop those; if nothing is left, stop the job.
            live = [(i, p) for i, p, _ in group if i["state"] not in FINISHED and p["state"] == "queued"]
            if not live:
                try:
                    ipp.cancel_job(uri, job)
                except ipp.IppError:
                    pass
                return 0.05
            gid = uuid.uuid4().hex if len(group) > 1 else None
            now = time.time()
            offsets, at = {}, 0
            for i, p, _ in group:          # where each print's labels sit in the run
                offsets[id(p)] = at
                at += p["labels"]
            boot = info.get("boot") if isinstance(info, dict) and isinstance(info.get("boot"), int) else None
            for i, p in live:
                p.update(state="sent", ipp=job, sent_at=now, group=gid, offset=offsets[id(p)],
                         printer=printer["name"], boot=boot)
                i.update(state="printing", message="Cancelling…" if i["id"] in cancel_now else "")
                self._save(i)
        for qid in cancel_now:     # cancelled while it was being handed over: now it can be
            threading.Thread(target=self._cancel_quietly, args=(qid,), daemon=True).start()
        where = f" on “{printer.get('label') or printer['name']}”" if len(self.known) > 1 else ""
        if len(group) > 1:
            labels = sum(p["labels"] for _, p in live)
            self.log("info", f"Sent {len(live)} prints as one run ({_labels(labels)}){where}: "
                     + ", ".join(f"“{i['name']}”" for i, _ in live) + f" — printer job {job}")
        else:
            labels = part["labels"]
            piece = (f" (part {n} of {total}, {_labels(labels)})" if total > 1 else "")
            self.log("info", f"Sent “{item['name']}”{piece} to the printer{where} — printer job {job}")
        return POLL_S

    def _cancel_quietly(self, qid: str) -> None:
        """A cancel that had to wait until its print was handed over."""
        try:
            self.cancel(qid)
        except QueueError as e:
            with self.lock:
                item = self.items.get(qid)
                if item and item["state"] not in FINISHED:
                    item["message"] = f"Couldn't cancel: {e}"
                    self._save(item)
            self.log("warn", f"Couldn't cancel a print right after it was handed over: {e}")

    def _follow(self, job_id: int, printer: dict) -> float:
        with self.lock:
            members = self._job_members(job_id)
            if not members:
                return 0.05
            sent_at = members[0][1].get("sent_at")
            boot = next((p["boot"] for _, p in members if isinstance(p.get("boot"), int)), None)
        if boot is not None:
            info = self.job_info(job_id)
            now_boot = info.get("boot") if isinstance(info, dict) else None
            if isinstance(now_boot, int) and now_boot != boot:
                with self.lock:
                    self._lost(job_id, "The printer server restarted while this print was at the printer.")
                return 0.05
        try:
            job = ipp.get_job(printer["uri"], job_id)
            created = job.get("created")
            foreign = ((created and sent_at and abs(created - sent_at) > JOB_CLOCK_SLACK_S)
                       or (job.get("owner") and job["owner"] not in OUR_OWNERS))
        except ipp.IppError as e:
            with self.lock:
                self.errors.append(str(e))
                self._missed(job_id)
            return POLL_S
        if foreign:     # the job id now belongs to another print: ours is gone
            with self.lock:
                self._lost(job_id, "The printer server lost this print (restarted?).")
            return 0.05
        printed = self.job_progress(job_id) if job["state"] == "aborted" else None
        with self.lock:
            self.misses.pop(job_id, None)
            members = self._job_members(job_id)
            if not members:
                return 0.05
            state = job["state"]
            if state == "completed":
                for member, p in members:
                    p["state"] = "done"
                for member in {id(m): m for m, _ in members}.values():
                    self._after_part(member)
                return 0.05
            if state == "aborted":
                why = job["message"] or "The printer server gave up on this print."
                for member, p in members:
                    off = p.get("offset") or 0
                    out = max(0, min(printed - off, p["labels"])) if isinstance(printed, int) else 0
                    if out >= p["labels"]:
                        p["state"] = "done"          # its labels came out before the failure
                        continue
                    p["state"] = "failed"
                    self._mark_printed(member, p, out)   # Retry sends only what's left
                    for x in member["parts"]:
                        if x["state"] == "queued":
                            x["state"] = "canceled"
                    member["message"] = why
                for member in {id(m): m for m, _ in members}.values():
                    if all(x["state"] == "done" for x in member["parts"]):
                        self._after_part(member)      # all its labels were out before the failure
                        continue
                    self._after_part(member, why)
                    self.log("error", f"“{member['name']}” failed: {why}")
                return 0.05
            if state == "canceled":
                for member, p in members:
                    p["state"] = "canceled"
                    for x in member["parts"]:
                        if x["state"] == "queued":
                            x["state"] = "canceled"
                for member in {id(m): m for m, _ in members}.values():
                    self._after_part(member, "Cancelled on the printer server.")
                    self.log("warn", f"“{member['name']}” was cancelled on the printer server")
                return 0.05
            if state in ("held", "stopped"):
                new_state, message = "waiting", printer.get("why") or "Printer not ready"
            else:
                new_state, message = "printing", ""
            first = members[0][0]
            for member in {id(m): m for m, _ in members}.values():
                if (member["state"], member["message"]) != (new_state, message):
                    if member is first:
                        if new_state == "waiting":
                            n = len({id(m) for m, _ in members})
                            self.log("warn", f"“{member['name']}”"
                                     + (f" and {n - 1} more" if n > 1 else "")
                                     + f" wait: {message}")
                        elif member["state"] == "waiting":
                            self.log("info", f"“{member['name']}” is printing again")
                    member.update(state=new_state, message=message)
                    self._save(member)
            return POLL_S
