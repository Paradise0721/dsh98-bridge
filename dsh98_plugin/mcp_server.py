#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH-98 Bridge MCP stdio adapter.

This is a **stateless** adapter: it never keeps device or task state.  Every
device query and task operation goes through ``DaemonManager`` and the local,
``IPC_SECRET``-protected daemon IPC surface.  All logs go to stderr; stdout is
reserved exclusively for newline-delimited JSON-RPC 2.0 messages.

Tools exposed to DSH:
  * ``retro_status``    - list registered Win98/XP devices
  * ``retro_exec``      - dispatch one audited capability operation and wait
  * ``retro_push_file`` - stage + push one file into the client's inbox/
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode

# Direct execution (as configured in docs/legacy_mcp/dsh_mcp_config.json) must work from any
# working directory.  Add the repository root before importing project modules.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from dsh98_plugin.core import security as sec  # noqa: E402
from dsh98_plugin.core.daemon_manager import DaemonError, DaemonManager, DaemonStatus  # noqa: E402

SERVER_NAME = "dsh98-bridge"
SERVER_VERSION = "1.0.0-phase2"
MCP_PROTOCOL_VERSION = "2024-11-05"
_SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18"})
ONLINE_WINDOW_SECONDS = 90.0
DEFAULT_EXEC_TIMEOUT = 15.0
MIN_EXEC_TIMEOUT = 0.5
MAX_EXEC_TIMEOUT = 120.0
DEFAULT_MAX_PUSH_BYTES = sec.MAX_MCP_PUSH_BYTES
PUSH_TIMEOUT_SECONDS = 60.0
POLL_INTERVAL = 0.2
TERMINAL_STATUSES = frozenset({"COMPLETED", "FAILED", "EXPIRED", "CANCELLED"})

logger = logging.getLogger("dsh98.mcp")


def configure_logging(level: str = "INFO") -> None:
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)


class ToolFailure(Exception):
    """A recoverable tool-level failure returned to the MCP client."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class McpRpcError(Exception):
    """A JSON-RPC protocol error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Daemon bridge (all state lives in daemon)
