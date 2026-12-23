#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 1 automated acceptance tests for the DSH-98 core.

Run from the repository root:

    python tests/test_phase1.py

The suite uses a temporary data directory and ephemeral HTTP/UDP ports, and
never needs a real DSH model credential (the chat backend is set to ``echo``).
Every daemon is stopped from a ``finally`` block.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dsh98_plugin.core import security as sec  # noqa: E402
from dsh98_plugin.core.daemon import SessionStore, valid_session_id  # noqa: E402
from dsh98_plugin.core.daemon_manager import DaemonError, DaemonManager  # noqa: E402

PASS = 0
FAIL = 0
CHECK_COUNT = 0
_UNSET = object()


def check(condition: Any, message: str) -> None:
    global CHECK_COUNT
    if not condition:
        raise AssertionError(message)
    CHECK_COUNT += 1
    print(f"  PASS {message}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def http(
    port: int,
    method: str,
    path: str,
    *,
    payload: Any = _UNSET,
    token: Optional[str] = None,
    secret: Optional[str] = None,
    encoding: str = "gbk",
    ensure_ascii: bool = False,
    timeout: float = 15.0,
) -> tuple[int, dict[str, str], bytes]:
    headers: dict[str, str] = {"Connection": "close"}
    data: Optional[bytes] = None
    if payload is not _UNSET:
        data = json.dumps(payload, ensure_ascii=ensure_ascii).encode(encoding)
        headers["Content-Type"] = f"application/json; charset={encoding}"
    if token:
        headers["Authorization"] = "Bearer " + token
    if secret:
        headers["X-IPC-Secret"] = secret
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def octet_http(
    port: int,
    path: str,
    data: bytes,
    *,
    token: Optional[str] = None,
    extra_headers: Optional[dict[str, str]] = None,
    timeout: float = 15.0,
) -> tuple[int, dict[str, str], bytes]:
    headers = {
        "Connection": "close",
        "Content-Type": "application/octet-stream",
        "Content-Length": str(len(data)),
    }
    headers.update(extra_headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def json_body(body: bytes, encoding: str = "gbk") -> dict[str, Any]:
    value = json.loads(body.decode(encoding, errors="replace"))
    if not isinstance(value, dict):
        raise AssertionError("expected JSON object")
    return value


def raw_http(port: int, request: bytes, timeout: float = 5.0) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(request)
        chunks = []
        while True:
            try:
                data = sock.recv(65536)
            except socket.timeout:
                break
            if not data:
                break
            chunks.append(data)
        return b"".join(chunks)


def wait_until(predicate, timeout: float = 3.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# ---------------------------------------------------------------------------
# Unit tests: security.py (deterministic fake clock)
# ---------------------------------------------------------------------------
def test_security_unit() -> None:
    section("security.py unit tests")
    clock = [1_000_000.0]
    root = tempfile.mkdtemp(prefix="dsh98-sec-")
    try:
        manager = sec.SecurityManager(root, now=lambda: clock[0])
        issued = manager.issue_pairing_code()
        code = issued["code"]
        check(len(code) == 6 and code.isdigit(), "pairing code is exactly six digits")
        check(issued["expires_in"] == 600, "pairing code TTL is 600 seconds")

        state_text = Path(root, "security.json").read_text(encoding="utf-8")
        check(code not in state_text, "pairing code plaintext is not persisted")

        wrong = "000000" if code != "000000" else "111111"
        for index in range(5):
            try:
                manager.pair(wrong, ip="203.0.113.1", name="bad", os_name="Win98", proto=1, caps=[])
            except sec.PairingError:
                pass
            else:
                raise AssertionError(f"wrong code #{index + 1} was accepted")
        try:
            manager.pair(code, ip="203.0.113.1", name="bad", os_name="Win98", proto=1, caps=[])
        except sec.RateLimited as exc:
            check(exc.retry_after is not None and exc.retry_after > 0, "sixth attempt inside 60s is rate limited")
        else:
            raise AssertionError("rate limit did not trigger after five wrong attempts")

        clock[0] += 61.0
        result = manager.pair(
            code, ip="203.0.113.1", name="测试客户端98", os_name="Win98SE", proto=1,
            caps=["chat", "fs.list", "fs.push"],
        )
        check(len(bytes.fromhex(result.token)) == 32, "issued device_token is 32 bytes / 256 bits")
        check(len(result.token) == 64, "device_token hex form is 64 characters")
        check(result.device["generation"] == "win98", "Win98 generation normalised")
        check(set(result.device["caps"]) == {"chat", "fs.list", "fs.push"}, "requested caps accepted")

        digest = hashlib.sha256(result.token.encode("ascii")).hexdigest()
        state_text = Path(root, "security.json").read_text(encoding="utf-8")
        check(result.token not in state_text, "plaintext token is not persisted")
        check(digest in state_text, "only the SHA-256 token hash is persisted")
        audit_text = Path(root, "audit.log").read_text(encoding="utf-8")
        check(result.token not in audit_text and code not in audit_text, "audit log contains no token or code")

        try:
            manager.pair(code, ip="203.0.113.2", name="again", os_name="Win98", proto=1, caps=[])
        except sec.PairingUsed:
            check(True, "pairing code is one-time")
        else:
            raise AssertionError("used pairing code was accepted")

        screen_caps = sec.validate_capabilities("win98", 1, ["screen.capture", "chat"])
        check(set(screen_caps) == {"screen.capture", "chat"},
              "Win98 accepts the shared screen.capture capability")
        try:
            sec.validate_capabilities("win98", 1, ["process.list"])
        except sec.CapabilityError:
            check(True, "Win98 cannot claim XP-only process.list")
        else:
            raise AssertionError("Win98 accepted an XP-only capability")
        check(
            set(sec.validate_capabilities("winxp", 1, ["screen.capture", "process.list", "chat"]))
            == {"screen.capture", "process.list", "chat"},
            "XP generation accepts screen.capture/process.list",
        )

        for bad_path in ("..\\x", "a/../../b", "C:\\Windows\\x", "/etc/passwd", "CON", "dir/file:stream"):
            try:
                sec.safe_relative_path(bad_path)
            except sec.SecurityError:
                pass
            else:
                raise AssertionError(f"unsafe path accepted: {bad_path!r}")
        check(True, "path traversal / absolute / reserved / ADS paths rejected")
        check(sec.is_sensitive_path(r"C:\Windows\System32"), "Windows system directory is sensitive")
        check(not sec.is_sensitive_path(str(Path(root, "share", "a.txt"))), "staging path is not sensitive")

        manager.revoke_device(result.device["device_id"])
        check(manager.authenticate(result.token) is None, "revoked token is rejected")

        issued2 = manager.issue_pairing_code()
        clock[0] += 601.0
        try:
            manager.pair(issued2["code"], ip="203.0.113.3", name="late", os_name="WinXP", proto=1, caps=[])
        except sec.PairingExpired:
            check(True, "pairing code expires after ten minutes")
        else:
            raise AssertionError("expired pairing code was accepted")

        issued3 = manager.issue_pairing_code()
        result2 = manager.pair(issued3["code"], ip="203.0.113.4", name="xp", os_name="Windows XP", proto=1,
                               caps=["chat", "screen.capture"])
        check(result2.device["generation"] == "winxp", "re-pairing after revoke issues a new device")
        check(result2.token != result.token, "re-pairing issues a fresh token")
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Singleton: three concurrent manager starts + a direct duplicate daemon
# ---------------------------------------------------------------------------
def test_singleton() -> None:
    section("singleton / concurrent auto-start")
    root = tempfile.mkdtemp(prefix="dsh98-single-")
    helpers: list[subprocess.Popen] = []
    manager: Optional[DaemonManager] = None
    try:
        helper = Path(root) / "ensure_helper.py"
        helper.write_text(
            "import json, sys\n"
            f"sys.path.insert(0, {str(REPO)!r})\n"
            "from dsh98_plugin.core.daemon_manager import DaemonManager\n"
            "m = DaemonManager(sys.argv[1], http_port=0, udp_port=0, "
            "daemon_args=['--chat-backend', 'echo'], start_timeout=30)\n"
            "s = m.ensure_running()\n"
            "print(json.dumps({'pid': s.pid, 'port': s.http_port, 'udp': s.udp_port}))\n",
            encoding="utf-8",
        )
        for _ in range(3):
            helpers.append(subprocess.Popen(
                [sys.executable, str(helper), root],
                cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ))
        results = []
        for process in helpers:
            out, err = process.communicate(timeout=60)
            check(process.returncode == 0, f"helper manager start exits 0 ({err[-200:] if err else 'no stderr'})")
            results.append(json.loads(out.strip()))
        pids = {item["pid"] for item in results}
        check(len(pids) == 1, "three concurrent managers converge on one daemon pid")
        ports = {item["port"] for item in results}
        check(len(ports) == 1, "all managers report the same HTTP port")

        manager = DaemonManager(root, http_port=0, udp_port=0, start_timeout=20)
        status = manager.ensure_running()
        check(status.pid in pids, "ensure_running reuses the existing singleton")

        duplicate = subprocess.run(
            [sys.executable, "-m", "dsh98_plugin.core.daemon", "--data-dir", root,
             "--http-port", "0", "--udp-port", "0"],
            cwd=str(REPO), capture_output=True, text=True, timeout=25,
        )
        check(duplicate.returncode == 3, "direct second daemon exits with code 3 (singleton lock)")
        check(manager.status().pid in pids, "original daemon survives the duplicate attempt")
    finally:
        for process in helpers:
            if process.poll() is None:
                process.kill()
        if manager is not None:
            try:
                manager.stop()
            except Exception:
                pass
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Restart persistence: device token and task state survive a daemon restart
# ---------------------------------------------------------------------------
def test_restart_persistence() -> None:
    section("restart persistence / offline resend after restart")
    root = tempfile.mkdtemp(prefix="dsh98-restart-")
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "0.5"],
        start_timeout=25,
    )
    running = False
    try:
        status = manager.ensure_running()
        port = status.http_port
        secret = manager.ipc_secret()
        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
        pairing_code = json_body(body, "utf-8")["code"]
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": pairing_code, "name": "重启测试", "os": "Win98", "proto": 1, "caps": ["chat"]},
        )
        paired = json_body(body, "gbk")
        token = paired["device_token"]
        device_id = paired["device"]["device_id"]

        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "persist"}},
                             secret=secret, encoding="utf-8")
        task_id = json_body(body, "utf-8")["task"]["task_id"]
        code, _, body = http(port, "POST", "/poll", payload={}, token=token)
        first = [t for t in json_body(body, "gbk")["tasks"] if t["task_id"] == task_id]
        check(bool(first) and first[0]["status"] == "DELIVERED", "task is DELIVERED before restart")

        check(manager.stop() is True, "daemon stops before restart")
        running = False
        time.sleep(0.5)
        running = True
        status2 = manager.ensure_running()
        port2 = status2.http_port
        secret2 = manager.ipc_secret()
        check(status2.pid != status.pid and secret2 != secret, "restart creates a new daemon instance and secret")

        code, _, body = http(port2, "POST", "/heartbeat", payload={}, token=token)
        check(code == 200 and json_body(body, "gbk")["device_id"] == device_id,
              "device token remains valid across restart")

        time.sleep(0.8)
        code, _, body = http(port2, "POST", "/poll", payload={}, token=token)
        again = [t for t in json_body(body, "gbk")["tasks"] if t["task_id"] == task_id]
        check(bool(again) and again[0]["delivery_count"] == 2,
              "persisted DELIVERED task is redelivered after restart with the same id")
        http(port2, "POST", "/ack", payload={"task_id": task_id}, token=token)
        http(port2, "POST", "/result", payload={"task_id": task_id, "status": "running"}, token=token)
        code, _, body = http(port2, "POST", "/result",
                             payload={"task_id": task_id, "status": "completed", "result": {"text": "ok"}},
                             token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "COMPLETED",
              "task reaches COMPLETED after restart")
        check(manager.stop() is True, "daemon stops after restart test")
        running = False
    finally:
        if running:
            try:
                manager.stop()
            except Exception as exc:
                print(f"  cleanup: restart daemon stop failed: {exc}")
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Main integration run
# ---------------------------------------------------------------------------
def test_integration() -> None:
    section("integration daemon")
    root = tempfile.mkdtemp(prefix="dsh98-int-")
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "1.0"],
        start_timeout=25,
    )
    daemon_started = False
    try:
        status = manager.ensure_running()
        daemon_started = True
        port = status.http_port
        secret = manager.ipc_secret()
        check(status.running and port and status.udp_port, "daemon auto-started with HTTP and UDP ports")
        check(bool(secret) and len(secret) == 64, "manager generated a 64-hex-char local IPC secret")
        state = json.loads(Path(root, "daemon.json").read_text(encoding="utf-8"))
        check(state["http_host"] == "0.0.0.0" and state["http_port"] == port and state["udp_port"] == status.udp_port,
              "daemon binds HTTP/UDP on 0.0.0.0 with state-file ports")
        code, _, body = http(port, "GET", "/health")
        health = json_body(body, "utf-8")
        check(code == 200 and health["pid"] == status.pid and health["instance_id"] == status.instance_id,
              "GET /health reports the live singleton pid/instance")
        check(health.get("version") == "1.4.0", "daemon /health reports version 1.4.0")

        # -- IPC auth / health ------------------------------------------
        code, headers, body = http(port, "POST", "/shutdown", payload={}, timeout=5)
        check(code == 401, "unauthenticated /shutdown is rejected with 401")
        code, headers, body = http(port, "POST", "/shutdown", payload={}, secret="0" * 64, timeout=5)
        check(code == 401, "wrong IPC secret is rejected with 401")
        code, headers, body = http(port, "GET", "/ipc/status", secret=secret, timeout=5)
        check(code == 200 and json_body(body, "utf-8")["ok"], "correct IPC secret reaches /ipc/status")
        check(manager.status().running, "IPC auth failures did not stop the daemon")

        # -- pairing -----------------------------------------------------
        code, headers, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
        issued = json_body(body, "utf-8")
        check(code == 200 and len(issued["code"]) == 6, "IPC issues a six-digit pairing code")
        pairing_code = issued["code"]

        code, headers, body = http(
            port, "POST", "/pair",
            payload={"code": pairing_code, "name": "测试客户端98", "os": "Win98SE", "proto": 1,
                     "caps": ["chat", "fs.list", "fs.push"]},
            encoding="gbk",
        )
        check(code == 200, "valid pairing code pairs with HTTP 200")
        check(headers.get("content-type", "").endswith("charset=gbk"), "pair response is GBK encoded")
        paired = json_body(body, "gbk")
        token = paired["device_token"]
        device_id = paired["device"]["device_id"]
        check(len(bytes.fromhex(token)) == 32, "pair returns a 32-byte token")
        check(paired["device"]["name"] == "测试客户端98", "GBK device name round-trips correctly")

        security_text = Path(root, "security.json").read_text(encoding="utf-8")
        check(token not in security_text, "token plaintext is absent from security.json")
        check(hashlib.sha256(token.encode("ascii")).hexdigest() in security_text,
              "SHA-256 token hash is present in security.json")
        audit_text = Path(root, "audit.log").read_text(encoding="utf-8")
        check(token not in audit_text and pairing_code not in audit_text,
              "audit.log contains neither the token nor the pairing code")
        state_text = Path(root, "daemon.json").read_text(encoding="utf-8")
        check(secret not in state_text, "daemon state file does not contain the IPC secret")
        daemon_log = manager.tail_log(20000)
        check(token not in daemon_log, "daemon log contains no plaintext device token")

        code, headers, body = http(
            port, "POST", "/register",
            payload={"os": "Win98SE", "proto": 1, "caps": ["chat", "fs.list", "fs.push"]},
            token=token,
        )
        check(code == 200 and "server_caps" in json_body(body, "gbk"), "/register updates OS/PROTO/CAPS")

        code, headers, body = http(port, "POST", "/heartbeat", payload={}, token=token)
        beat = json_body(body, "gbk")
        check(code == 200 and beat["device_id"] == device_id and "tasks" in beat,
              "/heartbeat authenticates and reports task counters")

        code, headers, body = http(port, "GET", "/")
        check(code == 200 and "DSH-98" in body.decode("gbk") and device_id in body.decode("gbk"),
              "/ HTML status page is GBK and lists the paired device")

        # Reject a Win98 client claiming an XP-only capability without burning the code.
        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
        code2 = json_body(body, "utf-8")["code"]
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": code2, "name": "bad98", "os": "Win98", "proto": 1, "caps": ["process.list"]},
        )
        check(code == 400, "Win98 capability escalation is rejected")
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": code2, "name": "good98", "os": "Win98", "proto": 1, "caps": ["chat"]},
        )
        check(code == 200, "valid retry with the same code succeeds after a metadata rejection")
        second_token = json_body(body, "gbk")["device_token"]

        # XP device + revoke + re-pair path.
        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
        xp_code = json_body(body, "utf-8")["code"]
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": xp_code, "name": "xp-client", "os": "Windows XP", "proto": 1,
                     "caps": ["chat", "screen.capture", "process.list"]},
        )
        check(code == 200, "XP pairs with screen.capture/process.list")
        xp = json_body(body, "gbk")
        xp_token = xp["device_token"]
        xp_id = xp["device"]["device_id"]
        code, _, _ = http(port, "POST", f"/ipc/devices/{xp_id}/revoke", payload={}, secret=secret, encoding="utf-8")
        check(code == 200, "IPC revokes the XP device")
        code, _, _ = http(port, "POST", "/poll", payload={}, token=xp_token)
        check(code == 401, "revoked token is rejected on /poll")

        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
        xp_code2 = json_body(body, "utf-8")["code"]
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": xp_code2, "name": "xp-client-2", "os": "Windows XP", "proto": 1, "caps": ["chat"]},
        )
        check(code == 200, "re-pairing after revoke succeeds")
        check(json_body(body, "gbk")["device_token"] != xp_token, "re-pairing issues a new token")

        # -- task state machine ------------------------------------------
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat",
                                      "payload": {"text": "任务😀"}, "ttl": 300},
                             secret=secret, encoding="utf-8")
        task = json_body(body, "utf-8")["task"]
        task_id = task["task_id"]
        check(task["status"] == "QUEUED", "new task starts QUEUED")

        code, _, body = http(port, "POST", "/poll", payload={}, token=token)
        poll1 = json_body(body, "gbk")
        check(code == 200 and len(poll1["tasks"]) == 1, "first poll delivers one task")
        delivered = poll1["tasks"][0]
        check(delivered["status"] == "DELIVERED" and delivered["delivery_count"] == 1,
              "QUEUED -> DELIVERED on first poll")
        check("😀" not in json.dumps(poll1, ensure_ascii=False) and "任务?" in delivered["payload"]["text"],
              "task text sent to the Win98 client is GBK with replacement, not UTF-8 emoji")

        code, _, body = http(port, "POST", "/poll", payload={}, token=token)
        check(len(json_body(body, "gbk")["tasks"]) == 0, "immediate second poll does not duplicate delivery")
        time.sleep(1.2)
        code, _, body = http(port, "POST", "/poll", payload={}, token=token)
        poll2 = json_body(body, "gbk")["tasks"]
        check(len(poll2) == 1 and poll2[0]["task_id"] == task_id and poll2[0]["delivery_count"] == 2,
              "offline/lost-poll redelivery repeats the same task id, delivery_count=2")

        code, _, body = http(port, "POST", "/ack", payload={"task_id": task_id}, token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "ACKED", "DELIVERED -> ACKED")
        code, _, body = http(port, "POST", "/ack", payload={"task_id": task_id}, token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "ACKED", "duplicate ACK is idempotent")

        code, _, body = http(port, "POST", "/result", payload={"task_id": task_id, "status": "running"}, token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "RUNNING", "ACKED -> RUNNING")
        code, _, body = http(port, "POST", "/result",
                             payload={"task_id": task_id, "status": "completed", "result": {"text": "完成"}},
                             token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "COMPLETED", "RUNNING -> COMPLETED")
        code, _, body = http(port, "POST", "/result",
                             payload={"task_id": task_id, "status": "completed", "result": {"text": "again"}},
                             token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["result"]["text"] == "完成",
              "duplicate COMPLETED result is idempotent and keeps the first result")

        # Invalid transition.
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "invalid"}},
                             secret=secret, encoding="utf-8")
        invalid_id = json_body(body, "utf-8")["task"]["task_id"]
        code, _, _ = http(port, "POST", "/result",
                          payload={"task_id": invalid_id, "status": "completed", "result": {}}, token=token)
        check(code == 409, "COMPLETED before ACK/RUNNING is rejected with 409")

        # FAILED path.
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "fail me"}},
                             secret=secret, encoding="utf-8")
        fail_id = json_body(body, "utf-8")["task"]["task_id"]
        http(port, "POST", "/poll", payload={}, token=token)
        http(port, "POST", "/ack", payload={"task_id": fail_id}, token=token)
        http(port, "POST", "/result", payload={"task_id": fail_id, "status": "running"}, token=token)
        code, _, body = http(port, "POST", "/result",
                             payload={"task_id": fail_id, "status": "failed", "error": "boom"}, token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "FAILED", "RUNNING -> FAILED")

        # CANCEL_REQUESTED -> CANCELLED.
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "cancel me"}},
                             secret=secret, encoding="utf-8")
        cancel_id = json_body(body, "utf-8")["task"]["task_id"]
        http(port, "POST", "/poll", payload={}, token=token)
        http(port, "POST", "/ack", payload={"task_id": cancel_id}, token=token)
        code, _, body = http(port, "POST", f"/ipc/tasks/{cancel_id}/cancel", payload={}, secret=secret, encoding="utf-8")
        check(code == 200 and json_body(body, "utf-8")["task"]["status"] == "CANCEL_REQUESTED",
              "host cancel enters CANCEL_REQUESTED")
        code, _, body = http(port, "POST", "/poll", payload={}, token=token)
        cancels = [t for t in json_body(body, "gbk")["tasks"] if t["task_id"] == cancel_id]
        check(bool(cancels) and cancels[0]["cancel_requested"], "poll exposes the cancel request")
        code, _, body = http(port, "POST", "/result",
                             payload={"task_id": cancel_id, "status": "cancelled", "error": "client stopped"},
                             token=token)
        check(code == 200 and json_body(body, "gbk")["task"]["status"] == "CANCELLED",
              "CANCEL_REQUESTED -> CANCELLED")

        # Expiry path.
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "expire"},
                                      "ttl": 0.2},
                             secret=secret, encoding="utf-8")
        expire_id = json_body(body, "utf-8")["task"]["task_id"]
        time.sleep(1.0)
        code, _, body = http(port, "GET", f"/ipc/tasks/{expire_id}", secret=secret, encoding="utf-8")
        check(code == 200 and json_body(body, "utf-8")["task"]["status"] == "EXPIRED",
              "non-terminal task expires after TTL -> EXPIRED")

        # Deduplication by task_id and idempotency key.
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "dedupe"},
                                      "task_id": "task-dedupe-fixed"},
                             secret=secret, encoding="utf-8")
        first = json_body(body, "utf-8")["task"]["task_id"]
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "dedupe"},
                                      "task_id": "task-dedupe-fixed"},
                             secret=secret, encoding="utf-8")
        check(json_body(body, "utf-8")["task"]["task_id"] == first, "duplicate task_id is deduplicated")
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "idem"},
                                      "task_id": "task-idem-a", "idempotency_key": "idem-fixed"},
                             secret=secret, encoding="utf-8")
        idem_a = json_body(body, "utf-8")["task"]["task_id"]
        code, _, body = http(port, "POST", "/ipc/tasks",
                             payload={"device_id": device_id, "kind": "chat", "payload": {"text": "idem"},
                                      "task_id": "task-idem-b", "idempotency_key": "idem-fixed"},
                             secret=secret, encoding="utf-8")
        check(json_body(body, "utf-8")["task"]["task_id"] == idem_a, "idempotency_key deduplicates different task ids")

        # -- chat / GBK emoji boundary -----------------------------------
        code, headers, body = http(port, "POST", "/chat", payload={"text": "你好 世界"}, token=token)
        chat = json_body(body, "gbk")
        check(code == 200 and "你好 世界" in chat["reply"], "GBK chat request/response round-trip")
        check(headers.get("content-type", "").endswith("charset=gbk"), "chat response is GBK")

        # JSON \u escapes carry an emoji into the server; the GBK response must
        # replace it rather than raising UnicodeEncodeError.
        code, headers, body = http(port, "POST", "/chat", payload={"text": "你好 😀"}, token=token,
                                   ensure_ascii=True)
        chat2 = json_body(body, "gbk")
        check(code == 200, "chat with an emoji in the server-side reply does not crash")
        check("😀" not in chat2["reply"] and "?" in chat2["reply"] and "你好" in chat2["reply"],
              "emoji is replaced by '?' in the GBK response")
        check(len(body) == int(headers["content-length"]), "GBK response Content-Length matches bytes")

        # -- HTTP/1.0 contract -------------------------------------------
        raw = raw_http(port, b"GET /ping HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        head, _, payload = raw.partition(b"\r\n\r\n")
        head_text = head.decode("latin-1")
        check(head_text.startswith("HTTP/1.0 200"), "response status line is HTTP/1.0")
        check("connection: close" in head_text.lower(), "response sets Connection: close")
        check("content-length:" in head_text.lower(), "response sets an explicit Content-Length")
        check("transfer-encoding" not in head_text.lower(), "response never uses Transfer-Encoding")
        check(json_body(payload, "gbk")["status"] == "ok", "raw HTTP/1.0 /ping body parses")

        chunked = (
            b"POST /pair HTTP/1.0\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: application/json; charset=gbk\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
            b"5\r\n{}\r\n0\r\n\r\n"
        )
        raw = raw_http(port, chunked)
        check(raw.startswith(b"HTTP/1.0 400"), "chunked request body is rejected (HTTP/1.0 only)")

        # -- UDP discovery ------------------------------------------------
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.settimeout(3.0)
        try:
            udp.sendto(b"DISCOVER_DSH98_HOST", ("127.0.0.1", status.udp_port))
            reply, _addr = udp.recvfrom(256)
        finally:
            udp.close()
        check(reply == f"DSH98_HOST|127.0.0.1:{port}".encode("ascii"),
              "UDP discovery replies DSH98_HOST|<selected IP>:<http port>")

        # -- /dl share, hashes, traversal --------------------------------
        share = Path(root, "share")
        (share / "readme.txt").write_bytes(b"hello DSH-98\n")
        (share / "中文.txt").write_bytes("中文内容\n".encode("gbk"))
        code, headers, body = http(port, "GET", "/dl")
        check(code == 200 and "readme.txt" in body.decode("gbk"), "/dl HTML listing is GBK and lists files")
        code, headers, body = http(port, "GET", "/dl/readme.txt")
        check(code == 200 and body == b"hello DSH-98\n", "/dl file download returns exact bytes")
        check(headers.get("x-content-sha256") == hashlib.sha256(body).hexdigest(),
              "/dl provides X-Content-SHA256")
        check(headers.get("x-content-crc32") == f"{zlib.crc32(body) & 0xFFFFFFFF:08x}",
              "/dl provides X-Content-CRC32")
        code, _, body = http(port, "GET", "/dl/%E4%B8%AD%E6%96%87.txt")
        check(code == 200 and body == "中文内容\n".encode("gbk"), "percent-encoded non-ASCII share name downloads")

        # -- v1.3.0 ranged /dl with per-chunk CRC metadata -----------------
        full = b"hello DSH-98\n"
        chunk = full[6:11]
        code, headers, body = http(port, "GET", "/dl/readme.txt?offset=6&len=5")
        check(code == 200 and body == chunk, "/dl honours offset/len range queries")
        check(headers.get("x-chunk-crc32") == f"{zlib.crc32(chunk) & 0xFFFFFFFF:08x}",
              "ranged /dl advertises X-Chunk-CRC32 for the returned slice")
        check(headers.get("x-chunk-offset") == "6" and headers.get("x-chunk-length") == "5",
              "ranged /dl reports its offset and length")
        check(headers.get("x-content-size") == str(len(full)),
              "ranged /dl still reports the full file size")
        check(headers.get("x-content-sha256") == hashlib.sha256(full).hexdigest(),
              "ranged /dl carries the whole-file SHA-256")
        code, _, _ = http(port, "GET", "/dl/readme.txt?offset=999&len=1")
        check(code == 416, "an out-of-range /dl offset is rejected with 416")

        # -- v1.3.0 folder push: daemon zips with ZIP_DEFLATED ------------
        source_dir = Path(root, "zip-src")
        source_dir.mkdir()
        (source_dir / "a.txt").write_text("alpha", encoding="utf-8")
        (source_dir / "b.txt").write_text("beta", encoding="utf-8")
        code, _, body = http(
            port, "POST", "/ipc/zipdir",
            payload={"local_path": str(source_dir), "name": "bundle.zip", "overwrite": True},
            secret=secret, encoding="utf-8",
        )
        zipped = json_body(body, "utf-8")
        check(code == 200 and zipped.get("ok") and zipped.get("zipped") is True,
              "POST /ipc/zipdir packages a folder transparently")
        check(zipped.get("entries") == 2 and zipped.get("name") == "bundle.zip",
              "the folder zip reports its entry count and name")
        zip_path = share / "bundle.zip"
        check(zip_path.is_file() and zip_path.stat().st_size == zipped.get("size"),
              "the folder zip landed in the daemon share")
        with zipfile.ZipFile(zip_path) as archive:
            names = sorted(archive.namelist())
            check(names == ["a.txt", "b.txt"] and archive.read("a.txt") == b"alpha",
                  "the folder zip contains the expected relative entries")
        code, _, _ = http(
            port, "POST", "/ipc/zipdir",
            payload={"local_path": str(share), "name": "self.zip", "overwrite": True},
            secret=secret, encoding="utf-8",
        )
        check(code == 400, "zipping the share directory into itself is rejected")

        traversal = raw_http(port, b"GET /dl/%2e%2e%2fsecurity.json HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        check(traversal.startswith(b"HTTP/1.0 400"), " /dl path traversal is rejected with 400")
        absolute = raw_http(port, b"GET /dl/C:%5CWindows%5Cwin.ini HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        check(absolute.startswith(b"HTTP/1.0 400"), " /dl absolute Windows path is rejected")

        # -- v1.3.0 M7: explicit share cleanup endpoint -------------------
        code, _, body = http(port, "POST", "/ipc/share/delete",
                             payload={"name": "bundle.zip"}, secret=secret, encoding="utf-8")
        deleted = json_body(body, "utf-8")
        check(code == 200 and deleted.get("removed") is True and not zip_path.exists(),
              "POST /ipc/share/delete removes a staged file (zip cleanup path)")

        # -- v1.3.0 M2: task size is derived from the staged file ----------
        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={},
                             secret=secret, encoding="utf-8")
        size_code = json_body(body, "utf-8")["code"]
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": size_code, "name": "size-dev", "os": "Win98SE", "proto": 1,
                     "caps": ["file.download"]},
            encoding="gbk",
        )
        size_device = json_body(body, "gbk")["device"]["device_id"]
        big_share = share / "too-big.bin"
        big_share.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        code, _, body = http(
            port, "POST", "/ipc/tasks",
            payload={"device_id": size_device, "kind": "file.download",
                     "payload": {"name": "too-big.bin", "path": "inbox/too-big.bin"}},
            secret=secret, encoding="utf-8",
        )
        oversized = json_body(body, "utf-8")
        check(code == 400 and oversized.get("error") == "SIZE_INVALID",
              "a win9x download without payload.size is rejected from the real share size")
        small_share = share / "auto-size.bin"
        small_share.write_bytes(b"abc")
        code, _, body = http(
            port, "POST", "/ipc/tasks",
            payload={"device_id": size_device, "kind": "file.download",
                     "payload": {"name": "auto-size.bin", "path": "inbox/auto-size.bin"}},
            secret=secret, encoding="utf-8",
        )
        auto_task = json_body(body, "utf-8").get("task") or {}
        check(code == 200 and auto_task.get("payload", {}).get("size") == 3,
              "a missing payload.size is filled from the staged byte count")
        if auto_task.get("task_id"):
            http(port, "POST", f"/ipc/tasks/{auto_task['task_id']}/cancel",
                 payload={}, secret=secret, encoding="utf-8")
        big_share.unlink(missing_ok=True)
        small_share.unlink(missing_ok=True)

        # -- pairing rate limit (last: blocks pairing from 127.0.0.1) -----
        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
        limit_code = json_body(body, "utf-8")["code"]
        wrong = "000000" if limit_code != "000000" else "111111"

        def raw_pair_status(pair_code: str) -> int:
            body = json.dumps({"code": pair_code, "name": "wrong", "os": "Win98", "proto": 1, "caps": []},
                              ensure_ascii=True).encode("gbk")
            request = (
                b"POST /pair HTTP/1.0\r\nHost: 127.0.0.1\r\n"
                b"Content-Type: application/json; charset=gbk\r\n"
                b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n"
                b"Connection: close\r\n\r\n" + body
            )
            response = raw_http(port, request)
            return int(response.split(b" ", 2)[1])

        for index in range(5):
            pair_status = raw_pair_status(wrong)
            check(pair_status == 401, f"wrong pairing attempt {index + 1} is rejected")
        pair_status = raw_pair_status(limit_code)
        check(pair_status == 429, "sixth pairing attempt within a minute is rate limited")
        code, headers, _ = http(port, "POST", "/pair",
                                payload={"code": limit_code, "name": "limited", "os": "Win98", "proto": 1, "caps": []})
        check(code == 429 and "retry-after" in headers, "rate-limit response includes Retry-After")

        # -- graceful stop -----------------------------------------------
        check(manager.stop() is True, "manager stops the daemon through authenticated /shutdown")
        check(wait_until(lambda: not core_pid_alive(status.pid), timeout=5.0), "daemon pid exits gracefully")
        check(not manager.status().running, "no daemon state remains after graceful shutdown")
        daemon_started = False
    finally:
        if daemon_started:
            try:
                manager.stop()
            except Exception as exc:
                print(f"  cleanup: stop failed: {exc}")
                print(manager.tail_log(6000))
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


