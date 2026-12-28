# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
"""Minimal IPP/1.1 client: just enough to talk to supvan-cups.

Encodes Get-Printer-Attributes, Print-Job, Get-Job-Attributes, Get-Jobs and Cancel-Job
requests and decodes the plain (non-collection) attributes of the response.
Collection values are skipped, which is all we need: the loaded roll is in
`media-ready` as a keyword such as ``om_40x30mm_40x30mm``.
"""

from __future__ import annotations

import http.client
import itertools
import struct
import urllib.parse

# Operations
GET_PRINTER_ATTRIBUTES = 0x000B
PRINT_JOB = 0x0002
GET_JOB_ATTRIBUTES = 0x0009
GET_JOBS = 0x000A
CANCEL_JOB = 0x0008

# Delimiter tags
OPERATION = 0x01
JOB = 0x02
END = 0x03
PRINTER = 0x04
UNSUPPORTED = 0x05

# Value tags
INTEGER = 0x21
BOOLEAN = 0x22
ENUM = 0x23
TEXT = 0x41
NAME = 0x42
KEYWORD = 0x44
URI = 0x45
CHARSET = 0x47
LANGUAGE = 0x48
MIME = 0x49
BEG_COLLECTION = 0x34
END_COLLECTION = 0x37

JOB_STATES = {
    3: "pending",
    4: "held",
    5: "processing",
    6: "stopped",
    7: "canceled",
    8: "aborted",
    9: "completed",
}
PRINTER_STATES = {3: "idle", 4: "processing", 5: "stopped"}

_request_ids = itertools.count(1)


