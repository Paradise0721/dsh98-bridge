#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 1 automated acceptance tests for the DSH-98 core.

Run from the repository root:

    python tools/test_phase1.py

The suite uses a temporary data directory and ephemeral HTTP/UDP ports, and
never needs a real DSH model credential (the chat backend is set to ``echo``).
Every daemon is stopped from a ``finally`` block.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dsh98_plugin.core import security as sec  # noqa: E402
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
                manager.pair(wrong, ip="10.0.0.1", name="bad", os_name="Win98", proto=1, caps=[])
            except sec.PairingError:
                pass
            else:
                raise AssertionError(f"wrong code #{index + 1} was accepted")
        try:
            manager.pair(code, ip="10.0.0.1", name="bad", os_name="Win98", proto=1, caps=[])
        except sec.RateLimited as exc:
            check(exc.retry_after is not None and exc.retry_after > 0, "sixth attempt inside 60s is rate limited")
        else:
            raise AssertionError("rate limit did not trigger after five wrong attempts")

        clock[0] += 61.0
        result = manager.pair(
            code, ip="10.0.0.1", name="测试客户端98", os_name="Win98SE", proto=1,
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
            manager.pair(code, ip="10.0.0.2", name="again", os_name="Win98", proto=1, caps=[])
        except sec.PairingUsed:
            check(True, "pairing code is one-time")
        else:
            raise AssertionError("used pairing code was accepted")

        try:
            sec.validate_capabilities("win98", 1, ["screen.capture"])
        except sec.CapabilityError:
            check(True, "Win98 cannot claim XP-only screen.capture")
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
            manager.pair(issued2["code"], ip="10.0.0.3", name="late", os_name="WinXP", proto=1, caps=[])
        except sec.PairingExpired:
            check(True, "pairing code expires after ten minutes")
        else:
            raise AssertionError("expired pairing code was accepted")

        issued3 = manager.issue_pairing_code()
        result2 = manager.pair(issued3["code"], ip="10.0.0.4", name="xp", os_name="Windows XP", proto=1,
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
            payload={"code": code2, "name": "bad98", "os": "Win98", "proto": 1, "caps": ["screen.capture"]},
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

        traversal = raw_http(port, b"GET /dl/%2e%2e%2fsecurity.json HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        check(traversal.startswith(b"HTTP/1.0 400"), " /dl path traversal is rejected with 400")
        absolute = raw_http(port, b"GET /dl/C:%5CWindows%5Cwin.ini HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        check(absolute.startswith(b"HTTP/1.0 400"), " /dl absolute Windows path is rejected")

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
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    global PASS, FAIL
    started = time.time()
    tests = [test_security_unit, test_singleton, test_restart_persistence, test_integration]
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