def core_pid_alive(pid: Optional[int]) -> bool:
    from dsh98_plugin.core.daemon import pid_alive
    return bool(pid) and pid_alive(pid)


# ---------------------------------------------------------------------------
# v1.2.0: conversation session engine
# ---------------------------------------------------------------------------
class FakeNativeBridge:
    """Loopback HTTP bridge that records every daemon /chat request."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *_args: Any) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802 - stdlib
                if self.path != "/chat":
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                payload = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
                outer.records.append(payload)
                text = str(payload.get("text", ""))
                tools = ["retro_status", "retro_exec"] if "工具" in text else []
                reply_text = f"BRIDGE-{len(outer.records)}: {text}"
                if "表情" in text:
                    reply_text += " 😀"
                body = json.dumps({
                    "ok": True,
                    "reply": reply_text,
                    "provider": "fake",
                    "model": "fake",
                    "tools": tools,
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> "FakeNativeBridge":
        self.thread.start()
        return self

    def port(self) -> int:
        return int(self.server.server_address[1])

    def close(self) -> None:
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass


def pair_test_device(port: int, secret: str, name: str) -> tuple[str, str]:
    code, _, body = http(port, "POST", "/ipc/pairing/new", payload={}, secret=secret, encoding="utf-8")
    pairing_code = json_body(body, "utf-8")["code"]
    code, _, body = http(
        port, "POST", "/pair",
        payload={"code": pairing_code, "name": name, "os": "Windows 98", "proto": 1,
                 "caps": ["chat", "sys.info"]},
    )
    paired = json_body(body, "gbk")
    return paired["device_token"], paired["device"]["device_id"]


def post_chat(port: int, token: str, text: str,
              snapshot: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"text": text}
    if snapshot is not None:
        payload["device_snapshot"] = snapshot
    code, headers, body = http(port, "POST", "/chat", payload=payload, token=token)
    if code != 200:
        raise AssertionError(f"chat failed with HTTP {code}: {body[:300]!r}")
    return json_body(body, "gbk")


def test_sessions_unit() -> None:
    section("v1.2.0 session engine unit tests")
    from dsh98_plugin.core.daemon import (
        SessionError,
        SessionStore,
        encode_gbk_segments,
        session_title_from_text,
        valid_session_id,
    )

    root = Path(tempfile.mkdtemp(prefix="dsh98-sess-unit-"))
    try:
        check(valid_session_id("sess-abcd") and valid_session_id("sess-A_1-2345678901234567890123456789012345678901234"),
              "valid sess- ids are accepted (4..48 safe characters)")
        for bad in ("sess-abc", "sess-../../security", "sess-a b", "sess-" + "a" * 49,
                    "task-abcdef", "sess-abcd/../x", "", None):
            check(not valid_session_id(bad), f"invalid session id is rejected: {bad!r}")
        check(session_title_from_text("第一句话。第二句") == "第一句话",
              "title takes the first sentence")
        check(session_title_from_text("  第一行\n\n\t第二行  ") == "第一行 第二行",
              "title folds consecutive newlines/tabs into one space before trimming")
        folded = session_title_from_text("甲" * 10 + "\n\n\t" + "乙" * 30)
        check(len(folded) == 24 and folded.startswith("甲" * 10 + " "),
              "title folding happens before the 24-character cut")
        check(len(session_title_from_text("甲" * 40)) == 24,
              "title is truncated to 24 characters")
        check(session_title_from_text("  \r\n  ") == "新对话", "empty text gets the default title")

        store = SessionStore(root / "engine")
        session = store.create("dev-a", title="新对话")
        session_id = session["session_id"]
        check(bool(valid_session_id(session_id)), "created session id matches the strict pattern")
        check((root / "engine" / "index.json").is_file()
              and (root / "engine" / f"{session_id}.json").is_file(),
              "index.json and <session_id>.json are persisted atomically")

        for turn in range(1, 13):
            store.append_turn("dev-a", session_id, f"u{turn}", f"a{turn}",
                              tools=["retro_status"] if turn == 1 else [])
        history = store.history(session_id, device_id="dev-a")
        check(len(history) == 20, "history keeps exactly the newest 10 turns / 20 messages")
        check(history[0] == {"role": "user", "text": "u3"} and history[-1] == {"role": "assistant", "text": "a12"},
              "history is chronological and starts at the 10th-newest turn")
        check([item["role"] for item in history] == ["user", "assistant"] * 10,
              "history starts with user and strictly alternates in complete pairs")
        check(all(set(item) == {"role", "text"} for item in history),
              "history items carry only role/text (no snapshots, no metadata)")
        detail = store.get(session_id)
        check(int(detail["turn_count"]) == 12, "turn_count tracks completed turns")
        check(detail["messages"][1]["tools"] == ["retro_status"],
              "tool names are stored with the assistant message")

        chars_root = root / "chars"
        chars = SessionStore(chars_root)
        chars_session = chars.create("dev-b")
        for index in range(20):
            chars.append_turn("dev-b", chars_session["session_id"], "甲" * 1000, "乙" * 1000)
        clipped = chars.history(chars_session["session_id"])
        check(sum(len(item["text"]) for item in clipped) <= 16000,
              "history respects the 16,000-character budget")
        check(len(clipped) == 16,
              "the 16k budget removes whole pairs (8 pairs / 16 messages)")
        check([item["role"] for item in clipped] == ["user", "assistant"] * 8,
              "the character-limited history still starts with user and alternates")

        # Corrupt active session JSON -> safe downgrade to a fresh session.
        corrupt_root = root / "corrupt"
        corrupt = SessionStore(corrupt_root)
        corrupt_session = corrupt.create("dev-x", title="可恢复")
        corrupt_path = corrupt_root / f"{corrupt_session['session_id']}.json"
        corrupt_path.write_bytes(b"\xff\xfe\x00{not json")
        recovered = corrupt.ensure_active("dev-x", first_text="恢复对话")
        check(recovered["session_id"] != corrupt_session["session_id"],
              "a corrupt active session file falls back to a new session")
        check((corrupt_root / f"{recovered['session_id']}.json").is_file(),
              "the replacement session file is valid and persisted")
        check(corrupt.history(recovered["session_id"]) == [],
              "the replacement session starts with empty history")
        check(corrupt_path.is_file(),
              "the corrupt file is left on disk for forensics and never reopened")

        # Deleting the active session clears the device binding; ensure_active
        # creates a new one on the next chat.
        delete_root = root / "delete"
        delete_store = SessionStore(delete_root)
        deleted = delete_store.create("dev-del")
        check(delete_store.delete(deleted["session_id"]) is True,
              "the active session can be deleted")
        replacement = delete_store.ensure_active("dev-del", first_text="删除后继续")
        check(replacement["session_id"] != deleted["session_id"],
              "ensure_active rebuilds a deleted active session")

        # Concurrent append/read under the RLock must not corrupt the file.
        concurrent_root = root / "concurrent"
        concurrent = SessionStore(concurrent_root)
        concurrent_session = concurrent.create("dev-c")
        errors: list[BaseException] = []

        def append_worker(prefix: str) -> None:
            try:
                for index in range(5):
                    concurrent.append_turn("dev-c", concurrent_session["session_id"],
                                           f"{prefix}u{index}", f"{prefix}a{index}")
                    concurrent.history(concurrent_session["session_id"])
            except BaseException as exc:  # noqa: BLE001 - collected for the assertion
                errors.append(exc)

        workers = [threading.Thread(target=append_worker, args=(name,))
                   for name in ("x", "y", "z")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=20)
        check(not errors, f"concurrent session reads/writes raise no exception ({errors[:1]})")
        check(int(concurrent.get(concurrent_session["session_id"])["turn_count"]) == 15,
              "all concurrent turns are persisted exactly once")
        check(isinstance(concurrent._lock, type(threading.RLock())),
              "SessionStore uses a threading.RLock for read/write/index switches")

        titled = chars.create("dev-c")
        chars.append_turn("dev-c", titled["session_id"], "首句标题。后面还有", "reply")
        check(chars.get(titled["session_id"])["title"] == "首句标题",
              "the first turn sets the title when it is still the default")

        old = chars.ensure_active("dev-a")
        fresh = chars.create("dev-a")
        check(chars.get(fresh["session_id"])["archived"] is False
              and chars.get(old["session_id"])["archived"] is True,
              "creating a new session archives the previous active one")
        try:
            chars.activate("dev-b", fresh["session_id"])
        except SessionError as exc:
            check(exc.code == "SESSION_NOT_OWNED" and exc.http_status == 403,
                  "a session cannot be activated for a different device")
        else:
            raise AssertionError("cross-device activation was accepted")
        try:
            chars.get("sess-../../security")
        except SessionError as exc:
            check(exc.code == "SESSION_ID_INVALID", "path traversal is rejected before any file access")
        else:
            raise AssertionError("path traversal session id was accepted")

        text = store.transcript(session_id)
        check("\n" not in text.replace("\r\n", ""), "transcript normalises every line ending to CRLF")
        check("会话 ID：" in text and "工具调用：retro_status" in text,
              "transcript includes the session header and tool summary")

        payload = "甲" * 5000 + "\r\n" + "乙" * 5000
        segments = encode_gbk_segments(payload)
        check(b"".join(segments).decode("gbk", "strict") == payload,
              "GBK segmentation round-trips the payload exactly")
        check(all(not segment.endswith(b"\r") for segment in segments),
              "GBK segmentation never splits a CRLF pair")
        complete = True
        for segment in segments:
            try:
                segment.decode("gbk", "strict")
            except UnicodeDecodeError:
                complete = False
        check(complete, "every GBK segment decodes on a character boundary")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_sessions_integration() -> None:
    section("v1.2.0 multi-turn sessions over device HTTP and loopback IPC")
    from dsh98_plugin.core.daemon import valid_session_id

    root = tempfile.mkdtemp(prefix="dsh98-sess-int-")
    bridge = FakeNativeBridge().start()
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "native", "--redeliver-after", "0.5"],
        start_timeout=25,
    )
    running = False
    try:
        status = manager.ensure_running()
        running = True
        port = status.http_port
        secret = manager.ipc_secret()
        Path(root, "dsh_bridge.json").write_text(json.dumps({
            "version": 1,
            "url": f"http://127.0.0.1:{bridge.port()}/chat",
            "token": "test-bridge-token",
            "pid": 0,
            "backend": "dsh-native",
        }), encoding="utf-8")

        token_a, device_a = pair_test_device(port, secret, "SESS-A")
        token_b, device_b = pair_test_device(port, secret, "SESS-B")
        check(device_a != device_b, "two devices can be paired for isolation checks")

        # -- first chat auto-creates the active session -------------------
        snapshot_one = {"os": "Windows 98", "memory_total_bytes": 535719936}
        first = post_chat(port, token_a, "服务器状态 第一句。第二句", snapshot_one)
        session_a = first["session_id"]
        check(bool(valid_session_id(session_a)), "first /chat returns a valid session_id")
        check(first["title"] == "服务器状态 第一句", "the session title is cut from the first sentence")
        check(first["turn_count"] == 1, "the first reply reports turn_count=1")
        check(len(bridge.records) == 1 and bridge.records[0].get("device_id") == device_a,
              "the bridge received the current device_id")
        check(bridge.records[0].get("device_snapshot") == snapshot_one,
              "the newest request carries the device snapshot")
        check(not bridge.records[0].get("history"), "the first request has no history")

        # -- second turn passes history ----------------------------------
        snapshot_two = {"os": "Windows 98", "echo": 2}
        second = post_chat(port, token_a, "第二轮问题", snapshot_two)
        check(second["session_id"] == session_a, "the active session is reused for follow-up chat")
        request_two = bridge.records[1]
        history_two = request_two.get("history") or []
        check(len(history_two) == 2, "the second request gets the previous user/assistant pair")
        check(history_two[0]["role"] == "user" and "服务器状态" in history_two[0]["text"],
              "history preserves the previous user text")
        check(history_two[1]["role"] == "assistant" and history_two[1]["text"].startswith("BRIDGE-1:"),
              "history preserves the previous assistant reply")
        check(all(set(item) == {"role", "text"} for item in history_two),
              "history never contains an old device_snapshot")
        check(request_two.get("device_snapshot") == snapshot_two,
              "only the newest request carries its own snapshot")

        # -- sliding window: 10 turns / 20 messages ----------------------
        for index in range(1, 13):
            post_chat(port, token_a, f"u{index}", {"os": "Windows 98", "echo": index})
        request_last = bridge.records[-1]
        history_last = request_last.get("history") or []
        check(len(history_last) == 20,
              "after 13 turns the bridge receives exactly the newest 20 messages")
        check(history_last[0]["role"] == "user" and history_last[0]["text"] == "u2",
              "the oldest remaining history message is the 10th-newest user turn")
        check([item["role"] for item in history_last] == ["user", "assistant"] * 10,
              "the pair-clipped history starts with user and strictly alternates")
        check(all("device_snapshot" not in item for item in history_last),
              "no historical message carries a snapshot")

        # -- tools summary persisted -------------------------------------
        tool_turn = post_chat(port, token_a, "请用工具检查设备 表情", {"os": "Windows 98"})
        code, _, body = http(port, "GET", f"/ipc/sessions/{session_a}", secret=secret, encoding="utf-8")
        detail = json_body(body, "utf-8")["session"]
        assistant = [item for item in detail["messages"] if item["role"] == "assistant"]
        check(assistant[-1]["tools"] == ["retro_status", "retro_exec"],
              "the daemon persists the tool-name summary returned by the bridge")
        check(tool_turn["tool_calls"] == ["retro_status", "retro_exec"],
              "the /chat response reports the tool summary")
        check(int(detail["turn_count"]) == 15, "all 15 turns are persisted")

        # -- new conversation archives the old one -----------------------
        code, _, body = http(port, "POST", "/chat/new", payload={}, token=token_a)
        created = json_body(body, "gbk")
        session_new = created["session_id"]
        check(code == 200 and created["ok"] is True and valid_session_id(session_new),
              "POST /chat/new creates a fresh session")
        check(session_new != session_a and created["title"] == "新对话",
              "the new session has its own id and default title")
        check("已开启新对话" in created["message"], "the new-chat response carries a GBK prompt")

        code, headers, body = http(port, "GET", "/chat/sessions", token=token_a)
        listed = json_body(body, "gbk")
        check(code == 200 and headers.get("content-type", "").endswith("charset=gbk"),
              "GET /chat/sessions answers GBK JSON")
        rows = {row["session_id"]: row for row in listed["sessions"]}
        check(session_new in rows and session_a in rows, "both sessions are listed")
        check(rows[session_new]["is_active"] is True and rows[session_a]["is_active"] is False,
              "only the newest session is marked active")
        check(rows[session_a]["archived"] is True, "the previous active session is marked archived")
        check(all({"session_id", "title", "updated_at", "turn_count", "is_active"} <= set(row)
                  for row in listed["sessions"]),
              "session list rows expose id/title/updated_at/turn_count/is_active")

        # -- activate an archived session and continue it ----------------
        code, _, body = http(port, "POST", f"/chat/sessions/{session_a}/activate", payload={}, token=token_a)
        activated = json_body(body, "gbk")
        check(code == 200 and activated["session_id"] == session_a
              and activated["turn_count"] == 15 and "已切换会话" in activated["message"],
              "POST /chat/sessions/<id>/activate re-activates the archived session")
        continued = post_chat(port, token_a, "继续旧话题", {"os": "Windows 98"})
        check(continued["session_id"] == session_a and continued["turn_count"] == 16,
              "chat continues the re-activated session")
        check(len(bridge.records[-1].get("history") or []) == 20,
              "the continued session still supplies a bounded history")
        continued_history = bridge.records[-1].get("history") or []
        check([item["role"] for item in continued_history] == ["user", "assistant"] * 10,
              "the continued-session history also starts with user and alternates")

        # -- transcript: GBK plain text, CRLF, tool summary --------------
        code, headers, body = http(port, "GET", f"/chat/sessions/{session_a}", token=token_a)
        check(code == 200, "GET /chat/sessions/<id> returns 200")
        check(headers.get("content-type", "").startswith("text/plain")
              and "charset=gbk" in headers.get("content-type", ""),
              "the transcript is served as GBK plain text")
        check(headers.get("connection", "").lower() == "close"
              and int(headers.get("content-length", "-1")) == len(body),
              "the transcript response is HTTP/1.0 with an explicit Content-Length")
        transcript = body.decode("gbk", "strict")
        check("\n" not in transcript.replace("\r\n", ""),
              "the transcript contains no bare LF/CR")
        check("===== DSH-98 对话记录 =====" in transcript and "会话 ID：" + session_a in transcript,
              "the transcript starts with the session header")
        check("我" in transcript and "DSH" in transcript and "BRIDGE-1:" in transcript,
              "the transcript contains user and model turns")
        check("工具调用：retro_status, retro_exec" in transcript,
              "the transcript records the tool-call summary")
        check("😀" not in transcript and "?" in transcript,
              "unencodable characters become '?' instead of breaking the GBK response")

        # -- strict id validation and ownership --------------------------
        for bad_path in (f"/chat/sessions/..%2Findex.json", "/chat/sessions/sess-abc",
                         "/chat/sessions/sess-..%2F..%2Fsecurity"):
            code, _, _ = http(port, "GET", bad_path, token=token_a)
            check(code == 400, f"illegal session path is rejected with 400: {bad_path}")
        code, _, _ = http(port, "GET", f"/chat/sessions/{session_a}", token=token_b)
        check(code == 403, "another device cannot read the session transcript")
        code, _, _ = http(port, "POST", f"/chat/sessions/{session_a}/activate", payload={}, token=token_b)
        check(code == 403, "another device cannot activate the session")
        code, _, body = http(port, "GET", "/chat/sessions", token=token_b)
        rows_b = json_body(body, "gbk")["sessions"]
        check(all(row["session_id"] != session_a for row in rows_b),
              "device B's session list never leaks device A's sessions")

        # -- loopback IPC session management -----------------------------
        code, _, body = http(port, "GET", f"/ipc/sessions?device_id={device_a}", secret=secret, encoding="utf-8")
        ipc_list = json_body(body, "utf-8")
        check(code == 200 and ipc_list["ok"] is True
              and {row["session_id"] for row in ipc_list["sessions"]} >= {session_a, session_new},
              "GET /ipc/sessions lists sessions filtered by device_id")
        code, _, body = http(port, "GET", f"/ipc/sessions/{session_a}", secret=secret, encoding="utf-8")
        ipc_detail = json_body(body, "utf-8")
        check(code == 200 and ipc_detail["text"].startswith("===== DSH-98")
              and len(ipc_detail["session"]["messages"]) == 32,
              "GET /ipc/sessions/<id> returns the full UTF-8 session and transcript")
        code, _, body = http(port, "POST", "/ipc/sessions",
                             payload={"device_id": device_a, "action": "new"}, secret=secret, encoding="utf-8")
        ipc_created = json_body(body, "utf-8")
        ipc_session = ipc_created["session_id"]
        check(code == 200 and valid_session_id(ipc_session), "POST /ipc/sessions creates a session")
        code, _, body = http(port, "POST", "/ipc/sessions",
                             payload={"device_id": device_a, "action": "activate", "session_id": session_a},
                             secret=secret, encoding="utf-8")
        check(code == 200 and json_body(body, "utf-8")["active_session_id"] == session_a,
              "POST /ipc/sessions switches the device's active session")
        code, _, _ = http(port, "POST", "/ipc/sessions",
                          payload={"device_id": device_a, "action": "bogus"},
                          secret=secret, encoding="utf-8")
        check(code == 400, "an unknown IPC session action is rejected with 400")
        code, _, body = http(port, "PATCH", f"/ipc/sessions/{session_a}",
                             payload={"title": "重命名后的标题"}, secret=secret, encoding="utf-8")
        check(code == 200 and json_body(body, "utf-8")["session"]["title"] == "重命名后的标题",
              "PATCH /ipc/sessions/<id> renames the title")
        code, _, body = http(port, "DELETE", f"/ipc/sessions/{ipc_session}", secret=secret, encoding="utf-8")
        check(code == 200 and json_body(body, "utf-8")["deleted"] is True,
              "DELETE /ipc/sessions/<id> removes the archive")
        code, _, _ = http(port, "GET", f"/ipc/sessions/{ipc_session}", secret=secret, encoding="utf-8")
        check(code == 404, "a deleted session no longer resolves")
        code, _, _ = http(port, "GET", "/ipc/sessions", secret="0" * 64, encoding="utf-8")
        check(code == 401, "the session IPC surface requires X-IPC-Secret")

        # -- deleting the active session recovers on the next chat -------
        b_chat = post_chat(port, token_b, "设备B的会话", {"os": "Windows 98"})
        b_session = b_chat["session_id"]
        code, _, body = http(port, "DELETE", f"/ipc/sessions/{b_session}",
                             secret=secret, encoding="utf-8")
        check(code == 200, "the device's active session can be deleted through IPC")
        b_after_delete = post_chat(port, token_b, "删除后自动重建", {"os": "Windows 98"})
        check(b_after_delete["session_id"] != b_session and b_after_delete["turn_count"] == 1,
              "the next /chat after an active-session delete creates a new active session")
        check(post_chat(port, token_b, "继续重建会话", {"os": "Windows 98"})["session_id"]
              == b_after_delete["session_id"],
              "the rebuilt session is reused by the following chat")

        # -- corrupt active session file degrades safely -----------------
        corrupt_session = b_after_delete["session_id"]
        corrupt_path = Path(root) / "sessions" / f"{corrupt_session}.json"
        corrupt_path.write_text("{broken json", encoding="utf-8")
        b_recovered = post_chat(port, token_b, "损坏后恢复", {"os": "Windows 98"})
        check(b_recovered["session_id"] != corrupt_session,
              "a corrupt active session file is replaced on the next /chat")
        code, _, body = http(port, "GET", f"/ipc/sessions?device_id={device_b}",
                             secret=secret, encoding="utf-8")
        b_rows = json_body(body, "utf-8")["sessions"]
        check(all(row["session_id"] != corrupt_session for row in b_rows),
              "the corrupt session entry is removed from the index")
        check(corrupt_path.is_file(),
              "the corrupt session file itself is not deleted")

        # -- sessions survive a daemon restart ---------------------------
        session_state = json.loads((Path(root) / "sessions" / "index.json").read_text(encoding="utf-8"))
        session_file = Path(root) / "sessions" / f"{session_a}.json"
        stored = json.loads(session_file.read_text(encoding="utf-8"))
        check(session_a in session_state["sessions"]
              and session_state["devices"][device_a]["active_session_id"] == session_a,
              "index.json binds the device to its active session")
        check("device_snapshot" not in session_file.read_text(encoding="utf-8"),
              "device snapshots are never persisted in the session archive")
        check(all(message["role"] in ("user", "assistant") for message in stored["messages"])
              and "tools" in stored["messages"][1],
              "session messages store only user/assistant text plus tool summaries")

        check(manager.stop() is True, "daemon stops before the session restart check")
        running = False
        time.sleep(0.4)
        running = True
        status2 = manager.ensure_running()
        port2 = status2.http_port
        secret2 = manager.ipc_secret()
        code, _, body = http(port2, "GET", "/ipc/sessions?device_id=" + device_a,
                             secret=secret2, encoding="utf-8")
        reloaded = json_body(body, "utf-8")
        check(code == 200 and any(row["session_id"] == session_a for row in reloaded["sessions"]),
              "session archives are reloaded from sessions/ after a daemon restart")
        code, _, body = http(port2, "GET", f"/chat/sessions/{session_a}", token=token_a)
        check(code == 200 and "重命名后的标题" in body.decode("gbk"),
              "the transcript still reflects the renamed title after restart")
    finally:
        bridge.close()
        if running:
            try:
                manager.stop()
            except Exception as exc:
                print(f"  cleanup: session daemon stop failed: {exc}")
                print(manager.tail_log(6000))
        time.sleep(0.5)
        shutil.rmtree(root, ignore_errors=True)


def test_native_bridge_history() -> None:
    section("v1.2.0 native bridge: history mapping and /dsh98 session commands")
    source_path = REPO / "dsh98_native_plugin" / "index.js"
    source = source_path.read_text(encoding="utf-8")
    for token in ("historyMessages", "usedTools", "tools: [...usedTools]",
                  "commandNewSession", "commandSessions", "ipc/sessions",
                  "new [device_id]", "sessions [device_id]"):
        check(token in source, f"index.js implements the v1.2.0 contract token: {token}")
    check("history" in source,
          "the bridge accepts and forwards conversation history")

    node = shutil.which("node")
    if node is None:
        print("  SKIP node is not on PATH; runtime history mapping not exercised")
        return
    script = """