class IppError(Exception):
    """Talking to the printer server failed. `status`: the IPP status code
    when it answered and refused (e.g. NOT_FOUND), else None (no answer,
    garbled answer, HTTP error)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


NOT_FOUND = 0x0406           # client-error-not-found: no such job (any more)


def _attr(tag: int, name: str, values) -> bytes:
    if not isinstance(values, (list, tuple)):
        values = [values]
    out = bytearray()
    for i, value in enumerate(values):
        if tag in (INTEGER, ENUM):
            data = struct.pack(">i", value)
        elif tag == BOOLEAN:
            data = b"\x01" if value else b"\x00"
        else:
            data = str(value).encode("utf-8")
        key = name.encode() if i == 0 else b""
        out += struct.pack(">BH", tag, len(key)) + key
        out += struct.pack(">H", len(data)) + data
    return bytes(out)


def _request(op: int, printer_uri: str, operation_attrs: list[tuple], job_attrs=None) -> bytes:
    body = bytearray(struct.pack(">BBHI", 1, 1, op, next(_request_ids)))
    body.append(OPERATION)
    body += _attr(CHARSET, "attributes-charset", "utf-8")
    body += _attr(LANGUAGE, "attributes-natural-language", "en")
    body += _attr(URI, "printer-uri", printer_uri)
    for tag, name, value in operation_attrs:
        body += _attr(tag, name, value)
    if job_attrs:
        body.append(JOB)
        for tag, name, value in job_attrs:
            body += _attr(tag, name, value)
    body.append(END)
    return bytes(body)


def _decode_value(tag: int, data: bytes):
    if tag in (INTEGER, ENUM) and len(data) == 4:
        return struct.unpack(">i", data)[0]
    if tag == BOOLEAN and len(data) == 1:
        return data != b"\x00"
    if 0x40 <= tag <= 0x5F:
        return data.decode("utf-8", "replace")
    return data


def parse_response(raw: bytes) -> tuple[int, dict[str, list]]:
    """Return (status-code, {attribute-name: [values]}) across all groups.

    Any malformed response (truncated, lengths past the end) is an IppError,
    never a crash."""
    status, groups = parse_groups(raw)
    attrs: dict[str, list] = {}
    for _tag, group in groups:
        for k, v in group.items():
            attrs.setdefault(k, []).extend(v)
    return status, attrs


def parse_groups(raw: bytes) -> tuple[int, list[tuple[int, dict[str, list]]]]:
    """Return (status-code, [(group tag, {attribute-name: [values]})]) —
    one entry per attribute group, e.g. one per job in a Get-Jobs answer."""
    try:
        return _parse_response(raw)
    except (struct.error, IndexError, KeyError) as e:
        raise IppError(f"malformed IPP response from printer server ({e})") from e


MAX_RESPONSE = 4 * 1024 * 1024  # our requests get small answers


def _parse_response(raw: bytes) -> tuple[int, list[tuple[int, dict[str, list]]]]:
    if len(raw) < 8:
        raise IppError("short IPP response")
    _version, status, _rid = struct.unpack(">HHI", raw[:8])
    groups: list[tuple[int, dict[str, list]]] = []
    attrs: dict[str, list] = {}
    pos, name, depth = 8, None, 0
    while pos < len(raw):
        tag = raw[pos]
        pos += 1
        if tag == END:
            break
        if tag < 0x10:  # delimiter: new attribute group
            attrs = {}
            groups.append((tag, attrs))
            name = None
            continue
        (name_len,) = struct.unpack(">H", raw[pos : pos + 2])
        pos += 2
        key = raw[pos : pos + name_len].decode("utf-8", "replace")
        pos += name_len
        (value_len,) = struct.unpack(">H", raw[pos : pos + 2])
        pos += 2
        data = raw[pos : pos + value_len]
        if len(data) != value_len:
            raise IppError("truncated IPP response")
        pos += value_len
        if tag == BEG_COLLECTION:
            depth += 1
            continue
        if tag == END_COLLECTION:
            depth = max(0, depth - 1)
            continue
        if depth:
            continue  # inside a collection: not needed here
        if key:
            name = key
            attrs.setdefault(name, [])
        if name is not None:
            attrs[name].append(_decode_value(tag, data))
    return status, groups


def _post_groups(printer_uri: str, body: bytes, timeout: float) -> list[tuple[int, dict]]:
    raw = _exchange(printer_uri, body, timeout)
    status, groups = parse_groups(raw)
    _check_status(status, parse_response(raw)[1])
    return groups


def _check_status(status: int, attrs: dict) -> None:
    if status >= 0x0400:
        message = (attrs.get("status-message") or [""])[0]
        raise IppError(f"printer server refused the request (0x{status:04x}) {message}".strip(), status)


def _post(printer_uri: str, body: bytes, timeout: float) -> tuple[int, dict]:
    raw = _exchange(printer_uri, body, timeout)
    status, attrs = parse_response(raw)
    _check_status(status, attrs)
    return status, attrs


def _exchange(printer_uri: str, body: bytes, timeout: float) -> bytes:
    parsed = urllib.parse.urlparse(printer_uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or 631
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("POST", parsed.path or "/", body, {"Content-Type": "application/ipp"})
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise IppError("oversized response from printer server")
        if resp.status != 200:
            raise IppError(f"HTTP {resp.status} from printer server")
    except OSError as e:
        raise IppError(f"cannot reach printer server at {host}:{port}: {e}") from e
    except (http.client.HTTPException, ValueError) as e:   # garbled or cut-off answer
        raise IppError(f"garbled answer from the printer server at {host}:{port}: {e!r}") from e
    finally:
        conn.close()
    return raw


def get_printer_attributes(printer_uri: str, names: list[str], timeout: float = 5) -> dict:
    body = _request(
        GET_PRINTER_ATTRIBUTES,
        printer_uri,
        [(NAME, "requesting-user-name", "stickerbox"), (KEYWORD, "requested-attributes", names)],
    )
    return _post(printer_uri, body, timeout)[1]


def print_job(printer_uri: str, document: bytes, job_name: str, fmt: str = "image/pwg-raster",
              timeout: float = 30) -> int:
    body = _request(
        PRINT_JOB,
        printer_uri,
        [
            (NAME, "requesting-user-name", "stickerbox"),
            (NAME, "job-name", job_name[:200] or "label"),
            (MIME, "document-format", fmt),
        ],
    )
    _, attrs = _post(printer_uri, body + document, timeout)
    job_id = (attrs.get("job-id") or [None])[0]
    if not isinstance(job_id, int):
        raise IppError("printer server accepted the job but returned no job id")
    return job_id


def get_job(printer_uri: str, job_id: int, timeout: float = 5) -> dict:
    body = _request(
        GET_JOB_ATTRIBUTES,
        printer_uri,
        [
            (INTEGER, "job-id", job_id),
            (NAME, "requesting-user-name", "stickerbox"),
            (KEYWORD, "requested-attributes",
             ["job-state", "job-state-reasons", "job-state-message", "time-at-creation",
              "job-name", "job-originating-user-name"]),
        ],
    )
    return _job_dict((_post(printer_uri, body, timeout)[1]), job_id)


def _job_dict(attrs: dict, job_id: int | None = None) -> dict:
    state = (attrs.get("job-state") or [0])[0]
    created = (attrs.get("time-at-creation") or [None])[0]
    owner = (attrs.get("job-originating-user-name") or [""])[0]
    name = (attrs.get("job-name") or [""])[0]
    return {
        "name": name if isinstance(name, str) else "",
        "id": job_id if job_id is not None else (attrs.get("job-id") or [None])[0],
        "state": JOB_STATES.get(state, "unknown"),
        "reasons": [r for r in attrs.get("job-state-reasons", []) if r != "none"],
        "message": (attrs.get("job-state-message") or [""])[0],
        "created": created if isinstance(created, int) and created > 0 else None,
        "owner": owner if isinstance(owner, str) else "",
    }


def get_jobs(printer_uri: str, timeout: float = 5) -> list[dict]:
    """All jobs the printer server knows (any client), oldest first."""
    body = _request(
        GET_JOBS,
        printer_uri,
        [
            (NAME, "requesting-user-name", "stickerbox"),
            (KEYWORD, "which-jobs", "not-completed"),
            (KEYWORD, "requested-attributes",
             ["job-id", "job-state", "job-state-reasons", "job-state-message",
              "job-originating-user-name", "time-at-creation"]),
        ],
    )
    raw_status_groups = _post_groups(printer_uri, body, timeout)
    jobs = [_job_dict(g) for tag, g in raw_status_groups if tag == JOB and g.get("job-id")]
    return [j for j in jobs if isinstance(j["id"], int)]


def cancel_job(printer_uri: str, job_id: int, timeout: float = 5) -> None:
    body = _request(
        CANCEL_JOB,
        printer_uri,
        [(INTEGER, "job-id", job_id), (NAME, "requesting-user-name", "stickerbox")],
    )
    _post(printer_uri, body, timeout)