# ---------------------------------------------------------------------------
class DaemonBridge:
    def __init__(self, data_dir: Optional[Path | str] = None, *, online_window: float = ONLINE_WINDOW_SECONDS):
        self.manager = DaemonManager(data_dir)
        self.online_window = float(online_window)

    def ensure(self) -> DaemonStatus:
        try:
            return self.manager.ensure_running()
        except DaemonError as exc:
            raise ToolFailure(exc.code, exc.message) from exc

    def ipc(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        raw_body: Optional[bytes] = None,
        content_type: Optional[str] = None,
        timeout: float = 15.0,
        port: Optional[int] = None,
    ) -> dict[str, Any]:
        try:
            return self.manager.ipc_request(
                method,
                path,
                payload=payload,
                raw_body=raw_body,
                content_type=content_type,
                timeout=timeout,
                port=port,
            )
        except DaemonError as exc:
            raise ToolFailure(exc.code, exc.message) from exc


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------
def _parse_iso(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _tool_status(bridge: DaemonBridge) -> dict[str, Any]:
    status = bridge.ensure()
    data = bridge.ipc("GET", "/ipc/devices", port=status.http_port, timeout=10.0)
    now = time.time()
    devices: list[dict[str, Any]] = []
    for raw in data.get("devices", []):
        if not isinstance(raw, dict):
            continue
        last_seen_ts = _parse_iso(raw.get("last_seen"))
        age = None if last_seen_ts is None else max(0.0, now - last_seen_ts)
        revoked = bool(raw.get("revoked_at"))
        online = (not revoked) and age is not None and age <= bridge.online_window
        devices.append({
            "device_id": raw.get("device_id"),
            "name": raw.get("name"),
            "os": raw.get("os"),
            "generation": raw.get("generation"),
            "proto": raw.get("proto"),
            "caps": list(raw.get("caps") or []),
            "online": online,
            "revoked": revoked,
            "last_seen": raw.get("last_seen"),
            "heartbeat_age_seconds": None if age is None else round(age, 1),
        })
    devices.sort(key=lambda item: (str(item.get("name") or ""), str(item.get("device_id") or "")))
    return {
        "ok": True,
        "server": {
            "name": SERVER_NAME,
            "version": SERVER_VERSION,
            "pid": status.pid,
            "http_port": status.http_port,
            "udp_port": status.udp_port,
            "daemon_version": status.version,
            "online_window_seconds": bridge.online_window,
        },
        "devices": devices,
        "count": len(devices),
        "server_time": sec.utc_iso(now),
    }


def _get_task(bridge: DaemonBridge, status: DaemonStatus, task_id: str, timeout: float = 5.0) -> dict[str, Any]:
    response = bridge.ipc("GET", f"/ipc/tasks/{task_id}", port=status.http_port, timeout=timeout)
    task = response.get("task")
    if not isinstance(task, dict):
        raise ToolFailure("TASK_NOT_FOUND", f"task {task_id!r} was not returned by the daemon")
    return task


def _cancel_task(bridge: DaemonBridge, status: DaemonStatus, task_id: str) -> Optional[dict[str, Any]]:
    try:
        response = bridge.ipc(
            "POST", f"/ipc/tasks/{task_id}/cancel", payload={}, port=status.http_port, timeout=5.0
        )
        task = response.get("task")
        return task if isinstance(task, dict) else None
    except ToolFailure as exc:
        logger.warning("cancel task %s failed: %s %s", task_id, exc.code, exc.message)
        return None


def _wait_task(bridge: DaemonBridge, status: DaemonStatus, task_id: str, timeout: float) -> tuple[dict[str, Any], bool]:
    deadline = time.monotonic() + timeout
    last: Optional[dict[str, Any]] = None
    while time.monotonic() < deadline:
        last = _get_task(bridge, status, task_id)
        if last.get("status") in TERMINAL_STATUSES:
            return last, False
        time.sleep(POLL_INTERVAL)
    # One last check avoids reporting a timeout for a task that just finished.
    try:
        final = _get_task(bridge, status, task_id)
    except ToolFailure:
        final = None
    if final is not None:
        last = final
        if final.get("status") in TERMINAL_STATUSES:
            return final, False
    cancelled = _cancel_task(bridge, status, task_id)
    if cancelled is not None:
        last = cancelled
    # Give a responsive client a brief chance to acknowledge the cancel.
    cancel_deadline = time.monotonic() + 1.0
    while time.monotonic() < cancel_deadline:
        try:
            current = _get_task(bridge, status, task_id)
        except ToolFailure:
            break
        last = current
        if current.get("status") in TERMINAL_STATUSES:
            break
        if current.get("status") != "CANCEL_REQUESTED" and time.monotonic() > cancel_deadline:
            break
        time.sleep(POLL_INTERVAL)
    return last or {"task_id": task_id, "status": "CANCEL_REQUESTED"}, True


def _task_payload(task: dict[str, Any], *, operation: str, device_id: str, timed_out: bool,
                  elapsed: float) -> dict[str, Any]:
    status = str(task.get("status") or "UNKNOWN")
    base: dict[str, Any] = {
        "device_id": device_id,
        "operation": operation,
        "task_id": task.get("task_id"),
        "status": status,
        "timed_out": timed_out,
        "elapsed_seconds": round(elapsed, 3),
        "delivery_count": task.get("delivery_count"),
        "created_at": task.get("created_at"),
        "completed_at": task.get("completed_at"),
    }
    if timed_out:
        base.update({
            "ok": False,
            "error": "TIMEOUT",
            "message": f"operation did not finish within the requested timeout; cancel requested ({status})",
            "cancel_requested": True,
        })
        return base
    if status == "COMPLETED":
        base.update({"ok": True, "result": task.get("result")})
        return base
    base.update({
        "ok": False,
        "error": f"TASK_{status}",
        "message": task.get("error") or f"operation ended in {status}",
    })
    return base


def _tool_exec(bridge: DaemonBridge, device_id: Any, operation: Any, args: Any,
               timeout: Any) -> dict[str, Any]:
    if not isinstance(device_id, str) or not device_id.strip():
        raise ToolFailure("DEVICE_ID_INVALID", "device_id must be a non-empty string")
    if not isinstance(operation, str) or not operation.strip():
        raise ToolFailure("OPERATION_INVALID", "operation must be a non-empty string")
    operation = operation.strip()
    if operation not in sec.CAPABILITIES:
        raise ToolFailure(
            "UNSUPPORTED_OPERATION",
            f"operation {operation!r} is not in the audited capability table; shell/free-form commands are forbidden",
        )
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolFailure("ARGS_INVALID", "args must be a JSON object")
    if timeout is None:
        timeout_value = DEFAULT_EXEC_TIMEOUT
    else:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ToolFailure("TIMEOUT_INVALID", "timeout must be a number")
        timeout_value = float(timeout)
    if not MIN_EXEC_TIMEOUT <= timeout_value <= MAX_EXEC_TIMEOUT:
        raise ToolFailure("TIMEOUT_INVALID", f"timeout must be {MIN_EXEC_TIMEOUT}..{MAX_EXEC_TIMEOUT} seconds")

    status = bridge.ensure()
    started = time.monotonic()
    try:
        created = bridge.ipc(
            "POST", "/ipc/tasks",
            payload={
                "device_id": device_id,
                "kind": operation,
                "payload": args,
                "ttl": max(60.0, timeout_value + 30.0),
            },
            port=status.http_port,
            timeout=10.0,
        )
    except ToolFailure:
        raise
    task = created.get("task")
    if not isinstance(task, dict) or not task.get("task_id"):
        raise ToolFailure("TASK_CREATE_FAILED", "daemon did not return a task id")
    task_id = str(task["task_id"])
    task, timed_out = _wait_task(bridge, status, task_id, timeout_value)
    elapsed = time.monotonic() - started
    return _task_payload(task, operation=operation, device_id=device_id, timed_out=timed_out, elapsed=elapsed)


def _push_file_payload(task: dict[str, Any], file_info: dict[str, Any], device_id: str,
                       elapsed: float) -> dict[str, Any]:
    payload = _task_payload(task, operation="file.download", device_id=device_id, timed_out=False, elapsed=elapsed)
    payload["file"] = file_info
    if payload.get("ok"):
        payload["message"] = "file delivered to the client inbox"
    return payload


def _tool_push_file(bridge: DaemonBridge, device_id: Any, local_path: Any, remote_name: Any,
                    overwrite: Any, max_push_bytes: int) -> dict[str, Any]:
    if not isinstance(device_id, str) or not device_id.strip():
        raise ToolFailure("DEVICE_ID_INVALID", "device_id must be a non-empty string")
    if not isinstance(local_path, str) or not local_path.strip():
        raise ToolFailure("LOCAL_PATH_INVALID", "local_path must be a non-empty string")
    if not isinstance(remote_name, str) or not remote_name.strip():
        raise ToolFailure("REMOTE_NAME_INVALID", "remote_name must be a non-empty string")
    if not isinstance(overwrite, bool):
        raise ToolFailure("OVERWRITE_INVALID", "overwrite must be a boolean")

    try:
        clean_name = sec.validate_inbox_name(remote_name.strip())
    except sec.SecurityError as exc:
        raise ToolFailure(exc.code, exc.message) from exc

    path = Path(local_path).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ToolFailure("LOCAL_FILE_NOT_FOUND", f"local file not found: {local_path}") from exc
    if not resolved.is_file():
        raise ToolFailure("LOCAL_FILE_NOT_REGULAR", f"local path is not a regular file: {local_path}")
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        raise ToolFailure("LOCAL_FILE_UNREADABLE", f"cannot stat local file: {exc}") from exc
    if size > max_push_bytes:
        raise ToolFailure("FILE_TOO_LARGE", f"file is {size} bytes; maximum is {max_push_bytes} bytes")
    try:
        data = resolved.read_bytes()
    except OSError as exc:
        raise ToolFailure("LOCAL_FILE_UNREADABLE", f"cannot read local file: {exc}") from exc
    if len(data) != size:
        raise ToolFailure("LOCAL_FILE_CHANGED", "local file changed while it was being read")
    sha256 = hashlib.sha256(data).hexdigest()
    crc32 = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"

    status = bridge.ensure()
    devices = bridge.ipc("GET", "/ipc/devices", port=status.http_port, timeout=10.0).get("devices", [])
    target = next((item for item in devices if item.get("device_id") == device_id), None)
    if target is None or target.get("revoked_at"):
        raise ToolFailure("DEVICE_NOT_FOUND", f"device {device_id!r} is not registered or has been revoked")
    if "file.download" not in (target.get("caps") or []):
        raise ToolFailure("OP_NOT_CAPABLE", "device has not declared the file.download capability")

    try:
        staged = bridge.ipc(
            "POST",
            "/ipc/share?" + urlencode({"name": clean_name, "overwrite": "1" if overwrite else "0"}),
            raw_body=data,
            content_type="application/octet-stream",
            port=status.http_port,
            timeout=30.0,
        )
    except ToolFailure:
        raise
    if str(staged.get("sha256", "")).lower() != sha256 or str(staged.get("crc32", "")).lower() != crc32:
        raise ToolFailure("STAGE_HASH_MISMATCH", "daemon staging hash does not match the local file")
    if int(staged.get("size", -1)) != size:
        raise ToolFailure("STAGE_SIZE_MISMATCH", "daemon staging size does not match the local file")

    file_info = {
        "name": clean_name,
        "path": "inbox\\" + clean_name,
        "size": size,
        "sha256": sha256,
        "crc32": crc32,
        "download": f"/dl/{quote(clean_name, safe='')}",
    }
    started = time.monotonic()
    created = bridge.ipc(
        "POST", "/ipc/tasks",
        payload={
            "device_id": device_id,
            "kind": "file.download",
            "payload": {
                **file_info,
                "url": file_info["download"],
                "overwrite": overwrite,
            },
            "ttl": 300.0,
        },
        port=status.http_port,
        timeout=10.0,
    )
    task = created.get("task")
    if not isinstance(task, dict) or not task.get("task_id"):
        raise ToolFailure("TASK_CREATE_FAILED", "daemon did not return a task id")
    task_id = str(task["task_id"])
    task, timed_out = _wait_task(bridge, status, task_id, PUSH_TIMEOUT_SECONDS)
    elapsed = time.monotonic() - started
    if timed_out:
        payload = _task_payload(task, operation="file.download", device_id=device_id, timed_out=True, elapsed=elapsed)
        payload["file"] = file_info
        return payload
    return _push_file_payload(task, file_info, device_id, elapsed)


# ---------------------------------------------------------------------------
# Tool schema
# ---------------------------------------------------------------------------
TOOLS: list[dict[str, Any]] = [
    {
        "name": "retro_status",
        "description": (
            "List registered DSH-98 Win98/XP bridge devices with device_id, name, "
            "OS generation, declared CAPS and online/heartbeat state."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "retro_exec",
        "description": (
            "Dispatch one audited operation from the generation capability table to a "
            "Win98/XP device, then wait for COMPLETED/FAILED/EXPIRED. Free-form shell "
            "commands are never accepted. Returns structured UTF-8 JSON."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string", "description": "Registered device id."},
                "operation": {"type": "string", "description": "Capability name, e.g. chat, sys.info, fs.list."},
                "args": {"type": "object", "description": "Structured operation arguments.", "default": {}},
                "timeout": {
                    "type": "number",
                    "minimum": MIN_EXEC_TIMEOUT,
                    "maximum": MAX_EXEC_TIMEOUT,
                    "default": DEFAULT_EXEC_TIMEOUT,
                    "description": "Seconds to wait before cancelling the task (default 15).",
                },
            },
            "required": ["device_id", "operation"],
            "additionalProperties": False,
        },
    },
    {
        "name": "retro_push_file",
        "description": (
            "Stage a local file (default 2 MiB limit) with SHA-256/CRC32 and push it to "
            "the client's inbox\\ sandbox. remote_name must be a plain filename; "
            "path traversal and sensitive system filenames are rejected."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "local_path": {"type": "string", "description": "Readable local file path."},
                "remote_name": {"type": "string", "description": "Plain filename inside the client inbox\\."},
                "overwrite": {"type": "boolean", "default": False},
            },
            "required": ["device_id", "local_path", "remote_name"],
            "additionalProperties": False,
        },
    },
]