import { historyMessages } from %s
const selection = { provider: 'p', model: 'm' }
const base = historyMessages([
  { role: 'user', text: 'u1' },
  { role: 'assistant', text: 'a1' },
  { role: 'tool', text: 'ignored' },
], selection)
const many = []
for (let i = 0; i < 30; i += 1) {
  many.push({ role: 'user', text: 'u' + i })
  many.push({ role: 'assistant', text: 'a' + i })
}
const capped = historyMessages(many, selection)
const mixed = historyMessages([
  { role: 'assistant', text: 'orphan-assistant' },
  { role: 'user', text: 'u1' },
  { role: 'assistant', text: 'a1' },
  { role: 'user', text: 'u2' },
], selection)
const big = []
for (let i = 0; i < 20; i += 1) {
  big.push({ role: 'user', text: 'x'.repeat(1000) })
  big.push({ role: 'assistant', text: 'y'.repeat(1000) })
}
const limited = historyMessages(big, selection)
console.log(JSON.stringify({
  base: base.map((m) => ({ role: m.role, text: m.content[0].text, source: m.source.kind })),
  cappedRoles: capped.map((m) => m.role),
  cappedCount: capped.length,
  cappedFirst: capped[0].content[0].text,
  mixedRoles: mixed.map((m) => m.role),
  mixedTexts: mixed.map((m) => m.content[0].text),
  limitedRoles: limited.map((m) => m.role),
  limitedCount: limited.length,
  limitedChars: limited.reduce((total, m) => total + m.content[0].text.length, 0),
}))
""" % json.dumps(source_path.as_uri())
    completed = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=str(REPO), capture_output=True, text=True, timeout=40,
    )
    check(completed.returncode == 0, "node imports the bridge module and runs the history mapper")
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    base = result["base"]
    check([item["role"] for item in base] == ["user", "assistant"],
          "only user/assistant history messages are replayed")
    check(base[0]["source"] == "user" and base[1]["source"] == "model",
          "history sources map to user/model kinds")
    check(base[0]["text"] == "u1" and base[1]["text"] == "a1",
          "history text is passed through unchanged")
    check(result["cappedCount"] == 20 and result["cappedFirst"] == "u20",
          "the bridge independently caps history to the newest 20 messages")
    check(result["cappedRoles"] == ["user", "assistant"] * 10,
          "the capped bridge history alternates from user")
    check(result["mixedRoles"] == ["user", "assistant"]
          and result["mixedTexts"] == ["u1", "a1"],
          "orphaned/assistant-first history is dropped and the window starts with user")
    check(result["limitedCount"] == 16 and result["limitedChars"] <= 16000,
          "the bridge's 16k budget removes whole pairs (8 pairs / 16 messages)")
    check(result["limitedRoles"] == ["user", "assistant"] * 8,
          "the character-limited bridge history keeps strict user/assistant alternation")


def test_v130_tiering_unit() -> None:
    section("v1.3.0 runtime OS tiers, 25 MiB push policy, ranged /dl and tool memory")

    check(sec.MAX_PUSH_BYTES_NT5 == 26214400 and sec.MAX_PUSH_BYTES_NT5 == 25 * 1024 * 1024,
          "nt5 push ceiling is exactly 26,214,400 bytes (25 MiB)")
    check(sec.MAX_MCP_PUSH_BYTES == 2 * 1024 * 1024,
          "the win9x/unknown default ceiling stays at 2 MiB")
    check(sec.normalize_os_tier("nt5") == sec.OS_TIER_NT5
          and sec.normalize_os_tier("NT5") == sec.OS_TIER_NT5,
          "an explicit nt5 tier is accepted")
    check(sec.normalize_os_tier("win9x") == sec.OS_TIER_WIN9X
          and sec.normalize_os_tier(None) == sec.OS_TIER_WIN9X
          and sec.normalize_os_tier("garbage") == sec.OS_TIER_WIN9X,
          "win9x, absent and unknown tiers all fall back to the strict branch")
    check(sec.normalize_generation("Windows 2000") == "winxp",
          "Windows 2000 maps to the enhanced winxp generation")

    capabilities = {
        "sys.info", "fs.list", "fs.read", "file.download", "chat", "diag.snapshot",
        "proc.list", "diag.logs", "fs.pull",
    }
    nt5_device = {"caps": sorted(capabilities), "os_tier": "nt5"}
    win9x_device = {"caps": sorted(capabilities)}
    check(sec.device_push_limit(nt5_device) == 26214400,
          "an nt5 device gets the 25 MiB single-file limit")
    check(sec.device_push_limit(win9x_device) == 2 * 1024 * 1024,
          "a device without os_tier is capped at 2 MiB")
    check(sec.device_push_timeout(nt5_device) == 180.0
          and sec.device_push_timeout(win9x_device) < 180.0,
          "nt5 transfers get a 180 s budget while win9x keeps the shorter one")

    caps98 = set(sec.capability_names("win98", 1))
    capsxp = set(sec.capability_names("winxp", 1))
    check({"proc.list", "diag.logs"} <= caps98 and {"proc.list", "diag.logs"} <= capsxp,
          "proc.list/diag.logs are advertised to both generations")
    check("fs.pull" in caps98 and "fs.pull" in capsxp,
          "fs.pull is advertised to both generations")
    check("screen.capture" in caps98 and "screen.capture" in capsxp,
          "screen.capture is advertised to Win98 and XP (client toolbox + retro_screenshot)")
    check(len(caps98 - {"fs.push", "process.list"}) == 10,
          "the retro client negotiates exactly 10 implemented capabilities")
    manifest98 = {item["name"] for item in sec.capability_manifest("win98", 1)}
    check({"proc.list", "diag.logs", "fs.pull", "screen.capture"} <= manifest98,
          "the capability manifest exposes the troubleshooting and pull ops")

    sec.validate_operation(nt5_device, "file.download",
                           {"name": "big.zip", "size": 26214400})
    check(True, "a 25 MiB file.download is accepted for nt5")
    try:
        sec.validate_operation(win9x_device, "file.download",
                               {"name": "big.zip", "size": 26214400})
    except sec.ParameterError as exc:
        check(exc.code == "SIZE_INVALID", "a 25 MiB download is rejected for a 2 MiB device")
    else:
        raise AssertionError("win9x accepted a 25 MiB download")
    try:
        sec.validate_operation(nt5_device, "file.download",
                               {"name": "huge.zip", "size": 26214401})
    except sec.ParameterError:
        check(True, "a file one byte over 25 MiB is rejected")
    else:
        raise AssertionError("nt5 accepted a file above 25 MiB")
    sec.validate_operation(nt5_device, "proc.list", {})
    sec.validate_operation(win9x_device, "diag.logs", {})
    check(True, "proc.list/diag.logs pass operation validation on both tiers")

    # -- tool-call memory: parameter/result summary persists ---------------
    with tempfile.TemporaryDirectory() as tmp:
        store = SessionStore(Path(tmp))
        session = store.create("dev-mem", title="内存测试")
        details = [{
            "name": "retro_push_file",
            "args": {"remote_name": "drivers.zip", "bytes": 1234567},
            "result": {"status": "QUEUED", "queued": True, "task_id": "task-mem"},
        }]
        store.append_turn("dev-mem", session["session_id"], "推个驱动包",
                          "已排队", tools=["retro_push_file"], tool_details=details)
        stored = store.get(session["session_id"])
        assistant = [item for item in stored["messages"] if item["role"] == "assistant"][-1]
        check(assistant.get("tool_details") and assistant["tool_details"][0]["name"] == "retro_push_file",
              "SessionStore persists per-tool parameter/result details")
        summary = assistant["tool_details"][0]["summary"]
        check(len(summary) <= 300, "each tool summary is capped at 300 characters")
        check("drivers.zip" in summary and "1234567" in summary,
              "the time summary keeps the file name and byte count")
        history = store.history(session["session_id"])
        check("[工具记录]" in history[-1]["text"] and "drivers.zip" in history[-1]["text"],
              "the summary is injected into the next turn's history context")

    # -- native bridge / daemon / GUI wiring for the new tools ------------
    index_text = (REPO / "dsh98_native_plugin" / "index.js").read_text(encoding="utf-8")
    daemon_text = (REPO / "dsh98_plugin" / "core" / "daemon.py").read_text(encoding="utf-8")
    gui_text = (REPO / "dsh98_plugin" / "plugin_gui.py").read_text(encoding="utf-8")
    check(all(name in index_text for name in
              ("retro_processes", "retro_diagnose", "retro_session_context")),
          "index.js registers retro_processes / retro_diagnose / retro_session_context")
    check("MAX_PUSH_BYTES_NT5" in index_text and "devicePushLimit" in index_text
          and "deviceTimeoutSeconds" in index_text,
          "index.js applies the per-tier 25 MiB / 180 s policy")
    check("tool_details" in index_text and "forcedToolReply" in index_text,
          "the bridge returns tool_details and enforces a post-tool summary")
    check("/ipc/zipdir" in daemon_text and "ZIP_DEFLATED" in daemon_text,
          "daemon zips folder pushes transparently with ZIP_DEFLATED")
    check("X-Chunk-CRC32" in daemon_text and "X-Content-Size" in daemon_text
          and "task_id" in daemon_text,
          "daemon /dl serves ranged chunks with X-Chunk-CRC32 and task-id lookup")
    check("MAX_STAGE_BODY" in daemon_text and "device_push_limit" in daemon_text,
          "daemon staging honours the device tier limit")
    check("actual_size" in daemon_text and "payload[\"size\"] = actual_size" in daemon_text,
          "daemon derives file.download size from the staged file before tier validation")
    check("/ipc/share/delete" in daemon_text and "removed" in daemon_text,
          "daemon exposes a share-file delete endpoint for zip cleanup")
    check("downloadTimeoutMs" in index_text and "180000 : 30000" in index_text,
          "index.js gives nt5 downloads 180 s while win9x stays at 30 s")
    check("removeShare" in index_text and "device_id: deviceId" in index_text,
          "index.js cleans staged zips/over-limit files and passes the device tier to zipdir")
    check("复制诊断提示词" in gui_text and "diagnostic_prompt" in gui_text,
          "the Tkinter view exposes the copy-diagnostic-prompt button")
    check('raw_tier in ("nt5", "win9x") else "win9x"' in gui_text,
          "the GUI defaults an unreported os_tier to win9x (2 MiB)")


def test_v140_transfer_unit() -> None:
    section("v1.4.0 resume /dl validation, POST /upload and fs.pull sandbox")
    root = tempfile.mkdtemp(prefix="dsh98-v140-")
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "1.0"],
        start_timeout=25,
    )
    started = False
    try:
        status = manager.ensure_running()
        started = True
        port = status.http_port
        secret = manager.ipc_secret()

        def pair(name: str, os_name: str, caps: list[str], tier: str) -> tuple[str, str]:
            code, _, body = http(port, "POST", "/ipc/pairing/new", payload={},
                                 secret=secret, encoding="utf-8")
            pairing_code = json_body(body, "utf-8")["code"]
            code, _, body = http(
                port, "POST", "/pair",
                payload={"code": pairing_code, "name": name, "os": os_name,
                         "proto": 1, "caps": caps, "os_tier": tier},
                encoding="gbk",
            )
            paired = json_body(body, "gbk")
            return paired["device_token"], paired["device"]["device_id"]

        win_token, win_id = pair("v140-win98", "Win98", ["file.download", "fs.pull"], "win9x")
        nt5_token, nt5_id = pair("v140-nt5", "Windows XP", ["fs.pull"], "nt5")

        # -- /dl resume: matching prefix CRC -> 206 + X-Resume-Accepted ------
        share = Path(root, "share")
        data = bytes((index * 37 + 11) % 256 for index in range(700_000))
        (share / "resume.bin").write_bytes(data)
        full_sha = hashlib.sha256(data).hexdigest()
        full_crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
        prefix_len = 300_000
        prefix_crc = f"{zlib.crc32(data[:prefix_len]) & 0xFFFFFFFF:08x}"
        code, headers, body = http(
            port, "GET",
            f"/dl/resume.bin?offset={prefix_len}&len=262144"
            f"&resume_offset={prefix_len}&resume_crc32={prefix_crc}",
        )
        check(code == 206 and headers.get("x-resume-accepted") == "1",
              "matching resume CRC returns HTTP 206 with X-Resume-Accepted: 1")
        check(headers.get("x-resume-offset") == str(prefix_len),
              "resume response reports X-Resume-Offset")
        check(body == data[prefix_len:prefix_len + 262144],
              "resume response returns bytes starting at the requested offset")
        check(headers.get("x-chunk-crc32") == f"{zlib.crc32(body) & 0xFFFFFFFF:08x}",
              "resumed chunk carries the correct X-Chunk-CRC32")
        check(headers.get("x-content-sha256") == full_sha
              and headers.get("x-content-crc32") == full_crc,
              "resumed chunk still carries whole-file SHA-256 and CRC32")
        check(headers.get("x-content-size") == str(len(data)),
              "resumed chunk reports the whole-file size")

        # -- /dl resume: stale/mismatched prefix -> 409 conflict ------------
        code, _, body = http(
            port, "GET",
            f"/dl/resume.bin?offset={prefix_len}&len=1024"
            f"&resume_offset={prefix_len}&resume_crc32=00000000",
        )
        check(code == 409 and json_body(body, "gbk").get("error") == "RESUME_CONFLICT",
              "mismatched resume CRC32 returns 409 RESUME_CONFLICT")
        code, _, body = http(
            port, "GET",
            f"/dl/resume.bin?offset={prefix_len}&len=1024"
            f"&resume_offset={prefix_len + 1}&resume_crc32={prefix_crc}",
        )
        check(code == 409, "resume offset that disagrees with the request offset returns 409")
        code, _, body = http(
            port, "GET",
            f"/dl/resume.bin?offset=999999&len=1024"
            f"&resume_offset=999999&resume_crc32={prefix_crc}",
        )
        check(code == 409, "resume offset past the source file returns 409")
        code, _, body = http(
            port, "GET",
            f"/dl/resume.bin?offset={prefix_len}&len=1024"
            f"&resume_offset={prefix_len}&resume_crc32=nothex00",
        )
        check(code == 400, "malformed resume_crc32 is rejected with 400")

        # -- POST /upload: chunked fs.pull ingestion + SHA-256 verification --
        def enqueue_pull(device_id: str, path: str) -> str:
            created = manager.ipc_request(
                "POST", "/ipc/tasks",
                payload={"device_id": device_id, "kind": "fs.pull",
                         "payload": {"path": path}},
                timeout=10, port=port,
            )
            return created["task"]["task_id"]

        def upload(token: str, task_id: str, offset: int, total: int,
                   chunk: bytes, sha: Optional[str] = None,
                   crc: Optional[str] = None) -> tuple[int, dict[str, str], bytes]:
            extra: dict[str, str] = {}
            if sha:
                extra["X-Content-SHA256"] = sha
            if crc:
                extra["X-Content-CRC32"] = crc
            return octet_http(
                port, f"/upload?task_id={task_id}&offset={offset}&total={total}",
                chunk, token=token, extra_headers=extra,
            )

        payload = bytes((index * 13 + 5) % 256 for index in range(430_000))
        payload_sha = hashlib.sha256(payload).hexdigest()
        payload_crc = f"{zlib.crc32(payload) & 0xFFFFFFFF:08x}"
        task_id = enqueue_pull(win_id, "inbox/report.bin")
        split = 262_144
        code, _, body = upload(win_token, task_id, 0, len(payload), payload[:split])
        partial = json_body(body, "gbk")
        check(code == 200 and partial.get("received") == split
              and partial.get("complete") is False,
              "first /upload chunk is accepted and reports partial progress")
        code, _, body = upload(
            win_token, task_id, split, len(payload), payload[split:],
            sha=payload_sha, crc=payload_crc,
        )
        completed = json_body(body, "gbk")
        check(code == 200 and completed.get("complete") is True
              and completed.get("size") == len(payload),
              "final /upload chunk completes the pull")
        check(completed.get("sha256") == payload_sha
              and completed.get("crc32") == payload_crc,
              "final /upload response reports the verified SHA-256 and CRC32")
        pulled = Path(root) / "pulls" / win_id / f"{task_id}_report.bin"
        check(pulled.is_file() and pulled.read_bytes() == payload,
              "uploaded chunks are assembled into the pulls directory byte-for-byte")
        check(not pulled.with_name(pulled.name + ".part").exists(),
              "the .part file is atomically renamed away after verification")

        # -- POST /upload: digest mismatch is rejected, no final file --------
        bad_task = enqueue_pull(win_id, "inbox/bad.bin")
        bad_payload = b"digest mismatch payload"
        code, _, body = upload(
            win_token, bad_task, 0, len(bad_payload), bad_payload,
            sha="0" * 64, crc=f"{zlib.crc32(bad_payload) & 0xFFFFFFFF:08x}",
        )
        check(code == 409 and json_body(body, "gbk").get("error") == "PULL_CHECKSUM_MISMATCH",
              "a wrong X-Content-SHA256 is rejected with 409")
        bad_final = Path(root) / "pulls" / win_id / f"{bad_task}_bad.bin"
        check(not bad_final.exists()
              and not bad_final.with_name(bad_final.name + ".part").exists(),
              "failed digest verification leaves no final or .part file")

        # -- POST /upload: missing explicit Content-Length / auth ------------
        cl_task = enqueue_pull(win_id, "inbox/cl.bin")
        code, _, _ = octet_http(
            port, f"/upload?task_id={cl_task}&offset=0&total=1", b"x",
            extra_headers={"Content-Length": ""},
        )
        check(code == 401, "unauthenticated /upload is rejected with 401")
        raw = (
            f"POST /upload?task_id={cl_task}&offset=0&total=1 HTTP/1.0\r\n"
            f"Host: 127.0.0.1\r\nAuthorization: Bearer {win_token}\r\n"
            "Content-Type: application/octet-stream\r\nConnection: close\r\n\r\nx"
        ).encode("ascii")
        response = raw_http(port, raw)
        check(response.startswith(b"HTTP/1.0 411"),
              "/upload requires an explicit Content-Length header")

        # -- fs.pull sandbox validation --------------------------------------
        for label, path_value, expected_error in (
            ("traversal", "../security.json", "PATH_TRAVERSAL"),
            ("nested traversal", "share/../security.json", "PATH_TRAVERSAL"),
            ("absolute Windows path", "C:\\Windows\\win.ini", "PATH_ABSOLUTE"),
            ("outside share/inbox", "other/file.txt", "PULL_PATH_NOT_ALLOWED"),
            ("directory, not file", "share", "PULL_PATH_NOT_ALLOWED"),
            ("reserved CONIN$", "share/CONIN$.txt", "PATH_RESERVED"),
            ("reserved CONOUT$", "share/CONOUT$.txt", "PATH_RESERVED"),
        ):
            code, _, body = http(
                port, "POST", "/ipc/tasks",
                payload={"device_id": win_id, "kind": "fs.pull",
                         "payload": {"path": path_value}},
                secret=secret, encoding="utf-8",
            )
            error = json_body(body, "utf-8").get("error")
            check(code == 400 and error == expected_error,
                  f"fs.pull rejects {label} with {expected_error}")

        # -- per-tier size interception (win9x 2 MiB / nt5 25 MiB) ----------
        win_big_task = enqueue_pull(win_id, "inbox/big.bin")
        code, _, body = upload(win_token, win_big_task, 0, 2 * 1024 * 1024 + 1, b"x")
        check(code == 413 and json_body(body, "gbk").get("error") == "FILE_TOO_LARGE",
              "win9x /upload rejects a total above 2 MiB with 413")
        code, _, body = upload(win_token, win_big_task, 0, 2 * 1024 * 1024, b"x")
        check(code == 200 and json_body(body, "gbk").get("complete") is False,
              "win9x /upload accepts a total at exactly 2 MiB")
        nt5_big_task = enqueue_pull(nt5_id, "inbox/big.bin")
        code, _, body = upload(nt5_token, nt5_big_task,
                               0, 2 * 1024 * 1024 + 1, b"x")
        check(code == 200 and json_body(body, "gbk").get("complete") is False,
              "nt5 /upload accepts a total above the win9x 2 MiB ceiling")
        code, _, body = upload(nt5_token, nt5_big_task, 1, 25 * 1024 * 1024 + 1, b"x")
        check(code == 413 and json_body(body, "gbk").get("error") == "FILE_TOO_LARGE",
              "nt5 /upload rejects a total above 25 MiB with 413")

        code, _, body = http(port, "GET", "/health")
        check(json_body(body, "utf-8").get("version") == "1.4.0",
              "daemon health stays on version 1.4.0")
        index_text = (REPO / "dsh98_native_plugin" / "index.js").read_text(encoding="utf-8")
        check("retro_pull_file" in index_text and "PULL_TOOL" in index_text
              and "local_dest" in index_text,
              "index.js registers retro_pull_file with local_dest handling")
        check("fs.pull" in index_text and "validatePullPath" in index_text,
              "index.js validates fs.pull paths against the share/inbox sandbox")

        # -- v1.4.0 audit fix: local_dest must never escape into DATA_DIR,
        # the repository/plugin source, DSH install/config or secret files.
        node = shutil.which("node")
        if node is not None:
            safe_dir = tempfile.mkdtemp(prefix="dsh98-safe-")
            dsh_home = tempfile.mkdtemp(prefix="dsh98-dshhome-")
            try:
                unc_cases = [
                    r"\\localhost\D$\DSH98\dsh98_native_plugin\index.js",
                    r"\\?\UNC\localhost\D$\DSH98\dsh98_native_plugin\index.js",
                    r"\\localhost\C$\Users\test\AppData\Local\DSH98\tasks.json",
                    r"\\.\C:\DSH98\index.js",
                ]
                script = """
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { validateLocalDest } from __INDEX__
const DATA_DIR = __DATA__
const REPO_ROOT = __REPO__
const SAFE_DIR = __SAFE__
const DSH_HOME = __DSH_HOME__
const UNC_CASES = __UNC__
function accepted(value) {
  try {
    validateLocalDest(value)
    return true
  } catch {
    return false
  }
}
const result = {
  dataDirRejected: !accepted(path.join(DATA_DIR, 'pulls', 'x.txt')),
  dataSecretRejected: !accepted(path.join(DATA_DIR, 'ipc.secret')),
  securityJsonRejected: !accepted(path.join(DATA_DIR, 'security.json')),
  bridgeJsonRejected: !accepted(path.join(DATA_DIR, 'dsh_bridge.json')),
  repoRejected: !accepted(path.join(REPO_ROOT, 'client', 'main.c')),
  sourceRejected: !accepted(path.join(REPO_ROOT, 'dsh98_native_plugin', 'index.js')),
  caseRejected: process.platform === 'win32'
    ? !accepted(path.join(DATA_DIR.toUpperCase(), 'PULLS', 'x.txt')) : true,
  dshHomeRejected: !accepted(path.join(DSH_HOME, 'config.json')),
  homeDshRejected: !accepted(path.join(os.homedir(), '.dsh', 'config.json')),
  localAppDshRejected: !accepted(path.join(
    process.env.LOCALAPPDATA || 'C:\\\\Users\\\\test\\\\AppData\\\\Local',
    'DSH98', 'tasks.json')),
  localAppDeepSeekRejected: !accepted(path.join(
    process.env.LOCALAPPDATA || 'C:\\\\Users\\\\test\\\\AppData\\\\Local',
    'DeepSeek Harness', 'x')),
  uncRejected: UNC_CASES.every((value) => !accepted(value)),
  uncResults: UNC_CASES.map((value) => accepted(value)),
  junctionCreated: false,
  junctionRejected: false,
  safeAccepted: accepted(path.join(SAFE_DIR, 'allowed.bin')),
}
const link = path.join(SAFE_DIR, 'data-link')
let junctionCreated = false
try {
  fs.symlinkSync(DATA_DIR, link, process.platform === 'win32' ? 'junction' : 'dir')
  junctionCreated = fs.existsSync(link)
} catch {}
if (!junctionCreated && process.platform === 'win32') {
  try {
    fs.rmSync(link, { recursive: true, force: true })
  } catch {}
  try {
    execFileSync('cmd', ['/c', 'mklink', '/J', link, DATA_DIR], { stdio: 'ignore' })
    junctionCreated = fs.existsSync(link)
  } catch {}
}
result.junctionCreated = junctionCreated
if (junctionCreated) {
  result.junctionRejected = !accepted(path.join(link, 'evil.txt'))
}
console.log(JSON.stringify(result))
"""
                script = (script
                          .replace("__INDEX__", json.dumps((REPO / "dsh98_native_plugin" / "index.js").as_uri()))
                          .replace("__DATA__", json.dumps(str(root)))
                          .replace("__REPO__", json.dumps(str(REPO)))
                          .replace("__SAFE__", json.dumps(safe_dir))
                          .replace("__DSH_HOME__", json.dumps(dsh_home))
                          .replace("__UNC__", json.dumps(unc_cases)))
                env = dict(os.environ)
                env["DSH98_DATA_DIR"] = str(root)
                env["DSH98_REPO_ROOT"] = str(REPO)
                env["DSH_HOME"] = dsh_home
                completed = subprocess.run(
                    [node, "--input-type=module", "-e", script],
                    cwd=str(REPO), env=env, capture_output=True, text=True, timeout=40,
                )
                check(completed.returncode == 0,
                      "node imports validateLocalDest and runs the local_dest safety checks")
                outcome = json.loads(completed.stdout.strip().splitlines()[-1])
                check(outcome["dataDirRejected"] and outcome["caseRejected"],
                      "local_dest under DATA_DIR is rejected (including case-only aliases)")
                check(outcome["dataSecretRejected"] and outcome["securityJsonRejected"]
                      and outcome["bridgeJsonRejected"],
                      "local_dest cannot overwrite ipc.secret/security.json/dsh_bridge.json")
                check(outcome["repoRejected"] and outcome["sourceRejected"],
                      "local_dest under the repository/plugin source tree is rejected")
                check(outcome["uncRejected"] and all(not item for item in outcome["uncResults"]),
                      "UNC and device-namespace local_dest paths are all rejected")
                check(outcome["dshHomeRejected"],
                      "local_dest under DSH_HOME is rejected")
                check(outcome["homeDshRejected"] and outcome["localAppDshRejected"]
                      and outcome["localAppDeepSeekRejected"],
                      "local_dest under ~/.dsh and %LOCALAPPDATA% DSH directories is rejected")
                check(outcome["junctionCreated"] and outcome["junctionRejected"],
                      "a real junction alias into DATA_DIR is created and rejected")
                check(outcome["safeAccepted"],
                      "a normal desktop path outside protected directories is still accepted")
            finally:
                shutil.rmtree(safe_dir, ignore_errors=True)
                shutil.rmtree(dsh_home, ignore_errors=True)
        else:
            print("  SKIP node is not on PATH; local_dest runtime checks not exercised")
    finally:
        if started:
            try:
                manager.stop()
            except Exception as exc:
                print(f"  cleanup: v140 daemon stop failed: {exc}")
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


def test_v140_milestone2_pulls_chat() -> None:
    section("v1.4.0 Milestone 2: pulls attachments + multimodal screenshot chat")
    root = tempfile.mkdtemp(prefix="dsh98-v140-m2-")
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "native", "--redeliver-after", "1.0"],
        start_timeout=25,
    )
    bridge = FakeNativeBridge().start()
    started = False
    try:
        status = manager.ensure_running()
        started = True
        port = status.http_port or 0
        secret = manager.ipc_secret()
        Path(root, "dsh_bridge.json").write_text(json.dumps({
            "version": 1,
            "url": f"http://127.0.0.1:{bridge.port()}/chat",
            "token": "test-token",
            "pid": os.getpid(),
            "updated_at": "2026-12-15T00:00:00Z",
            "backend": "dsh-native",
        }, ensure_ascii=False), encoding="utf-8")

        code, _, body = http(port, "POST", "/ipc/pairing/new", payload={},
                             secret=secret, encoding="utf-8")
        pairing_code = json_body(body, "utf-8")["code"]
        code, _, body = http(
            port, "POST", "/pair",
            payload={"code": pairing_code, "name": "M2-ATTACH", "os": "Windows XP", "proto": 1,
                     "caps": ["chat", "sys.info", "fs.pull", "screen.capture"],
                     "os_tier": "nt5"},
            encoding="gbk",
        )
        paired = json_body(body, "gbk")
        token = paired["device_token"]
        device_id = paired["device"]["device_id"]

        def make_bmp(width: int = 8, height: int = 8) -> bytes:
            stride = ((width * 3) + 3) // 4 * 4
            pixels = bytearray()
            for y in range(height):
                row = bytearray()
                for x in range(width):
                    row.extend(((x * 31) % 256, (y * 47) % 256, (x * y * 17) % 256))
                row.extend(b"\x00" * (stride - len(row)))
                pixels.extend(row)
            header = b"BM" + struct.pack("<IHHI", 54 + len(pixels), 0, 0, 54)
            dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0,
                              len(pixels), 0, 0, 0, 0)
            return header + dib + bytes(pixels)

        pulls = Path(root) / "pulls" / device_id
        pulls.mkdir(parents=True, exist_ok=True)
        shot_bytes = make_bmp(8, 8)
        shot = pulls / "shot_test.bmp"
        shot.write_bytes(shot_bytes)
        notes_bytes = b"hello pulls attachment\n"
        notes = pulls / "notes.txt"
        notes.write_bytes(notes_bytes)
        shot_sha = hashlib.sha256(shot_bytes).hexdigest()
        notes_sha = hashlib.sha256(notes_bytes).hexdigest()
        foreign = Path(root) / "security.json"
        foreign.write_text("{}", encoding="utf-8")
        other_dir = Path(root) / "pulls" / "dev-other0001"
        other_dir.mkdir(parents=True, exist_ok=True)
        other_file = other_dir / "other.txt"
        other_file.write_text("other", encoding="utf-8")

        payload = {
            "text": "请分析截图和附件",
            "attachments": [
                {"path": str(shot), "name": "shot_test.bmp", "sha256": shot_sha,
                 "size": len(shot_bytes)},
                {"path": str(notes), "name": "notes.txt", "sha256": notes_sha,
                 "size": len(notes_bytes)},
            ],
            "screenshot": True,
        }
        code, headers, body = http(port, "POST", "/chat", payload=payload, token=token)
        check(code == 200, "POST /chat accepts validated pulls attachments and screenshot context")
        check(len(bridge.records) == 1, "the bridge receives exactly one chat request")
        forwarded = bridge.records[-1]
        attachment_forward = forwarded.get("attachments") or []
        check(len(attachment_forward) == 2,
              "daemon forwards both validated pulls attachments to the native bridge")
        first = attachment_forward[0]
        second = attachment_forward[1]
        check(first.get("name") == "shot_test.bmp"
              and Path(first.get("path", "")).resolve() == shot.resolve()
              and first.get("sha256") == shot_sha
              and first.get("image") is True,
              "the screenshot attachment is forwarded with canonical path, digest and image flag")
        check(second.get("name") == "notes.txt" and second.get("sha256") == notes_sha
              and second.get("image") is False,
              "the text attachment is forwarded without being misclassified as an image")
        check(forwarded.get("screenshot") is True,
              "daemon forwards the screenshot context flag to the bridge")

        # ---- daemon read-only path/size/digest enforcement ---------------
        before_records = len(bridge.records)
        rejected_cases = [
            ("outside pulls", {"path": str(foreign), "sha256": hashlib.sha256(b"{}").hexdigest()},
             400, "ATTACHMENT_PATH_INVALID"),
            ("other device pulls", {"path": str(other_file)}, 400, "ATTACHMENT_PATH_INVALID"),
            ("missing file", {"path": str(pulls / "missing.bmp")}, 400, "ATTACHMENT_NOT_FOUND"),
            ("directory", {"path": str(pulls)}, 400, "ATTACHMENT_PATH_INVALID"),
            ("traversal", {"path": str(pulls / ".." / ".." / "security.json")},
             400, "ATTACHMENT_PATH_INVALID"),
            ("digest mismatch", {"path": str(shot), "sha256": "0" * 64},
             409, "ATTACHMENT_HASH_MISMATCH"),
            ("bad digest syntax", {"path": str(shot), "sha256": "xyz"},
             400, "ATTACHMENT_HASH_INVALID"),
        ]
        for label, item, expected_status, expected_error in rejected_cases:
            code, _, body = http(
                port, "POST", "/chat",
                payload={"text": "bad attachment", "attachments": [item],
                         "screenshot": False},
                token=token,
            )
            error = json_body(body, "gbk").get("error")
            check(code == expected_status and error == expected_error,
                  f"daemon rejects {label} with {expected_status} {expected_error}")
        code, _, body = http(
            port, "POST", "/chat",
            payload={"text": "screenshot without image",
                     "attachments": [{"path": str(notes)}], "screenshot": True},
            token=token,
        )
        check(code == 400 and json_body(body, "gbk").get("error") == "SCREENSHOT_ATTACHMENT_REQUIRED",
              "screenshot=true without an image attachment is rejected")
        code, _, body = http(
            port, "POST", "/chat",
            payload={"text": "bad attachments type", "attachments": "x"},
            token=token,
        )
        check(code == 400 and json_body(body, "gbk").get("error") == "ATTACHMENTS_INVALID",
              "a non-array attachments field is rejected")
        code, _, body = http(
            port, "POST", "/chat",
            payload={"text": "too many", "attachments": [{"path": str(notes)}] * 17},
            token=token,
        )
        check(code == 400 and json_body(body, "gbk").get("error") == "ATTACHMENTS_TOO_MANY",
              "more than 16 attachments are rejected")
        check(len(bridge.records) == before_records,
              "rejected chat requests never reach the native bridge")

        # ---- device-initiated /upload?name= (toolbox/outbox/screenshot) ----
        direct_payload = b"direct toolbox upload\n"
        direct_sha = hashlib.sha256(direct_payload).hexdigest()
        direct_crc = f"{zlib.crc32(direct_payload) & 0xFFFFFFFF:08x}"
        code, _, body = octet_http(
            port,
            f"/upload?name=up_direct.txt&offset=0&total={len(direct_payload)}",
            direct_payload, token=token,
            extra_headers={"X-Content-SHA256": direct_sha,
                           "X-Content-CRC32": direct_crc},
        )
        direct = json_body(body, "gbk")
        direct_path = Path(str(direct.get("path") or ""))
        check(code == 200 and direct.get("complete") is True
              and direct.get("direct") is True and direct.get("name") == "up_direct.txt",
              "direct /upload?name= accepts a device-initiated chunked upload")
        check(direct_path.is_file() and direct_path.read_bytes() == direct_payload
              and direct_path.name == "up_direct.txt"
              and direct_path.parent.resolve() == pulls.resolve(),
              "the direct upload lands byte-identically inside pulls/<device_id>/")
        code, _, body = octet_http(
            port,
            f"/upload?name=up_direct.txt&offset=0&total={len(direct_payload)}",
            direct_payload, token=token,
            extra_headers={"X-Content-SHA256": direct_sha,
                           "X-Content-CRC32": direct_crc},
        )
        direct_again = json_body(body, "gbk")
        check(code == 200 and direct_again.get("name") == "up_direct_1.txt"
              and Path(str(direct_again.get("path"))).is_file(),
              "a colliding direct upload gets a unique suffix instead of overwriting")
        for bad_name, expected_error in (
            ("..%2Fevil.txt", "REMOTE_NAME_PATH"),
            ("CON", "PATH_RESERVED"),
        ):
            code, _, body = octet_http(
                port, f"/upload?name={bad_name}&offset=0&total=1", b"x",
                token=token,
                extra_headers={"X-Content-SHA256": hashlib.sha256(b"x").hexdigest(),
                               "X-Content-CRC32": f"{zlib.crc32(b'x') & 0xFFFFFFFF:08x}"},
            )
            error = json_body(body, "gbk").get("error")
            check(code == 400 and error == expected_error,
                  f"direct /upload rejects unsafe name {bad_name} with {expected_error}")
        code, _, body = octet_http(port, "/upload?offset=0&total=0", b"", token=token)
        check(code == 400 and json_body(body, "gbk").get("error") == "NAME_REQUIRED",
              "direct /upload requires the name query parameter")

        index_text = (REPO / "dsh98_native_plugin" / "index.js").read_text(encoding="utf-8")
        daemon_text = (REPO / "dsh98_plugin" / "core" / "daemon.py").read_text(encoding="utf-8")
        check("retro_screenshot" in index_text and "SCREENSHOT_TOOL" in index_text
              and "ctx.tools.register(SCREENSHOT_TOOL)" in index_text
              and "screen.capture" in index_text,
              "index.js registers the retro_screenshot native tool for screen.capture")
        check("validate_chat_attachments" in daemon_text
              and "ATTACHMENT_PATH_INVALID" in daemon_text
              and "ATTACHMENT_HASH_MISMATCH" in daemon_text,
              "daemon validates pulls attachment paths and digests before forwarding to the bridge")
        check("bmpToPng" in index_text and "admitPromptContent" in index_text
              and "image/png" in index_text,
              "bridge transcodes BMP screenshots and admits base64 image content for llm.stream")

        # ---- native bridge read-only helper + BMP->PNG base64 admission ---
        node = shutil.which("node")
        if node is not None:
            script = """
