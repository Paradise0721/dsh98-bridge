# -*- coding: utf-8 -*-
"""DSH-98 Bridge daemon - the single background state core.

One process owns:

* the device registry and the complete task state machine;
* an HTTP/1.0 gateway on ``0.0.0.0:<port>`` (Content-Length + Connection:
  close, no chunked encoding, GBK at the Win98/XP boundary);
* a UDP discovery responder on ``0.0.0.0:8081``;
* a read-only ``/dl`` share with SHA-256/CRC32 metadata;
* a local-only, secret-protected IPC surface for the manager / future GUI and
  MCP adapters.

The module deliberately has no Tkinter or MCP imports.  Closing those adapters
can never stop this daemon; only the authenticated loopback ``/shutdown`` (or a
signal) does.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit

try:  # package import (python -m dsh98_plugin.core.daemon)
    from dsh98_plugin.core import security as sec
except ImportError:  # direct script execution from dsh98_plugin/core
    import security as sec  # type: ignore[no-redef]

try:
    import msvcrt  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DAEMON_VERSION = "1.4.0"
PROTO_VERSION = 1
DEFAULT_HTTP_PORT = 8765
DEFAULT_UDP_PORT = 8081
DISCOVERY_REQUEST = b"DISCOVER_DSH98_HOST"
DISCOVERY_PREFIX = "DSH98_HOST|"
BRIDGE_FILE_NAME = "dsh_bridge.json"
BRIDGE_TOKEN_HEADER = "X-Bridge-Token"
MAX_HTTP_BODY = 2 * 1024 * 1024
# v1.3.0: nt5 devices may stage/serve up to 25 MiB; everything else stays at
# the 2 MiB safety ceiling.  /ipc/share picks the tier from ?device_id=.
MAX_STAGE_BODY = sec.MAX_PUSH_BYTES_NT5
MAX_DOWNLOAD_BYTES = sec.MAX_PUSH_BYTES_NT5
# v1.4.0: device -> host pulls arrive as sequential POST /upload chunks of at
# most 256 KiB and are verified as a whole before the atomic rename.
MAX_UPLOAD_CHUNK = 256 * 1024
MAX_TASK_TTL = 3600.0
HTTP_HOST = "0.0.0.0"
LOOPBACK = "127.0.0.1"

TASK_QUEUED = "QUEUED"
TASK_DELIVERED = "DELIVERED"
TASK_ACKED = "ACKED"
TASK_RUNNING = "RUNNING"
TASK_COMPLETED = "COMPLETED"
TASK_FAILED = "FAILED"
TASK_CANCEL_REQUESTED = "CANCEL_REQUESTED"
TASK_CANCELLED = "CANCELLED"
TASK_EXPIRED = "EXPIRED"

TASK_ACTIVE = {
    TASK_QUEUED, TASK_DELIVERED, TASK_ACKED, TASK_RUNNING, TASK_CANCEL_REQUESTED,
}
TASK_TERMINAL = {TASK_COMPLETED, TASK_FAILED, TASK_CANCELLED, TASK_EXPIRED}
TASK_STATUSES = TASK_ACTIVE | TASK_TERMINAL

# v1.2.0 conversation sessions.  The daemon owns every session: the GUI and the
# native plugin only ever read them through loopback IPC.
SESSION_ID_RE = re.compile(r"^sess-[A-Za-z0-9_-]{4,48}$")
SESSION_HISTORY_TURNS = 10          # last 10 user/assistant pairs ...
SESSION_HISTORY_MESSAGES = 20       # ... i.e. at most 20 messages ...
SESSION_HISTORY_CHARS = 16000       # ... and at most 16,000 characters
SESSION_LIST_LIMIT = 30
SESSION_TITLE_CHARS = 24
SESSION_TITLE_MAX = 80
TOOL_DETAIL_MAX = 300
TOOL_DETAIL_FIELDS = (
    "filename", "remote_name", "name", "bytes", "size", "status",
    "queued", "verified", "task_id",
)


def summarize_tool_detail(item: Any) -> Optional[dict[str, str]]:
    """Compress one bridge tool record to <=300 chars of context.

    The history window only carries plain text, so the durable summary is what
    keeps the model aware of which file was queued in an earlier turn.
    """
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or item.get("tool") or "").strip()
    if not name:
        return None
    args = item.get("args") if isinstance(item.get("args"), dict) else {}
    result = item.get("result") if isinstance(item.get("result"), dict) else {}
    parts: list[str] = []
    for key in TOOL_DETAIL_FIELDS:
        value: Any = None
        if key in args:
            value = args.get(key)
        if value is None and key in result:
            value = result.get(key)
        if value is None and key in item:
            value = item.get(key)
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        parts.append(f"{key}={value}")
    summary = f"{name}: {', '.join(parts)}" if parts else f"{name}: 已执行"
    if len(summary) > TOOL_DETAIL_MAX:
        summary = summary[: TOOL_DETAIL_MAX - 3] + "..."
    return {"name": name, "summary": summary}


def normalize_tool_details(tools: Optional[list[str]],
                           tool_details: Any = None) -> list[dict[str, str]]:
    """Validate bridge-provided details, synthesizing one per tool name."""
    cleaned: list[dict[str, str]] = []
    if isinstance(tool_details, list):
        for item in tool_details[:24]:
            summary = summarize_tool_detail(item)
            if summary is not None:
                cleaned.append(summary)
    if not cleaned and tools:
        for name in tools[:24]:
            if isinstance(name, str) and name:
                cleaned.append({"name": name[:64], "summary": f"{name[:64]}: 已执行"})
    return cleaned

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200


# ---------------------------------------------------------------------------
# Filesystem / state helpers
# ---------------------------------------------------------------------------
def default_data_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    e = os.environ if env is None else env
    override = e.get("DSH98_DATA_DIR")
    if override:
        return Path(override)
    if os.name == "nt":
        base = e.get("LOCALAPPDATA") or e.get("APPDATA") or str(Path.home())
    else:
        base = e.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "DSH98"


@dataclass(frozen=True)
class RuntimePaths:
    data_dir: Path

    @property
    def state_file(self) -> Path:
        return self.data_dir / "daemon.json"

    @property
    def secret_file(self) -> Path:
        return self.data_dir / "ipc.secret"

    @property
    def lock_file(self) -> Path:
        return self.data_dir / "daemon.lock"

    @property
    def start_lock_file(self) -> Path:
        return self.data_dir / "start.lock"

    @property
    def security_file(self) -> Path:
        return self.data_dir / "security.json"

    @property
    def tasks_file(self) -> Path:
        return self.data_dir / "tasks.json"

    @property
    def audit_file(self) -> Path:
        return self.data_dir / "audit.log"

    @property
    def log_file(self) -> Path:
        return self.data_dir / "daemon.log"

    @property
    def share_dir(self) -> Path:
        return self.data_dir / "share"

    @property
    def sessions_dir(self) -> Path:
        return self.data_dir / "sessions"

    @property
    def pulls_dir(self) -> Path:
        return self.data_dir / "pulls"

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.share_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.pulls_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            for path, mode in ((self.data_dir, 0o700), (self.share_dir, 0o700),
                               (self.sessions_dir, 0o700), (self.pulls_dir, 0o700)):
                try:
                    os.chmod(path, mode)
                except OSError:
                    pass


def _atomic_write(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def write_json_atomic(path: Path, payload: Any, *, mode: int = 0o600) -> None:
    data = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
    _atomic_write(path, data, mode=mode)


def read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError, RecursionError):
        # ValueError covers JSONDecodeError and UnicodeDecodeError; a corrupt
        # session/index file must never escape as an uncaught exception.
        return None
    return value if isinstance(value, dict) else None


def read_state(paths: RuntimePaths) -> Optional[dict[str, Any]]:
    return read_json(paths.state_file)


def write_state(paths: RuntimePaths, state: Mapping[str, Any]) -> None:
    write_json_atomic(paths.state_file, dict(state), mode=0o600)


def remove_state_if(paths: RuntimePaths, instance_id: str) -> None:
    state = read_state(paths)
    if state and state.get("instance_id") == instance_id:
        try:
            paths.state_file.unlink()
        except OSError:
            pass


def pid_alive(pid: Any) -> bool:
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        process_query_limited = 0x1000
        synchronize = 0x00100000
        handle = kernel32.OpenProcess(process_query_limited | synchronize, False, pid_int)
        if not handle:
            return kernel32.GetLastError() == 5  # access denied => exists
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x00000102  # WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class FileLock:
    """Small cross-process advisory lock (msvcrt/fcntl), non-blocking polls."""

    def __init__(self, path: Path, *, timeout: float = 10.0, poll: float = 0.05) -> None:
        self.path = Path(path)
        self.timeout = timeout
        self.poll = poll
        self._handle = None
        self._fd: Optional[int] = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a+b")
        self._handle.seek(0, os.SEEK_END)
        if self._handle.tell() == 0:
            self._handle.write(b"\0")
            self._handle.flush()
        self._fd = self._handle.fileno()
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._handle.seek(0)
                if os.name == "nt":
                    assert msvcrt is not None
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                else:
                    assert fcntl is not None
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    self._close()
                    return False
                time.sleep(self.poll)

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            self._handle.seek(0)
            if os.name == "nt":
                assert msvcrt is not None
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)  # type: ignore[arg-type]
            else:
                assert fcntl is not None
                fcntl.flock(self._fd, fcntl.LOCK_UN)  # type: ignore[arg-type]
        except OSError:
            pass
        self._close()

    def _close(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None
            self._fd = None

    def __enter__(self) -> "FileLock":
        if not self.acquire():
            raise TimeoutError(f"could not lock {self.path}")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


# ---------------------------------------------------------------------------
# Task state machine
# ---------------------------------------------------------------------------
class TaskError(Exception):
    def __init__(self, code: str, message: str, *, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _task_id_ok(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", value) is not None


class TaskStore:
    """Persistent task lifecycle + idempotent offline retransmission."""

    def __init__(
        self,
        path: Path,
        *,
        now: Callable[[], float] = time.time,
        default_ttl: float = 300.0,
        redeliver_after: float = 5.0,
    ) -> None:
        self.path = Path(path)
        self._now = now
        self._default_ttl = max(0.1, float(default_ttl))
        self._redeliver_after = max(0.0, float(redeliver_after))
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        state = read_json(self.path)
        if not state:
            return
        tasks = state.get("tasks")
        if isinstance(tasks, dict):
            self._tasks = {str(k): v for k, v in tasks.items() if isinstance(v, dict)}

    def _save(self) -> None:
        write_json_atomic(self.path, {"version": 1, "tasks": self._tasks}, mode=0o600)

    def _iso(self, ts: Optional[float]) -> Optional[str]:
        return sec.utc_iso(ts) if ts is not None else None

    def _public(self, task: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "task_id": task["task_id"],
            "device_id": task["device_id"],
            "kind": task["kind"],
            "payload": task.get("payload", {}),
            "status": task["status"],
            "created_at": self._iso(task.get("created_at")),
            "updated_at": self._iso(task.get("updated_at")),
            "expires_at": self._iso(task.get("expires_at")),
            "delivered_at": self._iso(task.get("delivered_at")),
            "acked_at": self._iso(task.get("acked_at")),
            "started_at": self._iso(task.get("started_at")),
            "completed_at": self._iso(task.get("completed_at")),
            "cancel_requested_at": self._iso(task.get("cancel_requested_at")),
            "cancel_requested": task["status"] in (TASK_CANCEL_REQUESTED, TASK_CANCELLED),
            "delivery_count": int(task.get("delivery_count", 0)),
            "result": task.get("result"),
            "error": task.get("error"),
        }

    def _history(self, task: dict[str, Any], status: str, detail: Optional[str] = None) -> None:
        task["updated_at"] = self._now()
        entry: dict[str, Any] = {"status": status, "at": self._iso(task["updated_at"])}
        if detail:
            entry["detail"] = detail
        task.setdefault("history", []).append(entry)
        if len(task["history"]) > 64:
            task["history"] = task["history"][-64:]

    def enqueue(
        self,
        device_id: str,
        kind: str,
        payload: Mapping[str, Any],
        *,
        task_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        ttl: Optional[float] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if task_id is not None and not _task_id_ok(task_id):
                raise TaskError("TASK_ID_INVALID", "task_id must be 1..64 safe characters")
            if idempotency_key is not None and not _task_id_ok(idempotency_key):
                raise TaskError("IDEMPOTENCY_KEY_INVALID", "idempotency_key must be 1..64 safe characters")
            if task_id and task_id in self._tasks:
                existing = self._tasks[task_id]
                if existing["device_id"] != device_id:
                    raise TaskError("TASK_ID_CONFLICT", "task_id already belongs to another device", http_status=409)
                return self._public(existing)
            if idempotency_key:
                for existing in self._tasks.values():
                    if existing["device_id"] == device_id and existing.get("idempotency_key") == idempotency_key:
                        return self._public(existing)
            now = self._now()
            if ttl is None:
                ttl_value = self._default_ttl
            else:
                try:
                    ttl_value = float(ttl)
                except (TypeError, ValueError):
                    raise TaskError("TASK_TTL_INVALID", "ttl must be a number of seconds") from None
            if not 0.1 <= ttl_value <= MAX_TASK_TTL:
                raise TaskError("TASK_TTL_INVALID", f"ttl must be 0.1..{MAX_TASK_TTL:.0f} seconds")
            payload_dict = dict(payload or {})
            try:
                encoded = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise TaskError("TASK_PAYLOAD_INVALID", f"payload is not JSON serialisable: {exc}") from exc
            if len(encoded) > sec.MAX_PAYLOAD_BYTES:
                raise TaskError("TASK_PAYLOAD_TOO_LARGE", f"payload exceeds {sec.MAX_PAYLOAD_BYTES} bytes", http_status=413)
            new_id = task_id or ("task-" + uuid.uuid4().hex[:20])
            task: dict[str, Any] = {
                "task_id": new_id,
                "device_id": device_id,
                "kind": kind,
                "payload": payload_dict,
                "status": TASK_QUEUED,
                "created_at": now,
                "updated_at": now,
                "expires_at": now + ttl_value,
                "delivered_at": None,
                "acked_at": None,
                "started_at": None,
                "completed_at": None,
                "cancel_requested_at": None,
                "delivery_count": 0,
                "result": None,
                "error": None,
                "idempotency_key": idempotency_key,
                "history": [],
            }
            self._history(task, TASK_QUEUED)
            self._tasks[new_id] = task
            self._save()
            return self._public(task)

    def _owned(self, task_id: str, device_id: str) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "task not found", http_status=404)
        if task["device_id"] != device_id:
            raise TaskError("TASK_NOT_OWNED", "task belongs to another device", http_status=403)
        return task

    def get(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            task = self._tasks.get(task_id)
            return self._public(task) if task else None

    def list(self, *, device_id: Optional[str] = None, status: Optional[str] = None) -> list[dict[str, Any]]:
        with self._lock:
            if status is not None and status not in TASK_STATUSES:
                raise TaskError("TASK_STATUS_INVALID", f"unknown status {status!r}")
            result = [
                self._public(task) for task in self._tasks.values()
                if (device_id is None or task["device_id"] == device_id)
                and (status is None or task["status"] == status)
            ]
            result.sort(key=lambda item: (item.get("created_at") or "", item["task_id"]))
            return result

    def poll(self, device_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            self._sweep_locked()
            now = self._now()
            updated = False
            selected: list[dict[str, Any]] = []
            ordered = sorted(self._tasks.values(), key=lambda task: (task.get("created_at", 0.0), task["task_id"]))
            for task in ordered:
                if task["device_id"] != device_id:
                    continue
                if task["status"] == TASK_QUEUED:
                    task["status"] = TASK_DELIVERED
                    task["delivered_at"] = now
                    task["delivery_count"] = int(task.get("delivery_count", 0)) + 1
                    self._history(task, TASK_DELIVERED, "initial delivery")
                    updated = True
                elif task["status"] == TASK_DELIVERED:
                    delivered = task.get("delivered_at") or 0.0
                    if now - float(delivered) < self._redeliver_after:
                        continue
                    task["delivered_at"] = now
                    task["delivery_count"] = int(task.get("delivery_count", 0)) + 1
                    self._history(task, TASK_DELIVERED, "redelivery after offline/lost poll")
                    updated = True
                elif task["status"] != TASK_CANCEL_REQUESTED:
                    continue
                selected.append(self._public(task))
                if len(selected) >= max(1, limit):
                    break
            if updated:
                self._save()
            return selected

    def ack(self, device_id: str, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._owned(task_id, device_id)
            if task["status"] in TASK_TERMINAL or task["status"] in (TASK_ACKED, TASK_RUNNING):
                return self._public(task)
            if task["status"] == TASK_DELIVERED:
                task["status"] = TASK_ACKED
                task["acked_at"] = self._now()
                self._history(task, TASK_ACKED)
                self._save()
                return self._public(task)
            raise TaskError("TASK_INVALID_TRANSITION", f"cannot ACK a task in {task['status']}", http_status=409)

    def report(
        self,
        device_id: str,
        task_id: str,
        target_status: str,
        *,
        result: Any = None,
        error: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            task = self._owned(task_id, device_id)
            target = target_status.upper() if isinstance(target_status, str) else ""
            if target not in (TASK_RUNNING, TASK_COMPLETED, TASK_FAILED, TASK_CANCELLED):
                raise TaskError("TASK_STATUS_INVALID", f"unsupported result status {target_status!r}")
            if target == TASK_RUNNING:
                if task["status"] == TASK_RUNNING:
                    return self._public(task)
                if task["status"] != TASK_ACKED:
                    raise TaskError("TASK_INVALID_TRANSITION", f"cannot start from {task['status']}", http_status=409)
                task["status"] = TASK_RUNNING
                task["started_at"] = self._now()
                self._history(task, TASK_RUNNING)
                self._save()
                return self._public(task)
            if target in (TASK_COMPLETED, TASK_FAILED):
                if task["status"] == target:
                    return self._public(task)
                if task["status"] in TASK_TERMINAL:
                    raise TaskError("TASK_TERMINAL", f"task already {task['status']}", http_status=409)
                if task["status"] != TASK_RUNNING:
                    raise TaskError("TASK_INVALID_TRANSITION", f"cannot finish from {task['status']}", http_status=409)
                if target == TASK_COMPLETED:
                    try:
                        encoded = json.dumps(result, ensure_ascii=False).encode("utf-8")
                    except (TypeError, ValueError) as exc:
                        raise TaskError("TASK_RESULT_INVALID", f"result is not JSON serialisable: {exc}") from exc
                    if len(encoded) > sec.MAX_PAYLOAD_BYTES:
                        raise TaskError("TASK_RESULT_TOO_LARGE", f"result exceeds {sec.MAX_PAYLOAD_BYTES} bytes",
                                        http_status=413)
                task["status"] = target
                task["completed_at"] = self._now()
                if target == TASK_COMPLETED:
                    task["result"] = result
                    task["error"] = None
                else:
                    task["error"] = (error or "task failed")[:2000]
                self._history(task, target)
                self._save()
                return self._public(task)
            # CANCELLED: idempotent, and legal from any active/cancel-requested state.
            if task["status"] == TASK_CANCELLED:
                return self._public(task)
            if task["status"] in (TASK_COMPLETED, TASK_FAILED, TASK_EXPIRED):
                raise TaskError("TASK_TERMINAL", f"task already {task['status']}", http_status=409)
            task["status"] = TASK_CANCELLED
            task["completed_at"] = self._now()
            task["error"] = (error or "cancelled by client")[:2000]
            self._history(task, TASK_CANCELLED)
            self._save()
            return self._public(task)

    def cancel(self, task_id: str, *, reason: str = "cancelled by host") -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskError("TASK_NOT_FOUND", "task not found", http_status=404)
            if task["status"] in (TASK_CANCELLED, TASK_CANCEL_REQUESTED):
                return self._public(task)
            if task["status"] in TASK_TERMINAL:
                raise TaskError("TASK_TERMINAL", f"task already {task['status']}", http_status=409)
            task["status"] = TASK_CANCEL_REQUESTED
            task["cancel_requested_at"] = self._now()
            task["error"] = reason[:2000]
            self._history(task, TASK_CANCEL_REQUESTED, reason)
            self._save()
            return self._public(task)

    def cancel_for_device(self, device_id: str, *, reason: str = "device revoked") -> int:
        with self._lock:
            count = 0
            now = self._now()
            for task in self._tasks.values():
                if task["device_id"] == device_id and task["status"] in TASK_ACTIVE:
                    task["status"] = TASK_CANCELLED
                    task["completed_at"] = now
                    task["error"] = reason
                    self._history(task, TASK_CANCELLED, reason)
                    count += 1
            if count:
                self._save()
            return count

    def _sweep_locked(self) -> int:
        now = self._now()
        expired = 0
        for task in self._tasks.values():
            if task["status"] in TASK_ACTIVE and now >= float(task.get("expires_at", 0)):
                task["status"] = TASK_EXPIRED
                task["completed_at"] = now
                task["error"] = "task expired before completion"
                self._history(task, TASK_EXPIRED)
                expired += 1
        if expired:
            self._save()
        return expired

    def sweep_expired(self) -> int:
        with self._lock:
            return self._sweep_locked()

    def counts(self) -> dict[str, int]:
        with self._lock:
            result = {status: 0 for status in sorted(TASK_STATUSES)}
            for task in self._tasks.values():
                result[task["status"]] = result.get(task["status"], 0) + 1
            return result

    def total(self) -> int:
        with self._lock:
            return len(self._tasks)


# ---------------------------------------------------------------------------
# Conversation sessions (v1.2.0)
# ---------------------------------------------------------------------------
class SessionError(Exception):
    def __init__(self, code: str, message: str, *, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def valid_session_id(value: Any) -> bool:
    """Strict ``sess-...`` check; stops path traversal before any file access."""
    return isinstance(value, str) and SESSION_ID_RE.fullmatch(value) is not None


def session_title_from_text(text: str) -> str:
    """First sentence after whitespace folding, truncated to 24 characters."""
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if not normalized:
        return "新对话"
    for index, char in enumerate(normalized):
        if char in "。！？!?.;；":
            normalized = normalized[:index]
            break
    normalized = normalized.strip()
    if not normalized:
        return "新对话"
    return normalized[:SESSION_TITLE_CHARS]


def _clean_title(value: Any) -> str:
    if not isinstance(value, str):
        raise SessionError("SESSION_TITLE_INVALID", "title must be a string")
    title = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    if not title:
        raise SessionError("SESSION_TITLE_INVALID", "title must not be empty")
    return title[:SESSION_TITLE_MAX]


def _normalize_crlf(text: str) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def encode_gbk_segments(text: str, *, segment_bytes: int = 4096) -> list[bytes]:
    """Encode UTF-8 text to GBK in safe segments.

    Every segment boundary falls on a whole character, and a ``\\r\\n`` pair is
    kept inside one segment, so a downstream chunked writer can never emit half
    a GBK double-byte character or a bare CR.  Unencodable characters (emoji,
    rare CJK) become ``?`` instead of raising.
    """
    if not text:
        return []
    limit = max(64, int(segment_bytes))
    segments: list[bytes] = []
    current = bytearray()
    pending_cr = False
    for char in text:
        if pending_cr:
            piece = "\r" + char
            pending_cr = False
        elif char == "\r":
            pending_cr = True
            continue
        else:
            piece = char
        encoded = piece.encode("gbk", errors="replace")
        if current and len(current) + len(encoded) > limit:
            segments.append(bytes(current))
            current = bytearray()
        current.extend(encoded)
    if pending_cr:
        current.extend(b"\r")
    if current:
        segments.append(bytes(current))
    return segments


class SessionStore:
    """Persistent multi-turn conversations; the daemon is the only writer.

    Layout::

        <data_dir>/sessions/index.json          # device -> active session + metadata
        <data_dir>/sessions/<session_id>.json   # full message list for one session

    Only plain ``user``/``assistant`` text is kept.  Per-request device
    snapshots are never persisted, so history cannot mislead the model with a
    stale snapshot.
    """

    def __init__(
        self,
        root: Path,
        *,
        now: Callable[[], float] = time.time,
        history_turns: int = SESSION_HISTORY_TURNS,
        history_messages: int = SESSION_HISTORY_MESSAGES,
        history_chars: int = SESSION_HISTORY_CHARS,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_file = self.root / "index.json"
        self._now = now
        self._history_turns = max(1, int(history_turns))
        self._history_messages = max(2, int(history_messages))
        self._history_chars = max(1, int(history_chars))
        self._lock = threading.RLock()
        self._index: dict[str, Any] = {"version": 1, "devices": {}, "sessions": {}}
        self._load_index()

    # -- persistence -------------------------------------------------------
    def _iso(self, ts: Optional[float] = None) -> str:
        return sec.utc_iso(self._now() if ts is None else ts)

    def _load_index(self) -> None:
        state = read_json(self.index_file)
        if not state:
            return
        devices = state.get("devices")
        sessions = state.get("sessions")
        if isinstance(devices, dict):
            self._index["devices"] = {str(k): v for k, v in devices.items() if isinstance(v, dict)}
        if isinstance(sessions, dict):
            self._index["sessions"] = {str(k): v for k, v in sessions.items() if isinstance(v, dict)}

    def _save_index(self) -> None:
        write_json_atomic(self.index_file, self._index, mode=0o600)

    def _session_path(self, session_id: str) -> Path:
        if not valid_session_id(session_id):
            raise SessionError("SESSION_ID_INVALID", "session_id has an illegal format")
        return self.root / f"{session_id}.json"

    def _load_session(self, session_id: str) -> Optional[dict[str, Any]]:
        if not valid_session_id(session_id):
            return None
        data = read_json(self._session_path(session_id))
        if not data or data.get("session_id") != session_id:
            return None
        if not isinstance(data.get("messages"), list):
            data["messages"] = []
        return data

    def _save_session(self, session: Mapping[str, Any]) -> None:
        write_json_atomic(self._session_path(str(session["session_id"])), dict(session), mode=0o600)

    # -- index helpers -----------------------------------------------------
    def _entry(self, session_id: str) -> Optional[dict[str, Any]]:
        value = self._index["sessions"].get(session_id)
        return value if isinstance(value, dict) else None

    def _active_id(self, device_id: str) -> str:
        device = self._index["devices"].get(device_id)
        if isinstance(device, dict):
            value = device.get("active_session_id")
            if isinstance(value, str) and valid_session_id(value):
                return value
        return ""

    def _set_active(self, device_id: str, session_id: str) -> None:
        self._index["devices"][device_id] = {
            "active_session_id": session_id,
            "updated_at": self._iso(),
        }

    def _touch_entry(self, session: Mapping[str, Any], *, archived: Optional[bool] = None) -> None:
        entry = dict(self._entry(str(session["session_id"])) or {})
        entry.update({
            "session_id": session["session_id"],
            "device_id": session["device_id"],
            "title": session.get("title") or "新对话",
            "created_at": session.get("created_at"),
            "updated_at": session.get("updated_at"),
            "turn_count": int(session.get("turn_count") or 0),
            "archived": bool(session.get("archived")) if archived is None else bool(archived),
        })
        self._index["sessions"][str(session["session_id"])] = entry

    # -- public API --------------------------------------------------------
    def create(self, device_id: str, *, title: Optional[str] = None,
               activate: bool = True) -> dict[str, Any]:
        with self._lock:
            old_id = self._active_id(device_id)
            if old_id:
                old = self._load_session(old_id)
                if old is not None:
                    old["archived"] = True
                    self._save_session(old)
                    self._touch_entry(old, archived=True)
            session_id = "sess-" + uuid.uuid4().hex[:16]
            now = self._now()
            session: dict[str, Any] = {
                "version": 1,
                "session_id": session_id,
                "device_id": device_id,
                "title": _clean_title(title) if title else "新对话",
                "created_at": self._iso(now),
                "updated_at": self._iso(now),
                "archived": False,
                "turn_count": 0,
                "messages": [],
            }
            self._save_session(session)
            self._touch_entry(session)
            if activate:
                self._set_active(device_id, session_id)
            self._save_index()
            return session

    def ensure_active(self, device_id: str, *, first_text: str = "") -> dict[str, Any]:
        """Return the device's active session, creating one on first chat.

        A missing/corrupt session file is a safe downgrade: drop the stale
        binding/index entry and create a fresh active session.  The corrupt
        file itself is left on disk for forensics; it is never exposed again.
        """
        with self._lock:
            active = self._active_id(device_id)
            if active:
                session = self._load_session(active)
                if session is not None and session.get("device_id") == device_id:
                    return session
                self._index["devices"].pop(device_id, None)
                if self._index["sessions"].pop(active, None) is not None:
                    self._save_index()
            title = session_title_from_text(first_text) if first_text else "新对话"
            return self.create(device_id, title=title, activate=True)

    def activate(self, device_id: str, session_id: str) -> dict[str, Any]:
        if not valid_session_id(session_id):
            raise SessionError("SESSION_ID_INVALID", "session_id has an illegal format")
        with self._lock:
            session = self._load_session(session_id)
            if session is None:
                raise SessionError("SESSION_NOT_FOUND", "session not found", http_status=404)
            if session.get("device_id") != device_id:
                raise SessionError("SESSION_NOT_OWNED", "session belongs to another device", http_status=403)
            session["archived"] = False
            self._save_session(session)
            self._touch_entry(session, archived=False)
            self._set_active(device_id, session_id)
            self._save_index()
            return session

    def append_turn(
        self,
        device_id: str,
        session_id: str,
        user_text: str,
        assistant_text: str,
        *,
        tools: Optional[list[str]] = None,
        tool_details: Any = None,
    ) -> dict[str, Any]:
        """Atomically persist one user/assistant pair plus the tool summary.

        ``tool_details`` keeps a <=300-character summary of what each tool
        actually did (file name, byte count, queued/completed state) so the
        next turn's history does not lose the thread after a tool call.
        """
        if not valid_session_id(session_id):
            raise SessionError("SESSION_ID_INVALID", "session_id has an illegal format")
        with self._lock:
            session = self._load_session(session_id)
            if session is None:
                raise SessionError("SESSION_NOT_FOUND", "session not found", http_status=404)
            if session.get("device_id") != device_id:
                raise SessionError("SESSION_NOT_OWNED", "session belongs to another device", http_status=403)
            now = self._now()
            stamp = self._iso(now)
            tool_names = [str(name) for name in (tools or []) if isinstance(name, str) and name]
            details = normalize_tool_details(tool_names, tool_details)
            session["messages"].append({"role": "user", "text": user_text, "at": stamp, "tools": []})
            session["messages"].append({
                "role": "assistant", "text": assistant_text, "at": self._iso(now),
                "tools": tool_names, "tool_details": details,
            })
            session["turn_count"] = int(session.get("turn_count") or 0) + 1
            session["updated_at"] = stamp
            session["archived"] = False
            if session.get("title") in ("", "新对话"):
                session["title"] = session_title_from_text(user_text)
            self._save_session(session)
            self._touch_entry(session, archived=False)
            self._set_active(device_id, session_id)
            self._save_index()
            return session

    def history(self, session_id: str, *, device_id: Optional[str] = None) -> list[dict[str, str]]:
        """Newest complete (user, assistant) pairs, <=10 turns / 20 msgs / 16k chars.

        The window is always cut on pair boundaries: an assistant reply is
        never sent without its user message, so the model sees a history that
        starts with ``user`` and strictly alternates.
        """
        with self._lock:
            session = self._load_session(session_id)
            if session is None:
                return []
            if device_id is not None and session.get("device_id") != device_id:
                return []
            messages = [
                item for item in session.get("messages", [])
                if isinstance(item, dict)
                and item.get("role") in ("user", "assistant")
                and isinstance(item.get("text"), str)
                and item.get("text").strip()
            ]
            turns: list[tuple[dict[str, Any], dict[str, Any]]] = []
            index = 0
            while index < len(messages):
                if messages[index]["role"] == "user":
                    if index + 1 < len(messages) and messages[index + 1]["role"] == "assistant":
                        turns.append((messages[index], messages[index + 1]))
                        index += 2
                        continue
                index += 1
            selected: list[tuple[dict[str, Any], dict[str, Any]]] = []
            used = 0
            max_turns = max(1, min(self._history_turns, self._history_messages // 2))
            for user, assistant in reversed(turns):
                if len(selected) >= max_turns:
                    break
                pair_size = len(str(user["text"])) + len(str(assistant["text"]))
                if used + pair_size > self._history_chars:
                    break
                selected.append((user, assistant))
                used += pair_size
            selected.reverse()
            result: list[dict[str, str]] = []
            for user, assistant in selected:
                result.append({"role": "user", "text": str(user["text"])})
                history_text = str(assistant["text"])
                details = assistant.get("tool_details")
                if isinstance(details, list) and details:
                    summaries = [
                        str(item.get("summary"))
                        for item in details
                        if isinstance(item, dict) and item.get("summary")
                    ]
                    if summaries:
                        history_text += "\n[工具记录] " + " | ".join(summaries[:6])
                        if len(history_text) > 20000:
                            history_text = history_text[:20000]
                result.append({"role": "assistant", "text": history_text})
            return result

    def list_sessions(self, device_id: Optional[str] = None,
                      *, limit: int = SESSION_LIST_LIMIT) -> list[dict[str, Any]]:
        with self._lock:
            active = self._active_id(device_id) if device_id else ""
            rows: list[dict[str, Any]] = []
            for session_id, entry in self._index["sessions"].items():
                if not isinstance(entry, dict) or entry.get("device_id") is None:
                    continue
                if device_id is not None and entry.get("device_id") != device_id:
                    continue
                rows.append({
                    "session_id": session_id,
                    "device_id": entry.get("device_id"),
                    "title": str(entry.get("title") or "新对话"),
                    "created_at": entry.get("created_at"),
                    "updated_at": entry.get("updated_at"),
                    "turn_count": int(entry.get("turn_count") or 0),
                    "archived": bool(entry.get("archived")),
                    "is_active": bool(device_id) and session_id == active,
                })
            rows.sort(key=lambda item: (str(item.get("updated_at") or ""), item["session_id"]), reverse=True)
            return rows[:max(1, min(int(limit), SESSION_LIST_LIMIT))]

    def get(self, session_id: str, *, device_id: Optional[str] = None) -> dict[str, Any]:
        if not valid_session_id(session_id):
            raise SessionError("SESSION_ID_INVALID", "session_id has an illegal format")
        with self._lock:
            session = self._load_session(session_id)
            if session is None:
                raise SessionError("SESSION_NOT_FOUND", "session not found", http_status=404)
            if device_id is not None and session.get("device_id") != device_id:
                raise SessionError("SESSION_NOT_OWNED", "session belongs to another device", http_status=403)
            return session

    def rename(self, session_id: str, title: Any) -> dict[str, Any]:
        if not valid_session_id(session_id):
            raise SessionError("SESSION_ID_INVALID", "session_id has an illegal format")
        with self._lock:
            session = self._load_session(session_id)
            if session is None:
                raise SessionError("SESSION_NOT_FOUND", "session not found", http_status=404)
            session["title"] = _clean_title(title)
            session["updated_at"] = self._iso()
            self._save_session(session)
            self._touch_entry(session)
            self._save_index()
            return session

    def delete(self, session_id: str) -> bool:
        if not valid_session_id(session_id):
            raise SessionError("SESSION_ID_INVALID", "session_id has an illegal format")
        with self._lock:
            if self._entry(session_id) is None and not self._session_path(session_id).exists():
                raise SessionError("SESSION_NOT_FOUND", "session not found", http_status=404)
            for device_id, device in list(self._index["devices"].items()):
                if isinstance(device, dict) and device.get("active_session_id") == session_id:
                    self._index["devices"].pop(device_id, None)
            self._index["sessions"].pop(session_id, None)
            try:
                self._session_path(session_id).unlink()
            except OSError:
                pass
            self._save_index()
            return True

    def transcript(self, session_id: str, *, device_id: Optional[str] = None) -> str:
        """Assemble the full conversation as GBK-friendly CRLF plain text."""
        session = self.get(session_id, device_id=device_id)
        lines = [
            "===== DSH-98 对话记录 =====",
            f"会话：{session.get('title') or '新对话'}",
            f"会话 ID：{session.get('session_id')}",
            f"设备：{session.get('device_id')}",
            f"轮数：{int(session.get('turn_count') or 0)}",
            f"更新时间：{session.get('updated_at')}",
            "",
        ]
        for item in session.get("messages", []):
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            label = "我" if role == "user" else "DSH"
            lines.append("----------------------------------------")
            lines.append(f"[{item.get('at')}] {label}")
            lines.append(str(item.get("text") or ""))
            tools = item.get("tools")
            if role == "assistant" and isinstance(tools, list) and tools:
                lines.append("工具调用：" + ", ".join(str(name) for name in tools))
            details = item.get("tool_details")
            if role == "assistant" and isinstance(details, list):
                for detail in details[:6]:
                    if isinstance(detail, dict) and detail.get("summary"):
                        lines.append("工具记录：" + str(detail["summary"]))
            lines.append("")
        return _normalize_crlf("\n".join(lines))

    def count(self) -> int:
        with self._lock:
            return len(self._index["sessions"])


# ---------------------------------------------------------------------------
# Daemon configuration / runtime
# ---------------------------------------------------------------------------
@dataclass
class DaemonConfig:
    data_dir: Path
    http_port: int = DEFAULT_HTTP_PORT
    udp_port: int = DEFAULT_UDP_PORT
    advertise_ip: str = ""
    chat_backend: str = "dsh"
    chat_timeout: float = 110.0
    task_ttl: float = 300.0
    redeliver_after: float = 5.0
    pair_window: float = sec.PAIRING_RATE_WINDOW
    pair_attempts: int = sec.PAIRING_MAX_ATTEMPTS
    log_level: str = "INFO"


class HttpError(Exception):
    def __init__(self, code: str, message: str, *, http_status: int, retry_after: Optional[int] = None,
                 headers: Optional[dict[str, str]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retry_after = retry_after
        self.headers = headers or {}


class Dsh98Daemon:
    def __init__(self, config: DaemonConfig) -> None:
        self.config = config
        self.paths = RuntimePaths(config.data_dir)
        self.paths.ensure()
        self.instance_id = uuid.uuid4().hex
        self.started_at = time.time()
        self.stop_event = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._shutdown_started = False
        self._lock: Optional[FileLock] = None
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.udp_socket: Optional[socket.socket] = None
        self.http_port = 0
        self.udp_port = 0
        self.logger = self._make_logger()
        self.security = sec.SecurityManager(
            self.paths.data_dir,
            pairing_ttl=sec.PAIRING_TTL_SECONDS,
            rate_window=config.pair_window,
            max_attempts=config.pair_attempts,
        )
        self.tasks = TaskStore(
            self.paths.tasks_file,
            default_ttl=config.task_ttl,
            redeliver_after=config.redeliver_after,
        )
        self.sessions = SessionStore(self.paths.sessions_dir)
        self.ipc_secret = ""
        # v1.3.0: whole-file digest cache so a 256 KB ranged download does not
        # re-hash a 25 MiB file on every chunk request.
        self._digest_cache: dict[tuple[str, int, int], tuple[str, str]] = {}
        # v1.4.0: serialise chunk writes for one device pull without blocking
        # unrelated HTTP handlers.
        self._pull_lock = threading.Lock()
        self._http_thread: Optional[threading.Thread] = None
        self._udp_thread: Optional[threading.Thread] = None
        self._sweeper_thread: Optional[threading.Thread] = None

    # -- logging -----------------------------------------------------------
    def _make_logger(self) -> logging.Logger:
        logger = logging.getLogger(f"dsh98.daemon.{id(self)}")
        logger.setLevel(getattr(logging, self.config.log_level.upper(), logging.INFO))
        logger.propagate = False
        handler = logging.FileHandler(self.paths.log_file, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        return logger

    def _load_or_create_secret(self) -> str:
        env_secret = os.environ.get("DSH98_IPC_SECRET")
        secret = env_secret.strip() if env_secret else ""
        if not secret:
            try:
                secret = self.paths.secret_file.read_text(encoding="ascii").strip()
            except OSError:
                secret = ""
        if len(secret) < 32:
            secret = secrets.token_hex(32)
        _atomic_write(self.paths.secret_file, secret.encode("ascii"), mode=0o600)
        return secret

    # -- lifecycle ---------------------------------------------------------
    def run(self) -> int:
        self._lock = FileLock(self.paths.lock_file, timeout=0.0)
        if not self._lock.acquire():
            self.logger.warning("another daemon already holds the singleton lock")
            return 3
        try:
            self.ipc_secret = self._load_or_create_secret()
            if not self._bind_http() or not self._bind_udp():
                return 2
            write_state(self.paths, self._state_payload())
            self._start_threads()
            self._install_signals()
            self.logger.info(
                "daemon started pid=%s http=%s udp=%s data=%s",
                os.getpid(), self.http_port, self.udp_port, self.paths.data_dir,
            )
            while not self.stop_event.wait(0.2):
                pass
            self._shutdown()
            return 0
        except Exception:
            self.logger.exception("daemon crashed")
            return 1
        finally:
            self._teardown()
            if self._lock is not None:
                self._lock.release()
                self._lock = None

    def _bind_http(self) -> bool:
        try:
            self.httpd = ThreadingHTTPServer((HTTP_HOST, int(self.config.http_port)), _make_handler(self))
            self.httpd.daemon_threads = True
            self.http_port = int(self.httpd.server_address[1])
            return True
        except OSError as exc:
            self.logger.error("cannot bind HTTP %s:%s: %s", HTTP_HOST, self.config.http_port, exc)
            return False

    def _bind_udp(self) -> bool:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
            sock.bind((HTTP_HOST, int(self.config.udp_port)))
            sock.settimeout(0.5)
            self.udp_socket = sock
            self.udp_port = int(sock.getsockname()[1])
            return True
        except OSError as exc:
            self.logger.error("cannot bind UDP %s:%s: %s", HTTP_HOST, self.config.udp_port, exc)
            if self.httpd is not None:
                try:
                    self.httpd.server_close()
                except OSError:
                    pass
                self.httpd = None
            return False

    def _start_threads(self) -> None:
        assert self.httpd is not None and self.udp_socket is not None
        self._http_thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.2},
                                             name="dsh98-http", daemon=True)
        self._http_thread.start()
        self._udp_thread = threading.Thread(target=self._udp_loop, name="dsh98-udp", daemon=True)
        self._udp_thread.start()
        self._sweeper_thread = threading.Thread(target=self._sweep_loop, name="dsh98-sweep", daemon=True)
        self._sweeper_thread.start()

    def _install_signals(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, self._signal_stop)
            except (ValueError, OSError):
                pass

    def _signal_stop(self, signum, frame) -> None:
        self.logger.info("signal %s received; stopping", signum)
        self.request_shutdown()

    def request_shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_started:
                return
            self._shutdown_started = True
        self.stop_event.set()

    def _state_payload(self) -> dict[str, Any]:
        return {
            "pid": os.getpid(),
            "instance_id": self.instance_id,
            "version": DAEMON_VERSION,
            "proto": PROTO_VERSION,
            "http_host": HTTP_HOST,
            "http_port": self.http_port,
            "udp_port": self.udp_port,
            "started_at": sec.utc_iso(self.started_at),
            "data_dir": str(self.paths.data_dir),
        }

    def _shutdown(self) -> None:
        self.request_shutdown()
        self.logger.info("shutting down")
        if self._udp_thread is not None:
            try:
                if self.udp_socket is not None:
                    self.udp_socket.close()
            except OSError:
                pass
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
            except Exception:
                pass
            try:
                self.httpd.server_close()
            except OSError:
                pass
        for thread in (self._http_thread, self._udp_thread, self._sweeper_thread):
            if thread is not None:
                thread.join(timeout=2.0)
        self.tasks.sweep_expired()

    def _teardown(self) -> None:
        remove_state_if(self.paths, self.instance_id)
        try:
            self.paths.secret_file.unlink()
        except OSError:
            pass
        for handler in list(self.logger.handlers):
            try:
                handler.close()
                self.logger.removeHandler(handler)
            except Exception:
                pass

    def _sweep_loop(self) -> None:
        while not self.stop_event.wait(0.5):
            try:
                self.tasks.sweep_expired()
            except Exception:
                self.logger.exception("task expiry sweep failed")

    # -- UDP discovery -----------------------------------------------------
    def _udp_loop(self) -> None:
        assert self.udp_socket is not None
        while not self.stop_event.is_set():
            try:
                data, addr = self.udp_socket.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            if data.strip().rstrip(b"\x00") != DISCOVERY_REQUEST:
                continue
            try:
                reply = f"{DISCOVERY_PREFIX}{self._advertise_for(addr[0])}:{self.http_port}".encode("ascii")
                self.udp_socket.sendto(reply, addr)
            except OSError:
                continue

    def _advertise_for(self, peer_ip: str) -> str:
        if self.config.advertise_ip:
            try:
                ipaddress.ip_address(self.config.advertise_ip)
                return self.config.advertise_ip
            except ValueError:
                pass
        if peer_ip.startswith("127.") or peer_ip == "::1":
            return LOOPBACK
        route = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            route.connect((peer_ip, 9))
            local = route.getsockname()[0]
            if local and local != "0.0.0.0":
                return local
        except OSError:
            pass
        finally:
            route.close()
        try:
            fallback = socket.gethostbyname(socket.gethostname())
            if fallback:
                return fallback
        except OSError:
            pass
        return LOOPBACK

    # -- chat --------------------------------------------------------------
    def _bridge_descriptor(self) -> Optional[dict[str, str]]:
        """Return the loopback chat bridge published by the native DSH plugin."""
        path = self.paths.data_dir / BRIDGE_FILE_NAME
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        url = data.get("url")
        token = data.get("token")
        if not isinstance(url, str) or not isinstance(token, str) or not token:
            return None
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            return None
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost") or not port:
            return None
        if parsed.path not in ("/chat", ""):
            return None
        return {"url": url, "token": token}

    def validate_chat_attachments(self, device: Mapping[str, Any],
                                  raw_attachments: Any, screenshot: Any = False
                                  ) -> tuple[list[dict[str, Any]], bool]:
        """Validate client-reported pulls attachments before the bridge reads them.

        Only regular files inside ``<data_dir>/pulls/<device_id>/`` are
        accepted; the resolved path must stay under that root, the size must
        obey the device tier limit, and a client-declared SHA-256 (if present)
        must match the current bytes.  The returned records contain the
        canonical path and digest for a second validation in the native bridge.
        """
        if not isinstance(screenshot, bool):
            raise HttpError("SCREENSHOT_FLAG_INVALID", "screenshot must be a boolean",
                            http_status=400)
        if raw_attachments is None:
            items: list[Any] = []
        elif isinstance(raw_attachments, list):
            if len(raw_attachments) > 16:
                raise HttpError("ATTACHMENTS_TOO_MANY",
                                "at most 16 attachments are accepted", http_status=400)
            items = list(raw_attachments)
        else:
            raise HttpError("ATTACHMENTS_INVALID", "attachments must be an array",
                            http_status=400)
        pull_root = (self.paths.pulls_dir / str(device.get("device_id") or "")).resolve()
        limit = sec.device_push_limit(device)
        total_bytes = 0
        result: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                raise HttpError("ATTACHMENT_INVALID", "each attachment must be an object",
                                http_status=400)
            raw_path = item.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise HttpError("ATTACHMENT_PATH_INVALID",
                                "attachment path is required", http_status=400)
            if len(raw_path) > 2048 or "\x00" in raw_path:
                raise HttpError("ATTACHMENT_PATH_INVALID",
                                "attachment path is invalid", http_status=400)
            try:
                candidate = Path(raw_path).resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                raise HttpError("ATTACHMENT_NOT_FOUND",
                                "attachment file does not exist", http_status=400) from None
            try:
                root_key = os.path.normcase(str(pull_root))
                candidate_key = os.path.normcase(str(candidate))
                inside = candidate_key.startswith(root_key + os.sep)
            except OSError:
                inside = False
            if not inside or not candidate.is_file():
                raise HttpError("ATTACHMENT_PATH_INVALID",
                                "attachment must be a file inside this device's pulls directory",
                                http_status=400)
            try:
                stat_result = candidate.stat()
            except OSError:
                raise HttpError("ATTACHMENT_NOT_FOUND",
                                "attachment file cannot be read", http_status=400) from None
            if stat_result.st_size > limit:
                raise HttpError(
                    "ATTACHMENT_TOO_LARGE",
                    f"attachment exceeds the {limit}-byte limit for this device tier",
                    http_status=413,
                )
            digest = hashlib.sha256()
            try:
                with candidate.open("rb") as handle:
                    while True:
                        block = handle.read(1024 * 1024)
                        if not block:
                            break
                        digest.update(block)
            except OSError:
                raise HttpError("ATTACHMENT_NOT_FOUND",
                                "attachment file cannot be read", http_status=400) from None
            actual_sha = digest.hexdigest()
            declared_sha = item.get("sha256")
            if declared_sha is not None:
                if not isinstance(declared_sha, str) or not sec._SHA256_RE.match(declared_sha.strip()):
                    raise HttpError("ATTACHMENT_HASH_INVALID",
                                    "attachment sha256 must be 64 hex characters",
                                    http_status=400)
                if declared_sha.strip().lower() != actual_sha:
                    raise HttpError("ATTACHMENT_HASH_MISMATCH",
                                    "attachment sha256 does not match the stored file",
                                    http_status=409)
            total_bytes += stat_result.st_size
            if total_bytes > 40 * 1024 * 1024:
                raise HttpError("ATTACHMENTS_TOO_LARGE",
                                "attachments exceed the aggregate size limit", http_status=413)
            result.append({
                "path": str(candidate),
                "name": candidate.name,
                "size": stat_result.st_size,
                "sha256": actual_sha,
                "image": candidate.suffix.lower() in (
                    ".bmp", ".png", ".jpg", ".jpeg", ".gif", ".webp"),
            })
        if screenshot and not any(item.get("image") for item in result):
            raise HttpError("SCREENSHOT_ATTACHMENT_REQUIRED",
                            "screenshot=true requires at least one image attachment",
                            http_status=400)
        return result, bool(screenshot)

    def _bridge_chat(self, text: str, *, session_id: Optional[str] = None,
                     device_id: Optional[str] = None,
                     device_snapshot: Optional[dict[str, Any]] = None,
                     history: Optional[list[dict[str, str]]] = None,
                     attachments: Optional[list[dict[str, Any]]] = None,
                     screenshot: bool = False) -> Optional[dict[str, Any]]:
        """Ask the native DSH plugin bridge; returns None when no bridge exists.

        The reply payload is ``{"reply": str, "tools": [str, ...]}``.  History
        carries previous turns as plain text only; the device snapshot is sent
        separately so it is attached to the newest request exclusively.
        """
        descriptor = self._bridge_descriptor()
        if descriptor is None:
            return None
        request_body: dict[str, Any] = {"text": text, "session_id": session_id}
        if device_id:
            # The native bridge mounts tools; it needs to know which paired
            # retro device issued this chat so the agent can act on that device.
            request_body["device_id"] = device_id
        if isinstance(device_snapshot, dict):
            # The device is blocked waiting for the /chat reply, so it cannot
            # poll a sys.info task.  Forward the snapshot the client attached
            # to this request; the bridge can answer from it directly.
            request_body["device_snapshot"] = device_snapshot
        if history:
            request_body["history"] = history
        if attachments:
            request_body["attachments"] = attachments
        if screenshot:
            request_body["screenshot"] = True
        payload = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            descriptor["url"],
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Connection": "close",
                BRIDGE_TOKEN_HEADER: descriptor["token"],
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.config.chat_timeout) as response:
                raw = response.read()
        except (urllib.error.URLError, OSError) as exc:
            raise HttpError(
                "DSH_BRIDGE_UNAVAILABLE",
                f"native DSH chat bridge is unreachable: {exc}",
                http_status=503,
            ) from exc
        try:
            value = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise HttpError("DSH_BRIDGE_BAD_RESPONSE", "native DSH chat bridge returned invalid JSON",
                            http_status=502) from exc
        if not isinstance(value, dict) or not value.get("ok"):
            code = str((value or {}).get("error") or "DSH_BRIDGE_ERROR")
            message = str((value or {}).get("message") or "native DSH chat bridge rejected the request")
            raise HttpError("DSH_BRIDGE_ERROR", f"{code}: {message}", http_status=503)
        reply = value.get("reply")
        if not isinstance(reply, str) or not reply.strip():
            raise HttpError("DSH_BRIDGE_EMPTY", "native DSH chat bridge returned an empty reply",
                            http_status=502)
        tools_raw = value.get("tools")
        tools = [str(name) for name in tools_raw if isinstance(name, str) and name] \
            if isinstance(tools_raw, list) else []
        details_raw = value.get("tool_details")
        tool_details = normalize_tool_details(tools, details_raw)
        return {"reply": reply, "tools": tools, "tool_details": tool_details}

    def chat_reply(self, text: str, *, session_id: Optional[str] = None,
                   device_id: Optional[str] = None,
                   device_snapshot: Optional[dict[str, Any]] = None,
                   history: Optional[list[dict[str, str]]] = None,
                   attachments: Optional[list[dict[str, Any]]] = None,
                   screenshot: bool = False
                   ) -> tuple[str, str, list[str], list[dict[str, str]]]:
        backend = self.config.chat_backend.lower()
        if backend == "echo":
            return f"ECHO: {text}", "echo", [], []
        if backend not in ("dsh", "native"):
            raise HttpError("CHAT_BACKEND_INVALID", f"unknown chat backend {backend!r}", http_status=500)
        # Native DSH plugin bridge first: it reuses the running Desktop account
        # and model selection, so no external DEEPSEEK_API_KEY is required.
        bridged = self._bridge_chat(text, session_id=session_id, device_id=device_id,
                                    device_snapshot=device_snapshot, history=history,
                                    attachments=attachments, screenshot=screenshot)
        if bridged is not None:
            return (str(bridged["reply"]), "dsh-native", list(bridged.get("tools") or []),
                    list(bridged.get("tool_details") or []))
        if backend == "native":
            raise HttpError(
                "DSH_BRIDGE_UNAVAILABLE",
                "native DSH chat bridge is not published; enable the dsh98-bridge plugin",
                http_status=503,
            )
        try:
            from dsh98_plugin.core.dsh_adapter import DshError, ask  # local import keeps startup light
        except ImportError as exc:
            raise HttpError("DSH_ADAPTER_MISSING", f"dsh adapter unavailable: {exc}", http_status=503) from exc
        try:
            answer = ask(text, session_id=session_id, timeout=self.config.chat_timeout)
        except DshError as exc:
            raise HttpError(
                "DSH_QUERY_FAILED",
                f"{exc.code}: {exc.message}",
                http_status=504 if exc.code == "DSH_TIMEOUT" else 503,
            ) from exc
        return answer.text, "dsh", [], []


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
def _make_handler(daemon: Dsh98Daemon):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "DSH98/" + DAEMON_VERSION
        sys_version = ""
        timeout = 15  # do not let a stalled Win98 client pin a handler thread

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib signature
            # Never log query strings: a /dl link may carry a token.
            path = urlsplit(self.path).path
            daemon.logger.info("%s %s %s", self.address_string(), self.command, path)

        # -- response helpers ---------------------------------------------
        def _encoding(self) -> str:
            path = urlsplit(self.path).path
            if path.startswith("/ipc/") or path in ("/shutdown", "/health"):
                return "utf-8"
            return "gbk"

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            *,
            headers: Optional[Mapping[str, str]] = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            try:
                if body and self.command != "HEAD":
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.close_connection = True

        def _json(self, status: int, payload: Any, *, encoding: Optional[str] = None) -> None:
            enc = encoding or self._encoding()
            try:
                body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(enc, errors="replace")
            except (TypeError, ValueError):
                body = b'{"ok":false,"error":"SERIALIZATION_ERROR"}'
                status = 500
            self._send_bytes(status, body, f"application/json; charset={enc}")

        def _html(self, status: int, text: str) -> None:
            body = text.encode("gbk", errors="replace")
            self._send_bytes(status, body, "text/html; charset=gbk")

        def _text_gbk(self, status: int, text: str,
                      *, headers: Optional[Mapping[str, str]] = None) -> None:
            """Send GBK plain text assembled from safe character-boundary segments."""
            body = b"".join(encode_gbk_segments(text))
            self._send_bytes(status, body, "text/plain; charset=gbk", headers=headers)

        def _error(self, status: int, code: str, message: str, *, retry_after: Optional[int] = None,
                   encoding: Optional[str] = None, headers: Optional[Mapping[str, str]] = None) -> None:
            enc = encoding or self._encoding()
            body = json.dumps({"ok": False, "error": code, "message": message},
                              ensure_ascii=False, separators=(",", ":")).encode(enc, errors="replace")
            extra = dict(headers or {})
            if retry_after is not None:
                extra["Retry-After"] = str(retry_after)
            self._send_bytes(status, body, f"application/json; charset={enc}", headers=extra)

        # -- request helpers ----------------------------------------------
        def _read_body(self, max_length: int = MAX_HTTP_BODY) -> bytes:
            transfer = self.headers.get("Transfer-Encoding")
            if transfer and transfer.strip().lower() != "identity":
                raise HttpError("CHUNKED_NOT_SUPPORTED", "Transfer-Encoding is not supported (HTTP/1.0 only)",
                                http_status=400)
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                return b""
            try:
                length = int(raw_length)
            except ValueError:
                raise HttpError("CONTENT_LENGTH_INVALID", "Content-Length must be an integer", http_status=400) from None
            if length < 0:
                raise HttpError("CONTENT_LENGTH_INVALID", "Content-Length must be non-negative", http_status=400)
            if length > max_length:
                raise HttpError("BODY_TOO_LARGE", f"request body exceeds {max_length} bytes", http_status=413)
            data = self.rfile.read(length)
            if len(data) != length:
                raise HttpError("BODY_TRUNCATED", "request body ended early", http_status=400)
            return data

        def _json_body(self, *, encoding: Optional[str] = None) -> dict[str, Any]:
            body = self._read_body()
            if not body:
                return {}
            enc = encoding or self._encoding()
            try:
                value = json.loads(body.decode(enc, errors="replace"))
            except json.JSONDecodeError:
                raise HttpError("JSON_INVALID", "request body is not valid JSON", http_status=400) from None
            if not isinstance(value, dict):
                raise HttpError("JSON_OBJECT_REQUIRED", "request body must be a JSON object", http_status=400)
            return value

        def _device(self) -> dict[str, Any]:
            auth = self.headers.get("Authorization", "")
            token = ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
            if not token:
                token = self.headers.get("X-Device-Token", "").strip()
            device = self.security_authenticate(token)
            if not device:
                raise HttpError(
                    "DEVICE_UNAUTHORIZED", "missing or invalid device token", http_status=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return device

        def security_authenticate(self, token: str) -> Optional[dict[str, Any]]:
            return daemon.security.authenticate(token, ip=self.client_address[0])

        def _require_ipc(self) -> None:
            try:
                is_loopback = ipaddress.ip_address(self.client_address[0]).is_loopback
            except ValueError:
                is_loopback = False
            if not is_loopback:
                raise HttpError("IPC_LOCAL_ONLY", "IPC is loopback-only", http_status=403)
            auth = self.headers.get("Authorization", "")
            secret = self.headers.get("X-IPC-Secret", "")
            if not secret and auth.lower().startswith("bearer "):
                secret = auth[7:].strip()
            if not secret or not hmac.compare_digest(secret, daemon.ipc_secret):
                raise HttpError("IPC_UNAUTHORIZED", "missing or invalid IPC secret", http_status=401)

        # -- routing -------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802 - stdlib
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802 - stdlib
            self._dispatch("POST")

        def do_HEAD(self) -> None:  # noqa: N802 - stdlib
            self._dispatch("HEAD")

        def do_PATCH(self) -> None:  # noqa: N802 - stdlib
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802 - stdlib
            self._dispatch("DELETE")

        def _dispatch(self, method: str) -> None:
            path = urlsplit(self.path).path
            try:
                transfer = self.headers.get("Transfer-Encoding")
                if transfer and transfer.strip().lower() != "identity":
                    raise HttpError(
                        "CHUNKED_NOT_SUPPORTED",
                        "Transfer-Encoding is not supported (HTTP/1.0 only)",
                        http_status=400,
                    )
                if method in ("GET", "HEAD") and path == "/health":
                    self._handle_health()
                elif method in ("GET", "HEAD") and path == "/ping":
                    self._handle_ping()
                elif method in ("GET", "HEAD") and path == "/":
                    self._handle_root()
                elif method in ("GET", "HEAD") and (path == "/dl" or path.startswith("/dl/")):
                    self._handle_download(method)
                elif method == "POST" and path == "/chat/new":
                    self._handle_chat_new()
                elif method in ("GET", "HEAD") and path == "/chat/sessions":
                    self._handle_session_list()
                elif method == "POST" and re.fullmatch(r"/chat/sessions/[^/]+/activate", path):
                    self._handle_session_activate(path)
                elif method in ("GET", "HEAD") and re.fullmatch(r"/chat/sessions/[^/]+", path):
                    self._handle_session_transcript(method, path)
                elif path.startswith("/ipc/"):
                    self._handle_ipc(method, path)
                elif method == "POST" and path == "/pair":
                    self._handle_pair()
                elif method == "POST" and path == "/register":
                    self._handle_register()
                elif method == "POST" and path == "/heartbeat":
                    self._handle_heartbeat()
                elif method == "POST" and path == "/poll":
                    self._handle_poll()
                elif method == "POST" and path == "/ack":
                    self._handle_ack()
                elif method == "POST" and path == "/result":
                    self._handle_result()
                elif method == "POST" and path == "/upload":
                    self._handle_upload()
                elif method == "POST" and path == "/chat":
                    self._handle_chat()
                elif method == "POST" and path == "/shutdown":
                    self._handle_shutdown()
                elif path in ("/health", "/ping", "/", "/pair", "/register", "/heartbeat",
                              "/poll", "/ack", "/result", "/upload", "/chat", "/shutdown",
                              "/chat/new") \
                        or path.startswith("/chat/sessions"):
                    self._error(405, "METHOD_NOT_ALLOWED", f"{method} is not allowed for {path}",
                                encoding=self._encoding())
                else:
                    self._error(404, "NOT_FOUND", "endpoint not found", encoding=self._encoding())
            except HttpError as exc:
                self._error(exc.http_status, exc.code, exc.message, retry_after=exc.retry_after,
                            encoding=self._encoding(), headers=exc.headers)
            except sec.SecurityError as exc:
                self._error(exc.http_status, exc.code, exc.message, retry_after=exc.retry_after,
                             encoding=self._encoding())
            except TaskError as exc:
                self._error(exc.http_status, exc.code, exc.message, encoding=self._encoding())
            except SessionError as exc:
                self._error(exc.http_status, exc.code, exc.message, encoding=self._encoding())
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                daemon.logger.exception("request failed: %s %s", method, path)
                self._error(500, "INTERNAL_ERROR", "internal server error", encoding=self._encoding())

        # -- public endpoints ---------------------------------------------
        def _handle_health(self) -> None:
            payload = {
                "status": "ok",
                "service": "dsh98",
                "version": DAEMON_VERSION,
                "proto": PROTO_VERSION,
                "pid": os.getpid(),
                "instance_id": daemon.instance_id,
                "http_port": daemon.http_port,
                "udp_port": daemon.udp_port,
                "uptime": round(time.time() - daemon.started_at, 3),
            }
            self._json(200, payload, encoding="utf-8")

        def _handle_ping(self) -> None:
            self._json(200, {
                "ok": True,
                "service": "DSH98",
                "proto": PROTO_VERSION,
                "status": "ok",
                "server_time": sec.utc_iso(),
                "http_port": daemon.http_port,
                "udp_port": daemon.udp_port,
            })

        def _handle_pair(self) -> None:
            body = self._json_body()
            result = daemon.security.pair(
                body.get("code"),
                ip=self.client_address[0],
                name=body.get("name"),
                os_name=body.get("os"),
                proto=body.get("proto", 1),
                caps=body.get("caps"),
                os_tier=body.get("os_tier"),
            )
            device = result.device
            manifest = sec.capability_manifest(device["generation"], device["proto"])
            self._json(200, {
                "ok": True,
                "device": device,
                "device_token": result.token,
                "token_bytes": sec.DEVICE_TOKEN_BYTES,
                "proto": device["proto"],
                "server_caps": manifest,
                "server_time": sec.utc_iso(),
            })

        def _handle_register(self) -> None:
            device = self._device()
            body = self._json_body()
            updated = daemon.security.register_device(
                device["device_id"],
                name=body.get("name"),
                os_name=body.get("os"),
                proto=body.get("proto"),
                caps=body.get("caps"),
                os_tier=body.get("os_tier"),
            )
            self._json(200, {
                "ok": True,
                "device": updated,
                "server_caps": sec.capability_manifest(updated["generation"], updated["proto"]),
                "server_time": sec.utc_iso(),
            })

        def _handle_heartbeat(self) -> None:
            device = self._device()
            counts = daemon.tasks.counts()
            self._json(200, {
                "ok": True,
                "device_id": device["device_id"],
                "server_time": sec.utc_iso(),
                "pending": counts.get(TASK_QUEUED, 0) + counts.get(TASK_DELIVERED, 0),
                "tasks": counts,
            })

        def _handle_poll(self) -> None:
            device = self._device()
            body = self._json_body()
            try:
                limit = max(1, min(32, int(body.get("limit", 10))))
            except (TypeError, ValueError):
                limit = 10
            tasks = daemon.tasks.poll(device["device_id"], limit=limit)
            self._json(200, {
                "ok": True,
                "device_id": device["device_id"],
                "server_time": sec.utc_iso(),
                "tasks": tasks,
            })

        def _handle_ack(self) -> None:
            device = self._device()
            body = self._json_body()
            task_id = body.get("task_id")
            if not isinstance(task_id, str) or not task_id:
                raise HttpError("TASK_ID_REQUIRED", "task_id is required", http_status=400)
            task = daemon.tasks.ack(device["device_id"], task_id)
            self._json(200, {"ok": True, "task": task, "server_time": sec.utc_iso()})

        def _handle_result(self) -> None:
            device = self._device()
            body = self._json_body()
            task_id = body.get("task_id")
            status = body.get("status")
            if not isinstance(task_id, str) or not task_id:
                raise HttpError("TASK_ID_REQUIRED", "task_id is required", http_status=400)
            if not isinstance(status, str):
                raise HttpError("TASK_STATUS_REQUIRED", "status is required", http_status=400)
            result = body.get("result")
            error = body.get("error")
            if error is not None and not isinstance(error, str):
                error = str(error)
            task = daemon.tasks.report(device["device_id"], task_id, status, result=result, error=error)
            self._json(200, {"ok": True, "task": task, "server_time": sec.utc_iso()})

        def _handle_upload(self) -> None:
            """v1.4.0 controlled device -> host pull (POST /upload).

            The device streams one fs.pull task as sequential 256 KiB chunks
            (offset/total) with an explicit Content-Length.  Bytes are written
            to pulls/<device_id>/<task_id>_<safe_name>.part; the whole file is
            re-hashed when the last chunk arrives and only then atomically
            renamed to the final name.
            """
            device = self._device()
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            task_id = query.get("task_id", [""])[0]
            name_query = query.get("name", [""])[0]
            task: Optional[dict[str, Any]] = None
            payload: dict[str, Any] = {}
            direct_upload = False
            if task_id:
                if not _task_id_ok(task_id):
                    raise HttpError("TASK_ID_INVALID", "task_id must be 1..64 safe characters",
                                    http_status=400)
                task = daemon.tasks.get(task_id)
                if task is None:
                    raise HttpError("TASK_NOT_FOUND", "pull task not found", http_status=404)
                if task.get("device_id") != device["device_id"]:
                    raise HttpError("TASK_NOT_OWNED", "task belongs to another device", http_status=403)
                if task.get("kind") not in ("fs.pull", "screen.capture"):
                    raise HttpError("TASK_KIND_INVALID",
                                    "task is not an fs.pull or screen.capture task",
                                    http_status=400)
                if task.get("status") in TASK_TERMINAL:
                    raise HttpError("PULL_TASK_CLOSED", "pull task is already terminal", http_status=409)
                if isinstance(task.get("payload"), dict):
                    payload = task["payload"]
                if task.get("kind") == "fs.pull":
                    rel = sec.validate_pull_path(payload.get("path"))
                    safe_name = sec.pull_safe_name(rel)
                else:
                    if not name_query:
                        raise HttpError("NAME_REQUIRED",
                                        "name is required for screen.capture uploads",
                                        http_status=400)
                    safe_name = sec.validate_inbox_name(unquote(name_query))
                stem = f"{task_id}_{safe_name}"
            else:
                if not name_query:
                    raise HttpError("NAME_REQUIRED",
                                    "name is required for a device-initiated upload",
                                    http_status=400)
                safe_name = sec.validate_inbox_name(unquote(name_query))
                direct_upload = True
                stem = safe_name
            try:
                offset = int(query.get("offset", [""])[0])
                total = int(query.get("total", [""])[0])
            except (TypeError, ValueError):
                raise HttpError("PULL_RANGE_INVALID", "offset and total must be integers",
                                http_status=400) from None
            if offset < 0 or total < 0 or offset > total:
                raise HttpError("PULL_RANGE_INVALID", "offset/total are out of range",
                                http_status=400)
            limit = sec.device_push_limit(device)
            if total > limit:
                raise HttpError(
                    "FILE_TOO_LARGE",
                    f"pull file exceeds the {limit}-byte limit for this device tier",
                    http_status=413,
                )
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                raise HttpError("CONTENT_LENGTH_REQUIRED",
                                "Content-Length is required for /upload", http_status=411)
            try:
                length = int(raw_length)
            except ValueError:
                raise HttpError("CONTENT_LENGTH_INVALID", "Content-Length must be an integer",
                                http_status=400) from None
            if length < 0:
                raise HttpError("CONTENT_LENGTH_INVALID", "Content-Length must be non-negative",
                                http_status=400)
            if length > MAX_UPLOAD_CHUNK:
                raise HttpError("CHUNK_TOO_LARGE",
                                f"upload chunk exceeds {MAX_UPLOAD_CHUNK} bytes", http_status=413)
            if offset + length > total:
                raise HttpError("PULL_RANGE_INVALID", "chunk extends past total size",
                                http_status=400)
            body = self.rfile.read(length)
            if len(body) != length:
                raise HttpError("BODY_TRUNCATED", "request body ended early", http_status=400)

            pull_root = daemon.paths.pulls_dir / device["device_id"]
            pull_root.mkdir(parents=True, exist_ok=True)
            final_path = pull_root / stem
            part_path = pull_root / (stem + ".part")
            with daemon._pull_lock:
                if offset == 0:
                    try:
                        part_path.unlink()
                    except OSError:
                        pass
                    mode = "wb"
                else:
                    try:
                        current_size = part_path.stat().st_size
                    except OSError:
                        current_size = -1
                    if current_size != offset:
                        raise HttpError(
                            "PULL_OFFSET_INVALID",
                            "upload offset does not match the received prefix",
                            http_status=409,
                        )
                    mode = "r+b"
                try:
                    with part_path.open(mode) as handle:
                        if offset > 0:
                            handle.seek(offset)
                        handle.write(body)
                        handle.flush()
                        os.fsync(handle.fileno())
                except OSError as exc:
                    raise HttpError("PULL_WRITE_FAILED", f"cannot store upload chunk: {exc}",
                                    http_status=500) from exc
                received = offset + length
                if received < total:
                    self._json(200, {
                        "ok": True,
                        "task_id": task_id,
                        "received": received,
                        "total": total,
                        "complete": False,
                    })
                    return
                try:
                    actual_size = part_path.stat().st_size
                except OSError:
                    actual_size = -1
                if actual_size != total:
                    try:
                        part_path.unlink()
                    except OSError:
                        pass
                    raise HttpError("PULL_SIZE_MISMATCH",
                                    "received size does not match total", http_status=409)
                declared_sha = str(self.headers.get("X-Content-SHA256", "")).strip().lower()
                declared_crc = str(self.headers.get("X-Content-CRC32", "")).strip().lower()
                if (not sec._SHA256_RE.match(declared_sha)
                        or not sec._CRC32_RE.match(declared_crc)):
                    try:
                        part_path.unlink()
                    except OSError:
                        pass
                    raise HttpError("PULL_DIGEST_REQUIRED",
                                    "final upload chunk requires X-Content-SHA256 and X-Content-CRC32",
                                    http_status=400)
                digest = hashlib.sha256()
                crc_value = 0
                try:
                    with part_path.open("rb") as handle:
                        while True:
                            block = handle.read(1024 * 1024)
                            if not block:
                                break
                            digest.update(block)
                            crc_value = zlib.crc32(block, crc_value)
                except OSError as exc:
                    raise HttpError("PULL_READ_FAILED", f"cannot verify pulled file: {exc}",
                                    http_status=500) from exc
                actual_sha = digest.hexdigest()
                actual_crc = f"{crc_value & 0xFFFFFFFF:08x}"
                expected_sha = str(payload.get("sha256") or "").strip().lower()
                expected_crc = str(payload.get("crc32") or "").strip().lower()
                saved_name = safe_name
                if direct_upload and final_path.exists():
                    stem_part, dot, extension = safe_name.rpartition(".")
                    if not dot:
                        stem_part = safe_name
                        extension = ""
                    for counter in range(1, 1000):
                        candidate_name = (f"{stem_part}_{counter}.{extension}"
                                          if extension else f"{stem_part}_{counter}")
                        candidate_path = pull_root / candidate_name
                        if not candidate_path.exists():
                            final_path = candidate_path
                            saved_name = candidate_name
                            break
                    if final_path.exists():
                        candidate_name = (f"{stem_part}_{secrets.token_hex(4)}.{extension}"
                                          if extension
                                          else f"{stem_part}_{secrets.token_hex(4)}")
                        final_path = pull_root / candidate_name
                        saved_name = candidate_name
                if (declared_sha != actual_sha or declared_crc != actual_crc
                        or (expected_sha and expected_sha != actual_sha)
                        or (expected_crc and expected_crc != actual_crc)):
                    try:
                        part_path.unlink()
                    except OSError:
                        pass
                    daemon.security.audit_event(
                        "file_pull_rejected", device_id=device["device_id"],
                        task_id=task_id or "direct", name=safe_name, size=total,
                        declared_sha256=declared_sha, actual_sha256=actual_sha,
                    )
                    raise HttpError("PULL_CHECKSUM_MISMATCH",
                                    "X-Content-SHA256/X-Content-CRC32 do not match the uploaded bytes",
                                    http_status=409)
                try:
                    os.replace(part_path, final_path)
                except OSError as exc:
                    raise HttpError("PULL_FINALIZE_FAILED", f"cannot finalize pulled file: {exc}",
                                    http_status=500) from exc
                try:
                    os.chmod(final_path, 0o600)
                except OSError:
                    pass
                daemon.security.audit_event(
                    "file_pulled", device_id=device["device_id"],
                    task_id=task_id or "direct",
                    name=saved_name, size=total, sha256=actual_sha,
                )
                response_payload = {
                    "ok": True,
                    "name": saved_name,
                    "received": total,
                    "total": total,
                    "complete": True,
                    "size": total,
                    "sha256": actual_sha,
                    "crc32": actual_crc,
                    "path": str(final_path),
                    "direct": direct_upload,
                }
                if task_id:
                    response_payload["task_id"] = task_id
                self._json(200, response_payload)
                return

        # -- v1.2.0 conversation sessions (device side, GBK) ---------------
        def _handle_chat_new(self) -> None:
            device = self._device()
            self._json_body()  # optional body
            session = daemon.sessions.create(device["device_id"])
            self._json(200, {
                "ok": True,
                "session_id": session["session_id"],
                "title": session["title"],
                "turn_count": 0,
                "message": "已开启新对话",
                "server_time": sec.utc_iso(),
            })

        def _handle_session_list(self) -> None:
            device = self._device()
            sessions = daemon.sessions.list_sessions(device["device_id"])
            active = next((item["session_id"] for item in sessions if item["is_active"]), "")
            self._json(200, {
                "ok": True,
                "device_id": device["device_id"],
                "active_session_id": active,
                "sessions": sessions,
                "server_time": sec.utc_iso(),
            })

        def _handle_session_activate(self, path: str) -> None:
            device = self._device()
            self._json_body()  # optional body
            match = re.fullmatch(r"/chat/sessions/([^/]+)/activate", path)
            session_id = unquote(match.group(1)) if match else ""
            if not valid_session_id(session_id):
                raise HttpError("SESSION_ID_INVALID", "session_id has an illegal format", http_status=400)
            session = daemon.sessions.activate(device["device_id"], session_id)
            self._json(200, {
                "ok": True,
                "session_id": session["session_id"],
                "title": session.get("title") or "新对话",
                "turn_count": int(session.get("turn_count") or 0),
                "message": "已切换会话",
                "server_time": sec.utc_iso(),
            })

        def _handle_session_transcript(self, method: str, path: str) -> None:
            device = self._device()
            match = re.fullmatch(r"/chat/sessions/([^/]+)", path)
            session_id = unquote(match.group(1)) if match else ""
            if not valid_session_id(session_id):
                raise HttpError("SESSION_ID_INVALID", "session_id has an illegal format", http_status=400)
            session = daemon.sessions.get(session_id, device_id=device["device_id"])
            text = daemon.sessions.transcript(session_id, device_id=device["device_id"])
            self._text_gbk(200, text, headers={
                "X-Session-Id": session_id,
                "X-Session-Turns": str(int(session.get("turn_count") or 0)),
                "X-Session-Updated-At": str(session.get("updated_at") or ""),
            })

        def _handle_chat(self) -> None:
            device = self._device()
            body = self._json_body()
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise HttpError("TEXT_REQUIRED", "text is required", http_status=400)
            if len(text) > sec.MAX_CHAT_CHARS:
                raise HttpError("TEXT_TOO_LONG", f"text exceeds {sec.MAX_CHAT_CHARS} characters", http_status=400)
            requested_session = body.get("session_id")
            if requested_session is not None:
                if not isinstance(requested_session, str) or not valid_session_id(requested_session):
                    raise HttpError("SESSION_ID_INVALID", "session_id has an illegal format", http_status=400)
            device_snapshot = body.get("device_snapshot")
            if device_snapshot is not None and not isinstance(device_snapshot, dict):
                raise HttpError("DEVICE_SNAPSHOT_INVALID", "device_snapshot must be an object",
                                http_status=400)
            screenshot = body.get("screenshot", False)
            attachments, screenshot = daemon.validate_chat_attachments(
                device, body.get("attachments"), screenshot)
            device_id = device["device_id"]
            if requested_session:
                session = daemon.sessions.activate(device_id, requested_session)
            else:
                session = daemon.sessions.ensure_active(device_id, first_text=text)
            session_id = session["session_id"]
            # Only the latest user message gets the live snapshot: the bridge
            # receives it separately, while history is plain text with no
            # stale snapshots attached.
            history = daemon.sessions.history(session_id, device_id=device_id)
            reply, backend, tools, tool_details = daemon.chat_reply(
                text, session_id=session_id, device_id=device_id,
                device_snapshot=device_snapshot, history=history,
                attachments=attachments, screenshot=screenshot,
            )
            session = daemon.sessions.append_turn(
                device_id, session_id, text, reply, tools=tools,
                tool_details=tool_details,
            )
            self._json(200, {
                "ok": True,
                "reply": reply,
                "backend": backend,
                "device_id": device_id,
                "session_id": session_id,
                "title": session.get("title") or "新对话",
                "turn_count": int(session.get("turn_count") or 0),
                "tool_calls": tools,
                "tool_details": tool_details,
                "server_time": sec.utc_iso(),
            })

        def _handle_shutdown(self) -> None:
            self._require_ipc()
            self._json(200, {"ok": True, "status": "stopping"})
            daemon.request_shutdown()

        # -- IPC -----------------------------------------------------------
        def _handle_ipc(self, method: str, path: str) -> None:
            self._require_ipc()
            if method == "GET" and path == "/ipc/status":
                self._json(200, {
                    "ok": True,
                    "pid": os.getpid(),
                    "instance_id": daemon.instance_id,
                    "version": DAEMON_VERSION,
                    "proto": PROTO_VERSION,
                    "http_port": daemon.http_port,
                    "udp_port": daemon.udp_port,
                    "uptime": round(time.time() - daemon.started_at, 3),
                    "devices": daemon.security.count(),
                    "tasks": daemon.tasks.counts(),
                    "sessions": daemon.sessions.count(),
                    "pairing": daemon.security.pairing_status(),
                }, encoding="utf-8")
                return
            if method == "POST" and path == "/ipc/pairing/new":
                self._json_body()  # optional body
                self._json(200, {"ok": True, **daemon.security.issue_pairing_code(), "server_time": sec.utc_iso()},
                           encoding="utf-8")
                return
            if method == "GET" and path == "/ipc/pairing/status":
                self._json(200, {"ok": True, **daemon.security.pairing_status()}, encoding="utf-8")
                return
            if method == "GET" and path == "/ipc/devices":
                self._json(200, {"ok": True, "devices": daemon.security.list_devices()}, encoding="utf-8")
                return
            m = re.fullmatch(r"/ipc/devices/([A-Za-z0-9._-]{1,64})/revoke", path)
            if method == "POST" and m:
                device_id = m.group(1)
                self._json_body()
                device = daemon.security.revoke_device(device_id, reason="admin revoke")
                cancelled = daemon.tasks.cancel_for_device(device_id, reason="device revoked")
                self._json(200, {"ok": True, "device": device, "cancelled_tasks": cancelled}, encoding="utf-8")
                return
            if method == "POST" and path == "/ipc/share":
                query = parse_qs(urlsplit(self.path).query)
                name = query.get("name", [""])[0]
                clean_name = sec.validate_inbox_name(name)
                overwrite = query.get("overwrite", ["0"])[0].strip().lower() in ("1", "true", "yes")
                requested_device = query.get("device_id", [""])[0]
                limit = sec.MAX_MCP_PUSH_BYTES
                if requested_device:
                    device = daemon.security.get_device(requested_device)
                    if device is None:
                        raise HttpError("DEVICE_UNKNOWN", "device not found", http_status=404)
                    limit = sec.device_push_limit(device)
                body = self._read_body(max_length=min(limit, MAX_STAGE_BODY))
                if len(body) > limit:
                    raise HttpError(
                        "FILE_TOO_LARGE",
                        f"file exceeds the {limit}-byte limit for this device tier",
                        http_status=413,
                    )
                target = sec.safe_join(daemon.paths.share_dir, clean_name)
                if target.exists() and (target.is_dir() or not overwrite):
                    raise HttpError("SHARE_EXISTS", "a file with this name already exists", http_status=409)
                _atomic_write(target, body, mode=0o600)
                sha = hashlib.sha256(body).hexdigest()
                crc = zlib.crc32(body) & 0xFFFFFFFF
                daemon.security.audit_event("file_staged", name=clean_name, size=len(body), sha256=sha,
                                            overwrite=overwrite, limit=limit)
                self._json(200, {
                    "ok": True,
                    "name": clean_name,
                    "size": len(body),
                    "sha256": sha,
                    "crc32": f"{crc:08x}",
                    "limit_bytes": limit,
                    "download": "/dl/" + quote(clean_name),
                }, encoding="utf-8")
                return
            if method == "POST" and path == "/ipc/share/delete":
                body = self._json_body(encoding="utf-8")
                name = body.get("name")
                clean_name = sec.validate_inbox_name(name)
                target = sec.safe_join(daemon.paths.share_dir, clean_name)
                removed = False
                if target.is_file() and not target.is_symlink():
                    try:
                        target.unlink()
                        removed = True
                    except OSError:
                        removed = False
                daemon.security.audit_event("file_removed", name=clean_name, removed=removed)
                self._json(200, {"ok": True, "name": clean_name, "removed": removed},
                           encoding="utf-8")
                return
            if method == "POST" and path == "/ipc/zipdir":
                body = self._json_body(encoding="utf-8")
                source = body.get("local_path")
                if not isinstance(source, str) or not source.strip():
                    raise HttpError("PATH_REQUIRED", "local_path is required", http_status=400)
                root = Path(source).expanduser()
                try:
                    root = root.resolve(strict=True)
                except (OSError, RuntimeError):
                    raise HttpError("PATH_NOT_FOUND", "local_path does not exist", http_status=404) from None
                if not root.is_dir():
                    raise HttpError("NOT_A_DIRECTORY", "local_path must be a folder", http_status=400)
                if sec.is_sensitive_path(root):
                    raise HttpError("PATH_SENSITIVE", "sensitive directories are read-only", http_status=403)
                default_name = root.name + ".zip"
                clean_name = sec.validate_inbox_name(body.get("name") or default_name)
                overwrite = body.get("overwrite") is True
                target = sec.safe_join(daemon.paths.share_dir, clean_name)
                if str(target).startswith(str(root) + os.sep):
                    raise HttpError("PATH_INVALID",
                                    "cannot zip a folder into a file inside itself", http_status=400)
                if target.exists() and (target.is_dir() or not overwrite):
                    raise HttpError("SHARE_EXISTS", "a file with this name already exists", http_status=409)
                requested_device = body.get("device_id")
                limit = sec.MAX_PUSH_BYTES_NT5
                if requested_device:
                    device = daemon.security.get_device(str(requested_device))
                    if device is None or device.get("revoked_at"):
                        raise HttpError("DEVICE_UNKNOWN", "device not found or revoked", http_status=404)
                    limit = sec.device_push_limit(device)
                temp = target.with_name(f".{clean_name}.{secrets.token_hex(4)}.tmp")
                entries = 0
                total_bytes = 0
                try:
                    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
                        for current, dirs, names in os.walk(root):
                            dirs[:] = [d for d in dirs if not d.startswith(".")]
                            for entry_name in sorted(names):
                                if entry_name.startswith("."):
                                    continue
                                full = Path(current) / entry_name
                                if full.is_symlink() or not full.is_file():
                                    continue
                                relative = full.relative_to(root).as_posix()
                                try:
                                    size = full.stat().st_size
                                except OSError:
                                    continue
                                total_bytes += size
                                if total_bytes > 200 * 1024 * 1024 or entries >= 2000:
                                    raise HttpError("DIRECTORY_TOO_LARGE",
                                                    "folder exceeds the zip limit (200 MiB / 2000 files)",
                                                    http_status=413)
                                archive.write(full, arcname=relative)
                                entries += 1
                    if temp.stat().st_size > limit:
                        raise HttpError(
                            "FILE_TOO_LARGE",
                            f"zipped folder is {temp.stat().st_size} bytes; maximum is {limit}",
                            http_status=413,
                        )
                    os.replace(temp, target)
                    try:
                        os.chmod(target, 0o600)
                    except OSError:
                        pass
                except HttpError:
                    try:
                        temp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
                except (OSError, zipfile.BadZipFile) as exc:
                    try:
                        temp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise HttpError("ZIP_FAILED", f"folder could not be zipped: {exc}", http_status=500) from exc
                data = target.read_bytes()
                sha = hashlib.sha256(data).hexdigest()
                crc = zlib.crc32(data) & 0xFFFFFFFF
                daemon.security.audit_event("folder_zipped", name=clean_name, size=len(data),
                                            entries=entries, sha256=sha)
                self._json(200, {
                    "ok": True,
                    "name": clean_name,
                    "size": len(data),
                    "sha256": sha,
                    "crc32": f"{crc:08x}",
                    "entries": entries,
                    "source_bytes": total_bytes,
                    "zipped": True,
                    "download": "/dl/" + quote(clean_name),
                }, encoding="utf-8")
                return
            if method == "POST" and path == "/ipc/tasks":
                body = self._json_body(encoding="utf-8")
                device_id = body.get("device_id")
                kind = body.get("kind")
                payload = body.get("payload", {})
                if not isinstance(device_id, str) or not device_id:
                    raise HttpError("DEVICE_ID_REQUIRED", "device_id is required", http_status=400)
                if not isinstance(kind, str) or not kind:
                    raise HttpError("KIND_REQUIRED", "kind is required", http_status=400)
                device = daemon.security.get_device(device_id)
                if not device or device.get("revoked_at"):
                    raise HttpError("DEVICE_UNKNOWN", "device not found or revoked", http_status=404)
                if kind == "file.download":
                    if not isinstance(payload, dict):
                        raise HttpError("PARAMS_INVALID", "payload must be an object", http_status=400)
                    payload = dict(payload)
                    name = payload.get("name")
                    if not isinstance(name, str) or not name:
                        raise HttpError("NAME_INVALID", "file.download requires a name", http_status=400)
                    target = sec.safe_join(daemon.paths.share_dir, name)
                    if not target.is_file():
                        raise HttpError("FILE_NOT_FOUND", "staged file not found", http_status=404)
                    # The size field is optional on the IPC surface; the real
                    # staged byte count is authoritative so a caller cannot
                    # bypass the win9x 2 MiB limit by omitting/misstating it.
                    try:
                        actual_size = int(target.stat().st_size)
                    except OSError:
                        raise HttpError("FILE_NOT_FOUND", "staged file not found", http_status=404) from None
                    payload["size"] = actual_size
                sec.validate_operation(device, kind, payload)
                task = daemon.tasks.enqueue(
                    device_id, kind, payload,
                    task_id=body.get("task_id"),
                    idempotency_key=body.get("idempotency_key"),
                    ttl=body.get("ttl"),
                )
                self._json(200, {"ok": True, "task": task}, encoding="utf-8")
                return
            if method == "GET" and (path == "/ipc/tasks" or path.startswith("/ipc/tasks?")):
                query = parse_qs(urlsplit(self.path).query)
                device_id = query.get("device_id", [None])[0]
                status = query.get("status", [None])[0]
                self._json(200, {"ok": True, "tasks": daemon.tasks.list(device_id=device_id, status=status)},
                           encoding="utf-8")
                return
            m = re.fullmatch(r"/ipc/tasks/([A-Za-z0-9._-]{1,64})", path)
            if method == "GET" and m:
                task = daemon.tasks.get(m.group(1))
                if task is None:
                    raise HttpError("TASK_NOT_FOUND", "task not found", http_status=404)
                self._json(200, {"ok": True, "task": task}, encoding="utf-8")
                return
            m = re.fullmatch(r"/ipc/tasks/([A-Za-z0-9._-]{1,64})/cancel", path)
            if method == "POST" and m:
                self._json_body()
                task = daemon.tasks.cancel(m.group(1), reason="cancelled by IPC")
                self._json(200, {"ok": True, "task": task}, encoding="utf-8")
                return
            if method == "GET" and path == "/ipc/sessions":
                query = parse_qs(urlsplit(self.path).query)
                device_id = query.get("device_id", [None])[0] or None
                rows = daemon.sessions.list_sessions(device_id)
                self._json(200, {
                    "ok": True,
                    "device_id": device_id,
                    "sessions": rows,
                    "count": len(rows),
                }, encoding="utf-8")
                return
            if method == "POST" and path == "/ipc/sessions":
                body = self._json_body(encoding="utf-8")
                device_id = body.get("device_id")
                if not isinstance(device_id, str) or not device_id:
                    raise HttpError("DEVICE_ID_REQUIRED", "device_id is required", http_status=400)
                device = daemon.security.get_device(device_id)
                if not device or device.get("revoked_at"):
                    raise HttpError("DEVICE_UNKNOWN", "device not found or revoked", http_status=404)
                action = str(body.get("action") or "").strip().lower()
                session_id = body.get("session_id")
                if action and action not in ("new", "activate", "switch"):
                    raise HttpError("SESSION_ACTION_INVALID", f"unknown session action {action!r}",
                                    http_status=400)
                if action in ("activate", "switch") or (not action and isinstance(session_id, str) and session_id):
                    if not isinstance(session_id, str) or not valid_session_id(session_id):
                        raise HttpError("SESSION_ID_INVALID", "session_id has an illegal format",
                                        http_status=400)
                    session = daemon.sessions.activate(device_id, session_id)
                else:
                    session = daemon.sessions.create(device_id, title=body.get("title"), activate=True)
                self._json(200, {
                    "ok": True,
                    "session": session,
                    "session_id": session["session_id"],
                    "active_session_id": session["session_id"],
                }, encoding="utf-8")
                return
            m = re.fullmatch(r"/ipc/sessions/([^/]+)", path)
            if m:
                session_id = unquote(m.group(1))
                if not valid_session_id(session_id):
                    raise HttpError("SESSION_ID_INVALID", "session_id has an illegal format", http_status=400)
                if method == "GET":
                    session = daemon.sessions.get(session_id)
                    self._json(200, {
                        "ok": True,
                        "session": session,
                        "text": daemon.sessions.transcript(session_id),
                    }, encoding="utf-8")
                    return
                if method == "PATCH":
                    body = self._json_body(encoding="utf-8")
                    session = daemon.sessions.rename(session_id, body.get("title"))
                    self._json(200, {"ok": True, "session": session}, encoding="utf-8")
                    return
                if method == "DELETE":
                    daemon.sessions.delete(session_id)
                    self._json(200, {"ok": True, "deleted": True, "session_id": session_id}, encoding="utf-8")
                    return
            raise HttpError("IPC_NOT_FOUND", "IPC endpoint not found", http_status=404)

        # -- HTML / download ----------------------------------------------
        def _handle_root(self) -> None:
            devices = daemon.security.list_devices()
            counts = daemon.tasks.counts()
            rows = "".join(
                "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    html.escape(d["device_id"]), html.escape(d["name"]), html.escape(d["os"]),
                    html.escape(", ".join(d["caps"])),
                )
                for d in devices
            )
            if not rows:
                rows = '<tr><td colspan="4">no paired devices</td></tr>'
            page = f"""<!DOCTYPE html>