# ---------------------------------------------------------------------------
# MCP JSON-RPC server
# ---------------------------------------------------------------------------
def _tool_result(value: dict[str, Any], *, is_error: Optional[bool] = None) -> dict[str, Any]:
    error = bool(value.get("error")) if is_error is None else bool(is_error)
    text = json.dumps(value, ensure_ascii=False, indent=2)
    return {
        "content": [{"type": "text", "text": text}],
        "isError": error,
    }


class McpServer:
    def __init__(self, bridge: DaemonBridge, *, max_push_bytes: int = DEFAULT_MAX_PUSH_BYTES) -> None:
        self.bridge = bridge
        self.max_push_bytes = int(max_push_bytes)
        self.shutdown_requested = False

    def handle(self, message: Any) -> Any:
        if isinstance(message, list):
            if not message:
                return self._error(None, -32600, "Invalid Request")
            responses = [response for response in (self.handle_one(item) for item in message) if response is not None]
            return responses or None
        return self.handle_one(message)

    def handle_one(self, message: Any) -> Optional[dict[str, Any]]:
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")
        msg_id = message.get("id", None)
        has_id = "id" in message
        if message.get("jsonrpc") != "2.0":
            return self._error(msg_id if has_id else None, -32600, "Invalid Request")
        method = message.get("method")
        if not isinstance(method, str) or not method:
            return self._error(msg_id if has_id else None, -32600, "Invalid Request")
        params = message.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self._error(msg_id if has_id else None, -32602, "Invalid params")

        if method == "notifications/initialized":
            return None
        if method == "notifications/cancelled":
            logger.info("client cancelled a notification")
            return None
        if method == "exit" and not has_id:
            self.shutdown_requested = True
            return None
        if not has_id:
            logger.info("unhandled notification: %s", method)
            return None

        try:
            if method == "initialize":
                return self._ok(msg_id, self._initialize(params))
            if method == "tools/list":
                return self._ok(msg_id, {"tools": TOOLS})
            if method == "tools/call":
                return self._ok(msg_id, self._tools_call(params))
            if method == "ping":
                return self._ok(msg_id, {})
            if method == "shutdown":
                self.shutdown_requested = True
                return self._ok(msg_id, None)
            raise McpRpcError(-32601, f"Method not found: {method}")
        except McpRpcError as exc:
            return self._error(msg_id, exc.code, exc.message)
        except ToolFailure as exc:
            logger.info("tool failure %s: %s", exc.code, exc.message)
            return self._ok(msg_id, _tool_result({"ok": False, "error": exc.code, "message": exc.message},
                                                 is_error=True))
        except Exception:
            logger.exception("unexpected MCP request failure")
            return self._ok(msg_id, _tool_result({"ok": False, "error": "INTERNAL_ERROR",
                                                  "message": "internal MCP adapter error"}, is_error=True))

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = requested if isinstance(requested, str) and requested in _SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": (
                "DSH-98 Bridge tools. retro_exec dispatches only audited capability "
                "operations to Win98/XP devices; retro_push_file writes only to the "
                "client's inbox\\ sandbox."
            ),
        }

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise McpRpcError(-32602, "tools/call requires a tool name")
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise McpRpcError(-32602, "tools/call arguments must be an object")
        try:
            if name == "retro_status":
                return _tool_result(_tool_status(self.bridge))
            if name == "retro_exec":
                value = _tool_exec(
                    self.bridge,
                    arguments.get("device_id"),
                    arguments.get("operation"),
                    arguments.get("args", {}),
                    arguments.get("timeout", DEFAULT_EXEC_TIMEOUT),
                )
                return _tool_result(value)
            if name == "retro_push_file":
                value = _tool_push_file(
                    self.bridge,
                    arguments.get("device_id"),
                    arguments.get("local_path"),
                    arguments.get("remote_name"),
                    arguments.get("overwrite", False),
                    self.max_push_bytes,
                )
                return _tool_result(value)
        except ToolFailure as exc:
            logger.info("tool %s failed: %s %s", name, exc.code, exc.message)
            return _tool_result({"ok": False, "error": exc.code, "message": exc.message}, is_error=True)
        except sec.SecurityError as exc:
            logger.info("tool %s security failure: %s %s", name, exc.code, exc.message)
            return _tool_result({"ok": False, "error": exc.code, "message": exc.message}, is_error=True)
        raise McpRpcError(-32602, f"unknown tool: {name}")

    @staticmethod
    def _ok(msg_id: Any, result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def write_message(message: Any) -> None:
    # stdout is reserved for JSON-RPC; no logging or print may touch it.
    line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.buffer.write(line.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def run_stdio(server: McpServer) -> int:
    for raw_line in sys.stdin.buffer:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            message = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            write_message(McpServer._error(None, -32700, "Parse error"))
            continue
        response = server.handle(message)
        if response is not None:
            write_message(response)
        if server.shutdown_requested:
            break
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DSH-98 Bridge MCP stdio adapter")
    parser.add_argument("--data-dir", default="", help="daemon data directory (default: DSH98_DATA_DIR or LOCALAPPDATA/DSH98)")
    parser.add_argument("--online-window", type=float, default=ONLINE_WINDOW_SECONDS)
    parser.add_argument("--max-push-bytes", type=int, default=DEFAULT_MAX_PUSH_BYTES)
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    configure_logging()
    args = build_parser().parse_args(argv)
    configure_logging(args.log_level)
    data_dir = Path(args.data_dir) if args.data_dir else None
    bridge = DaemonBridge(data_dir, online_window=args.online_window)
    server = McpServer(bridge, max_push_bytes=args.max_push_bytes)
    logger.info("MCP adapter started: data=%s", bridge.manager.paths.data_dir)
    return run_stdio(server)


if __name__ == "__main__":
    sys.exit(main())