import fs from 'node:fs'
import zlib from 'node:zlib'
import { resolvePullAttachmentPath, buildPullAttachmentContent, bmpToPng } from __INDEX__
const DATA_ROOT = __ROOT__
const DEVICE = __DEVICE__
const SHOT = __SHOT__
const NOTES = __NOTES__
const FOREIGN = __FOREIGN__
const OTHER = __OTHER__
const SHOT_SHA = __SHOT_SHA__
const NOTES_SHA = __NOTES_SHA__
const shotBuffer = fs.readFileSync(SHOT)
const png = bmpToPng(shotBuffer)
const pngSig = png.subarray(0, 8).toString('hex')
const pngWidth = png.readUInt32BE(16)
const pngHeight = png.readUInt32BE(20)
function makeBitfieldBmp() {
  const width = 2
  const height = 2
  const stride = 4
  const pixelOffset = 66
  const pixelSize = stride * height
  const buf = Buffer.alloc(pixelOffset + pixelSize)
  buf.write('BM', 0, 'ascii')
  buf.writeUInt32LE(buf.length, 2)
  buf.writeUInt32LE(pixelOffset, 10)
  buf.writeUInt32LE(40, 14)
  buf.writeInt32LE(width, 18)
  buf.writeInt32LE(height, 22)
  buf.writeUInt16LE(1, 26)
  buf.writeUInt16LE(16, 28)
  buf.writeUInt32LE(3, 30)
  buf.writeUInt32LE(pixelSize, 34)
  buf.writeUInt32LE(0xF800, 54)
  buf.writeUInt32LE(0x07E0, 58)
  buf.writeUInt32LE(0x001F, 62)
  const values = [0xF800, 0x07E0, 0x001F, 0xFFFF]
  values.forEach((value, index) => buf.writeUInt16LE(value, pixelOffset + index * 2))
  return buf
}
function pngRaw(pngBuffer) {
  const length = pngBuffer.readUInt32BE(33)
  const dataStart = 33 + 8
  return zlib.inflateSync(pngBuffer.subarray(dataStart, dataStart + length))
}
const bitfieldPng = bmpToPng(makeBitfieldBmp())
const bitfieldRaw = pngRaw(bitfieldPng)
const seen = []
const fakeAttachments = {
  async admitPromptContent(parts) {
    return parts.map((part) => {
      if (part.type === 'text') return part
      seen.push({
        type: part.type,
        mediaType: part.mediaType,
        name: part.name,
        base64: part.data,
        decodedIsPng: Buffer.from(part.data, 'base64').subarray(0, 8).toString('hex') === pngSig,
        base64IsCanonical: Buffer.from(part.data, 'base64').toString('base64') === part.data,
      })
      return {
        type: 'image',
        attachment: {
          attachmentId: 'sha256:' + SHOT_SHA,
          mediaType: part.mediaType,
          bytes: Buffer.from(part.data, 'base64').length,
          width: pngWidth,
          height: pngHeight,
          name: part.name,
        },
      }
    })
  },
}
const ctx = { get(name) { return name === 'attachments' ? fakeAttachments : undefined } }
function rejected(fn) {
  try { fn(); return false } catch { return true }
}
const result = {
  accepted: resolvePullAttachmentPath(DEVICE, SHOT).path,
  rejectedForeign: rejected(() => resolvePullAttachmentPath(DEVICE, FOREIGN)),
  rejectedOtherDevice: rejected(() => resolvePullAttachmentPath(DEVICE, OTHER)),
  rejectedMissing: rejected(() => resolvePullAttachmentPath(DEVICE, SHOT + '.missing')),
  pngSig,
  pngWidth,
  pngHeight,
  bitfieldSig: bitfieldPng.subarray(0, 8).toString('hex'),
  bitfieldWidth: bitfieldPng.readUInt32BE(16),
  bitfieldHeight: bitfieldPng.readUInt32BE(20),
  bitfieldTopBlue: [...bitfieldRaw.subarray(1, 4)],
  bitfieldTopWhite: [...bitfieldRaw.subarray(4, 7)],
  seen,
  parts: null,
  builtRejectedForeign: false,
  builtRejectedDigest: false,
}
const built = await buildPullAttachmentContent(ctx, DEVICE, [
  { path: SHOT, sha256: SHOT_SHA },
  { path: NOTES, sha256: NOTES_SHA },
], { pushLimit: 2 * 1024 * 1024 })
result.parts = built.parts.map((part) => part.type === 'image'
  ? { type: 'image', mediaType: part.attachment.mediaType,
      attachmentId: part.attachment.attachmentId,
      bytes: part.attachment.bytes }
  : { type: 'text', text: part.text })
