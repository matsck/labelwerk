# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Stickerbox's own log: what the queue and the app did, in plain words.

Kept in memory (the last CAPACITY lines) and appended to STATE/events.log
(JSON lines), so it survives restarts. The file is cut back to the last
CAPACITY lines when it grows past MAX_FILE_BYTES. Shown in the app's log view
next to supvan-cups' lines; also printed to stdout (the journal).
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path

CAPACITY = 1000
MAX_FILE_BYTES = 1024 * 1024
MAX_MESSAGE = 2000
LEVELS = ("error", "warn", "info")


class EventLog:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.lines: deque[dict] = deque(maxlen=CAPACITY)
        self.next = 1
        self._load()

    def _load(self) -> None:
        try:
            raw = self.path.read_text(errors="replace").splitlines()[-CAPACITY:]
        except OSError:
            return
        for text in raw:
            try:
                line = json.loads(text)
            except (ValueError, RecursionError):
                continue
            if not (isinstance(line, dict) and isinstance(line.get("time"), (int, float))
                    and line.get("level") in LEVELS and isinstance(line.get("message"), str)):
                continue
            self.lines.append({"seq": self.next, "time": float(line["time"]), "level": line["level"],
                               "topic": str(line.get("topic", "app"))[:20],
                               "message": line["message"][:MAX_MESSAGE]})
            self.next += 1

    def add(self, level: str, topic: str, message: str) -> None:
        level = level if level in LEVELS else "info"
        message = "".join(ch for ch in str(message) if ch in "\t" or ch >= " ")[:MAX_MESSAGE]
        with self.lock:
            line = {"seq": self.next, "time": round(time.time(), 3), "level": level,
                    "topic": topic[:20], "message": message}
            self.next += 1
            self.lines.append(line)
            try:
                with self.path.open("a") as f:
                    f.write(json.dumps({k: line[k] for k in ("time", "level", "topic", "message")}) + "\n")
                if self.path.stat().st_size > MAX_FILE_BYTES:
                    self._compact()
            except OSError:
                pass  # disk trouble must not stop printing
        print(f"[{level}] {topic}: {message}", flush=True)

    def _compact(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps({k: l[k] for k in ("time", "level", "topic", "message")}) + "\n"
                               for l in self.lines))
        tmp.replace(self.path)

    def since(self, after: int, limit: int = CAPACITY) -> tuple[list[dict], int]:
        with self.lock:
            lines = [dict(l) for l in self.lines if l["seq"] > after]
            return lines[-limit:], self.next - 1