<html><head><meta charset="gbk"><title>DSH-98 Bridge</title></head>
<body style="font-family:MS Sans Serif,Arial;background:#c0c0c0;color:#000">
<h1>DSH-98 Bridge</h1>
<p>Daemon {html.escape(DAEMON_VERSION)} / protocol {PROTO_VERSION} / uptime {int(time.time()-daemon.started_at)}s</p>
<p>Queued: {counts.get(TASK_QUEUED,0)} | Delivered: {counts.get(TASK_DELIVERED,0)} |
   Running: {counts.get(TASK_RUNNING,0)} | Completed: {counts.get(TASK_COMPLETED,0)} |
   Failed: {counts.get(TASK_FAILED,0)} | Expired: {counts.get(TASK_EXPIRED,0)}</p>
<table border="1" cellpadding="3" cellspacing="0">
<tr><th>Device</th><th>Name</th><th>OS</th><th>CAPS</th></tr>{rows}</table>
<p><a href="/dl">Download share</a></p>
</body></html>"""
            self._html(200, page)

        def _handle_download(self, method: str) -> None:
            parts = urlsplit(self.path)
            path = unquote(parts.path)
            query = parse_qs(parts.query)
            offset: Optional[int] = None
            length: Optional[int] = None
            resume_offset: Optional[int] = None
            resume_crc: Optional[str] = None
            if "offset" in query:
                try:
                    offset = int(query["offset"][0])
                except (TypeError, ValueError):
                    raise HttpError("RANGE_INVALID", "offset must be an integer", http_status=400) from None
            if "len" in query:
                try:
                    length = int(query["len"][0])
                except (TypeError, ValueError):
                    raise HttpError("RANGE_INVALID", "len must be an integer", http_status=400) from None
            if "resume_offset" in query:
                try:
                    resume_offset = int(query["resume_offset"][0])
                except (TypeError, ValueError):
                    raise HttpError("RESUME_INVALID", "resume_offset must be an integer",
                                    http_status=400) from None
            if "resume_crc32" in query:
                resume_crc = query["resume_crc32"][0].strip().lower()
                if not sec._CRC32_RE.match(resume_crc):
                    raise HttpError("RESUME_INVALID", "resume_crc32 must be 8 hex characters",
                                    http_status=400)
            task_id = query.get("task_id", [""])[0]
            if path in ("/dl", "/dl/"):
                if task_id:
                    # The v1.3.0 client can address a staged file by task id;
                    # only file.download tasks may resolve a share name.
                    task = daemon.tasks.get(task_id)
                    if task is None or task.get("kind") != "file.download":
                        raise HttpError("FILE_NOT_FOUND", "download task not found", http_status=404)
                    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
                    rel = str(payload.get("name") or "")
                    if not rel:
                        raise HttpError("FILE_NOT_FOUND", "download task has no file name", http_status=404)
                else:
                    rel = query.get("file", [""])[0]
                    if not rel:
                        self._dl_listing()
                        return
            else:
                rel = path[len("/dl/"):]
            if not rel:
                self._dl_listing()
                return
            self._dl_file(rel, offset=offset, length=length,
                          resume_offset=resume_offset, resume_crc=resume_crc)

        def _share_files(self) -> list[tuple[str, Path, int]]:
            root = daemon.paths.share_dir
            files: list[tuple[str, Path, int]] = []
            for current, dirs, names in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in names:
                    if name.startswith("."):
                        continue
                    full = Path(current) / name
                    if full.is_symlink() or not full.is_file():
                        continue
                    rel = full.relative_to(root).as_posix()
                    try:
                        size = full.stat().st_size
                    except OSError:
                        continue
                    files.append((rel, full, size))
                    if len(files) >= 500:
                        return files
            files.sort(key=lambda item: item[0])
            return files

        def _dl_listing(self) -> None:
            rows = []
            for rel, _full, size in self._share_files():
                rows.append(
                    '<tr><td><a href="/dl/{}">{}</a></td><td>{}</td></tr>'.format(
                        html.escape(quote(rel, safe="/")), html.escape(rel), size,
                    )
                )
            body = (
                "<!DOCTYPE html><html><head><meta charset=\"gbk\"><title>DSH-98 downloads</title></head>"
                "<body style=\"font-family:MS Sans Serif,Arial;background:#c0c0c0\">"
                "<h1>DSH-98 downloads</h1><table border=\"1\" cellpadding=\"3\" cellspacing=\"0\">"
                "<tr><th>File</th><th>Bytes</th></tr>" + ("".join(rows) or "<tr><td>empty</td><td>0</td></tr>") +
                "</table></body></html>"
            )
            self._html(200, body)

        def _dl_digests(self, target: Path, size: int) -> tuple[str, str]:
            """Whole-file SHA-256/CRC32, cached per (path, mtime, size)."""
            try:
                stat = target.stat()
            except OSError:
                raise HttpError("FILE_NOT_FOUND", "file not found", http_status=404) from None
            key = (str(target), int(stat.st_mtime_ns), int(stat.st_size))
            cached = daemon._digest_cache.get(key)
            if cached is not None:
                return cached
            digest = hashlib.sha256()
            crc = 0
            try:
                with target.open("rb") as handle:
                    while True:
                        block = handle.read(1024 * 1024)
                        if not block:
                            break
                        digest.update(block)
                        crc = zlib.crc32(block, crc)
            except OSError:
                raise HttpError("FILE_NOT_FOUND", "file not found", http_status=404) from None
            value = (digest.hexdigest(), f"{crc & 0xFFFFFFFF:08x}")
            if len(daemon._digest_cache) > 32:
                daemon._digest_cache.clear()
            daemon._digest_cache[key] = value
            return value

        def _dl_prefix_crc(self, target: Path, prefix_length: int) -> str:
            """CRC32 of the first *prefix_length* bytes, streamed in 1 MiB blocks."""
            crc = 0
            remaining = prefix_length
            try:
                with target.open("rb") as handle:
                    while remaining > 0:
                        block = handle.read(min(1024 * 1024, remaining))
                        if not block:
                            break
                        crc = zlib.crc32(block, crc)
                        remaining -= len(block)
            except OSError:
                raise HttpError("FILE_NOT_FOUND", "file not found", http_status=404) from None
            if remaining != 0:
                raise HttpError("RESUME_CONFLICT", "resume prefix extends past the file",
                                http_status=409)
            return f"{crc & 0xFFFFFFFF:08x}"

        def _dl_file(self, rel: str, *, offset: Optional[int] = None,
                     length: Optional[int] = None,
                     resume_offset: Optional[int] = None,
                     resume_crc: Optional[str] = None) -> None:
            target = sec.safe_join(daemon.paths.share_dir, rel)
            if target.is_symlink() or not target.is_file():
                raise HttpError("FILE_NOT_FOUND", "file not found", http_status=404)
            try:
                size = target.stat().st_size
            except OSError:
                raise HttpError("FILE_NOT_FOUND", "file not found", http_status=404) from None
            if size > MAX_DOWNLOAD_BYTES:
                raise HttpError("FILE_TOO_LARGE", "file is too large for the download channel", http_status=413)
            sha, crc = self._dl_digests(target, size)
            start = 0 if offset is None else offset
            if start < 0:
                raise HttpError("RANGE_INVALID", "offset is outside the file", http_status=416)
            resume_accepted = False
            if resume_offset is not None or resume_crc is not None:
                # v1.4.0 resume contract: offset > 0 + resume_crc32 must match
                # the CRC32 of the server-side prefix.  Anything else is a
                # hard 409 so the client truncates its .part and restarts.
                if resume_offset is None:
                    resume_offset = start
                if resume_crc is None or resume_offset <= 0:
                    raise HttpError("RESUME_CONFLICT",
                                    "resume_offset > 0 and resume_crc32 are required",
                                    http_status=409)
                if resume_offset != start or resume_offset > size:
                    raise HttpError("RESUME_CONFLICT",
                                    "resume offset does not match the current source file",
                                    http_status=409)
                prefix_crc = self._dl_prefix_crc(target, resume_offset)
                if prefix_crc.lower() != resume_crc.lower():
                    raise HttpError("RESUME_CONFLICT",
                                    "source file prefix CRC32 changed; restart from zero",
                                    http_status=409)
                resume_accepted = True
            if start > size:
                raise HttpError("RANGE_INVALID", "offset is outside the file", http_status=416)
            if length is None or length <= 0:
                wanted = size - start
                if wanted > MAX_DOWNLOAD_BYTES:
                    wanted = MAX_DOWNLOAD_BYTES
            else:
                wanted = min(length, size - start, MAX_DOWNLOAD_BYTES)
            try:
                with target.open("rb") as handle:
                    handle.seek(start)
                    data = handle.read(wanted)
            except OSError:
                raise HttpError("FILE_NOT_FOUND", "file not found", http_status=404) from None
            chunk_crc = zlib.crc32(data) & 0xFFFFFFFF
            fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", target.name) or "download.bin"
            headers = {
                "X-Content-SHA256": sha,
                "X-Content-CRC32": crc,
                "X-Content-Size": str(size),
                "X-Chunk-Offset": str(start),
                "X-Chunk-Length": str(len(data)),
                "X-Chunk-CRC32": f"{chunk_crc:08x}",
                "Accept-Ranges": "bytes",
                "Content-Disposition": f'attachment; filename="{fallback}"',
            }
            if resume_accepted:
                headers["X-Resume-Accepted"] = "1"
                headers["X-Resume-Offset"] = str(resume_offset)
                self._send_bytes(206, data, "application/octet-stream", headers=headers)
            else:
                self._send_bytes(200, data, "application/octet-stream", headers=headers)

    return Handler


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[list[str]] = None) -> DaemonConfig:
    parser = argparse.ArgumentParser(description="DSH-98 Bridge daemon (Phase 1 core)")
    parser.add_argument("--data-dir", default=str(default_data_dir()))
    parser.add_argument("--http-port", type=int, default=DEFAULT_HTTP_PORT)
    parser.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT)
    parser.add_argument("--advertise-ip", default="")
    parser.add_argument("--chat-backend", choices=("dsh", "echo", "native"), default="dsh")
    parser.add_argument("--chat-timeout", type=float, default=110.0)
    parser.add_argument("--task-ttl", type=float, default=300.0)
    parser.add_argument("--redeliver-after", type=float, default=5.0)
    parser.add_argument("--pair-window", type=float, default=sec.PAIRING_RATE_WINDOW)
    parser.add_argument("--pair-attempts", type=int, default=sec.PAIRING_MAX_ATTEMPTS)
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args(argv)
    return DaemonConfig(
        data_dir=Path(args.data_dir),
        http_port=int(args.http_port),
        udp_port=int(args.udp_port),
        advertise_ip=args.advertise_ip,
        chat_backend=args.chat_backend,
        chat_timeout=float(args.chat_timeout),
        task_ttl=float(args.task_ttl),
        redeliver_after=float(args.redeliver_after),
        pair_window=float(args.pair_window),
        pair_attempts=int(args.pair_attempts),
        log_level=args.log_level,
    )


def main(argv: Optional[list[str]] = None) -> int:
    config = parse_args(argv)
    daemon = Dsh98Daemon(config)
    return daemon.run()


if __name__ == "__main__":
    sys.exit(main())