result.imageCount = built.imageCount
result.summaries = built.summaries
try {
  await buildPullAttachmentContent(ctx, DEVICE, [{ path: FOREIGN }], { pushLimit: 2 * 1024 * 1024 })
} catch { result.builtRejectedForeign = true }
try {
  await buildPullAttachmentContent(ctx, DEVICE, [{ path: SHOT, sha256: '0'.repeat(64) }],
    { pushLimit: 2 * 1024 * 1024 })
} catch { result.builtRejectedDigest = true }
console.log(JSON.stringify(result))
"""
            script = (script
                      .replace("__INDEX__", json.dumps((REPO / "dsh98_native_plugin" / "index.js").as_uri()))
                      .replace("__ROOT__", json.dumps(root))
                      .replace("__DEVICE__", json.dumps(device_id))
                      .replace("__SHOT__", json.dumps(str(shot)))
                      .replace("__NOTES__", json.dumps(str(notes)))
                      .replace("__FOREIGN__", json.dumps(str(foreign)))
                      .replace("__OTHER__", json.dumps(str(other_file)))
                      .replace("__SHOT_SHA__", json.dumps(shot_sha))
                      .replace("__NOTES_SHA__", json.dumps(notes_sha)))
            env = dict(os.environ)
            env["DSH98_DATA_DIR"] = root
            env["DSH98_REPO_ROOT"] = str(REPO)
            completed = subprocess.run(
                [node, "--input-type=module", "-e", script],
                cwd=str(REPO), env=env, capture_output=True, text=True, timeout=45,
            )
            check(completed.returncode == 0,
                  f"node imports the bridge attachment helpers ({completed.stderr[-300:]})")
            outcome = json.loads(completed.stdout.strip().splitlines()[-1])
            check(Path(outcome["accepted"]).resolve() == shot.resolve(),
                  "native bridge resolves a valid pulls attachment inside pulls/<device_id>/")
            check(outcome["rejectedForeign"] and outcome["rejectedOtherDevice"]
                  and outcome["rejectedMissing"],
                  "native bridge rejects paths outside pulls/<device_id>/ and missing files")
            check(outcome["pngSig"] == "89504e470d0a1a0a"
                  and outcome["pngWidth"] == 8 and outcome["pngHeight"] == 8,
                  "BMP screenshot is transcoded into a valid PNG with the original dimensions")
            check(outcome["bitfieldSig"] == "89504e470d0a1a0a"
                  and outcome["bitfieldWidth"] == 2 and outcome["bitfieldHeight"] == 2
                  and outcome["bitfieldTopBlue"] == [0, 0, 255]
                  and outcome["bitfieldTopWhite"] == [255, 255, 255],
                  "16-bit BI_BITFIELDS BMP masks decode to the expected RGB PNG pixels")
            check(len(outcome["seen"]) == 1 and outcome["seen"][0]["mediaType"] == "image/png"
                  and outcome["seen"][0]["decodedIsPng"]
                  and outcome["seen"][0]["base64IsCanonical"],
                  "screenshot PNG is admitted as canonical base64 image content")
            text_parts = [part for part in outcome["parts"] if part["type"] == "text"]
            image_parts = [part for part in outcome["parts"] if part["type"] == "image"]
            check(len(image_parts) == 1 and image_parts[0]["mediaType"] == "image/png"
                  and image_parts[0]["attachmentId"].startswith("sha256:"),
                  "attachment content contains a multimodal image block bound to the attachment ref")
            check(text_parts and "hello pulls attachment" in text_parts[0]["text"],
                  "text pulls attachment is embedded as bounded text content")
            check(outcome["imageCount"] == 1 and any("shot_test.bmp" in item
                                                     for item in outcome["summaries"]),
                  "bridge reports image count and attachment summaries")
            check(outcome["builtRejectedForeign"] and outcome["builtRejectedDigest"],
                  "bridge re-validates path and SHA-256 before reading attachments")
        else:
            print("  SKIP node is not on PATH; native attachment helper checks not exercised")
    finally:
        bridge.close()
        if started:
            try:
                manager.stop()
            except Exception as exc:
                print(f"  cleanup: Milestone 2 daemon stop failed: {exc}")
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    global PASS, FAIL
    started = time.time()
    tests = [test_security_unit, test_singleton, test_restart_persistence, test_integration,
             test_sessions_unit, test_sessions_integration, test_native_bridge_history,
             test_v130_tiering_unit, test_v140_transfer_unit,
             test_v140_milestone2_pulls_chat]
    for test in tests:
        try:
            test()
            PASS += 1
        except Exception:
            FAIL += 1
            print(f"\nFAILED in {test.__name__}:")
            traceback.print_exc()
    elapsed = time.time() - started
    print("\n" + "=" * 64)
    print(f"Phase 1 acceptance: {PASS} section(s) passed, {FAIL} failed, {CHECK_COUNT} checks in {elapsed:.1f}s")
    print("=" * 64)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
