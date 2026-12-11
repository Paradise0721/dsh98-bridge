#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 2 MCP acceptance tests.

Starts the real daemon, two simulated Win98 devices (one normal, one deaf for
the timeout path) and the real ``dsh98_plugin/mcp_server.py`` as a child
process.  Every MCP exchange goes through stdin/stdout using newline-delimited
JSON-RPC 2.0.

Run from the repository root:

    python tests/test_phase2.py
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dsh98_plugin.core.daemon_manager import DaemonError, DaemonManager  # noqa: E402

CHECK_COUNT = 0
FAIL = 0


def check(condition: Any, message: str) -> None:
    global CHECK_COUNT
    if not condition:
        raise AssertionError(message)
    CHECK_COUNT += 1
    print(f"  PASS {message}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


class LineReader:
    def __init__(self, stream) -> None:
        self._stream = stream
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._thread = threading.Thread(target=self._read, name="line-reader", daemon=True)
        self._thread.start()

    def _read(self) -> None:
        try:
            for line in self._stream:
                self._queue.put(line.rstrip("\r\n"))
        except Exception:
            pass
        finally:
            self._queue.put(None)

    def read(self, timeout: float = 30.0) -> str:
        item = self._queue.get(timeout=timeout)
        if item is None:
            raise EOFError("stream closed")
        return item


class FakeDevice:
    def __init__(self, *, base_url: str, code: str, name: str, caps: str, inbox: Path,
                 deaf: bool, stderr_path: Path) -> None:
        self.name = name
        self.inbox = inbox
        self._stderr = stderr_path.open("wb")
        command = [
            sys.executable,
            str(REPO / "tests" / "fake_win98_device.py"),
            "--base-url", base_url,
            "--code", code,
            "--name", name,
            "--os", "Win98SE",
            "--caps", caps,
            "--inbox", str(inbox),
            "--poll-interval", "0.1",
        ]
        if deaf:
            command.append("--deaf")
        self.process = subprocess.Popen(
            command,
            cwd=str(REPO),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.reader = LineReader(self.process.stdout)
        try:
            self.ready = self._wait_ready()
        except Exception:
            self.stop()
            raise

    def _wait_ready(self) -> dict[str, Any]:
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            line = self.reader.read(timeout=max(0.1, deadline - time.monotonic()))
            if not line:
                continue
            value = json.loads(line)
            if value.get("ready"):
                return value
        raise AssertionError(f"fake device {self.name!r} did not become ready")

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        try:
            self._stderr.close()
        except OSError:
            pass


class McpClient:
    def __init__(self, data_dir: Path, stderr_path: Path) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONIOENCODING"] = "utf-8"
        self._stderr = stderr_path.open("wb")
        self.process = subprocess.Popen(
            [sys.executable, str(REPO / "dsh98_plugin" / "mcp_server.py"), "--data-dir", str(data_dir)],
            cwd=str(REPO),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        assert self.process.stdin is not None and self.process.stdout is not None
        self.reader = LineReader(self.process.stdout)
        self.lines: list[str] = []
        self._next_id = 1

    def send(self, message: Any) -> None:
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method: str, params: Optional[dict[str, Any]] = None, *, timeout: float = 90.0) -> dict[str, Any]:
        msg_id = self._next_id
        self._next_id += 1
        self.send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"MCP request {method!r} timed out")
            line = self.reader.read(timeout=remaining)
            self.lines.append(line)
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                raise AssertionError(f"MCP stdout pollution (non-JSON line): {line!r}") from exc
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                raise AssertionError(f"invalid JSON-RPC frame on stdout: {line!r}")
            if message.get("id") == msg_id:
                return message
            # Responses for other ids and notifications are not expected here.

    def notify(self, method: str, params: Optional[dict[str, Any]] = None) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def tool(self, name: str, arguments: Optional[dict[str, Any]] = None, *, timeout: float = 90.0) -> tuple[bool, dict[str, Any]]:
        response = self.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
        result = response.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("content"), list):
            raise AssertionError(f"malformed tools/call result: {response}")
        text = result["content"][0].get("text")
        if not isinstance(text, str):
            raise AssertionError("tool result has no text content")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"tool text is not JSON: {text!r}") from exc
        return bool(result.get("isError")), payload

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        try:
            self._stderr.close()
        except OSError:
            pass


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def issue_code(manager: DaemonManager, port: int) -> str:
    return manager.ipc_request("POST", "/ipc/pairing/new", payload={}, port=port)["code"]


def list_devices(manager: DaemonManager, port: int) -> list[dict[str, Any]]:
    return manager.ipc_request("GET", "/ipc/devices", port=port).get("devices", [])


def list_tasks(manager: DaemonManager, port: int, device_id: str) -> list[dict[str, Any]]:
    return manager.ipc_request("GET", f"/ipc/tasks?device_id={quote(device_id)}", port=port).get("tasks", [])


def get_task(manager: DaemonManager, port: int, task_id: str) -> dict[str, Any]:
    return manager.ipc_request("GET", f"/ipc/tasks/{task_id}", port=port)["task"]


def download(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            return int(response.status), {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def test_phase2() -> None:
    section("MCP configuration")
    config_path = REPO / "docs" / "legacy_mcp" / "dsh_mcp_config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    server = config["mcpServers"]["dsh98-bridge"]
    command = str(server["command"])
    check(Path(command).is_file() or shutil.which(command) is not None,
          "docs/legacy_mcp/dsh_mcp_config.json points at a Python executable")
    script = next((str(arg) for arg in server["args"] if Path(str(arg)).name == "mcp_server.py"), "")
    check(bool(script) and (Path(script).is_file() or (REPO / script).is_file()),
          "config launches dsh98_plugin/mcp_server.py")
    check((REPO / "docs" / "legacy_mcp" / "dsh98_mcp_bundle" / "package.json").is_file(),
          "DSH MCP bundle package exists")
    patch_text = (REPO / "docs" / "legacy_mcp" / "dsh98_mcp_bundle" / "cordis.patch.yml").read_text(encoding="utf-8")
    check("transport: stdio" in patch_text and "serverName: dsh98" in patch_text,
          "DSH bundle patch declares a stdio MCP server")

    section("MCP stdio + daemon + simulated devices")
    root = tempfile.mkdtemp(prefix="dsh98-phase2-")
    inbox_normal = Path(root, "device-normal", "inbox")
    inbox_deaf = Path(root, "device-deaf", "inbox")
    inbox_normal.mkdir(parents=True)
    inbox_deaf.mkdir(parents=True)
    manager = DaemonManager(
        root,
        http_port=0,
        udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "0.2"],
        start_timeout=25,
    )
    normal: Optional[FakeDevice] = None
    deaf: Optional[FakeDevice] = None
    client: Optional[McpClient] = None
    try:
        status = manager.ensure_running()
        port = status.http_port

        normal_code = issue_code(manager, port)
        normal = FakeDevice(
            base_url=f"http://127.0.0.1:{port}",
            code=normal_code,
            name="WIN98-NORMAL",
            caps="chat,sys.info,file.download,diag.snapshot",
            inbox=inbox_normal,
            deaf=False,
            stderr_path=Path(root, "normal.stderr.log"),
        )
        deaf_code = issue_code(manager, port)
        deaf = FakeDevice(
            base_url=f"http://127.0.0.1:{port}",
            code=deaf_code,
            name="WIN98-DEAF",
            caps="chat",
            inbox=inbox_deaf,
            deaf=True,
            stderr_path=Path(root, "deaf.stderr.log"),
        )
        check(wait_until(lambda: len(list_devices(manager, port)) >= 2, timeout=8.0),
              "both simulated Win98 devices registered through POST /pair")
        dev_ids = {d["name"]: d["device_id"] for d in list_devices(manager, port)}
        normal_id = dev_ids["WIN98-NORMAL"]
        deaf_id = dev_ids["WIN98-DEAF"]

        client = McpClient(root, Path(root, "mcp.stderr.log"))
        init = client.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "phase2-test", "version": "1.0"},
        }, timeout=30)
        result = init["result"]
        check(result["protocolVersion"] == "2024-11-05", "initialize negotiates MCP protocol version")
        check(result["capabilities"]["tools"]["listChanged"] is False, "initialize advertises tools capability")
        check(result["serverInfo"]["name"] == "dsh98-bridge", "initialize returns serverInfo")
        client.notify("notifications/initialized")
        try:
            client.reader.read(timeout=0.3)
        except queue.Empty:
            check(True, "notifications/initialized produces no JSON-RPC response")
        else:
            raise AssertionError("notifications/initialized produced a response frame")

        tools = client.request("tools/list", {}, timeout=30)["result"]["tools"]
        names = {tool["name"] for tool in tools}
        check(names == {"retro_status", "retro_exec", "retro_push_file"}, "tools/list exposes exactly the three Phase 2 tools")
        for tool in tools:
            check(tool["inputSchema"]["type"] == "object", f"tool {tool['name']} has an object inputSchema")

        is_error, status_payload = client.tool("retro_status", {}, timeout=30)
        check(not is_error and status_payload["ok"], "retro_status succeeds")
        devices = {d["name"]: d for d in status_payload["devices"]}
        check("WIN98-NORMAL" in devices and "WIN98-DEAF" in devices, "retro_status lists both registered devices")
        normal_info = devices["WIN98-NORMAL"]
        check(normal_info["generation"] == "win98", "retro_status reports Win98 generation")
        check("chat" in normal_info["caps"] and "file.download" in normal_info["caps"],
              "retro_status reports declared CAPS")
        check(normal_info["online"] is True and normal_info["heartbeat_age_seconds"] is not None,
              "retro_status reports online/heartbeat state")

        # ---- normal retro_exec ----
        is_error, exec_payload = client.tool("retro_exec", {
            "device_id": normal_id,
            "operation": "chat",
            "args": {"text": "你好 Phase2"},
            "timeout": 5,
        }, timeout=30)
        check(not is_error and exec_payload["ok"], "retro_exec normal chat succeeds")
        check(exec_payload["status"] == "COMPLETED", "retro_exec waits for COMPLETED")
        check("WIN98-ECHO" in exec_payload.get("result", {}).get("reply", ""),
              "retro_exec returns the device's structured result")
        check("你好 Phase2" in exec_payload.get("result", {}).get("reply", ""),
              "retro_exec preserves UTF-8 text through the task result")

        # ---- unsupported capability / unknown operation ----
        before = len(list_tasks(manager, port, normal_id))
        is_error, unsupported = client.tool("retro_exec", {
            "device_id": normal_id,
            "operation": "screen.capture",
            "args": {},
            "timeout": 3,
        }, timeout=30)
        after = len(list_tasks(manager, port, normal_id))
        check(is_error and not unsupported["ok"], "retro_exec rejects an unsupported capability")
        check(unsupported.get("error") in ("OP_NOT_CAPABLE", "CAPABILITY_INVALID"),
              "unsupported capability returns a capability error")
        check(before == after, "unsupported capability creates no task")

        is_error, unknown = client.tool("retro_exec", {
            "device_id": normal_id,
            "operation": "shell.exec",
            "args": {"command": "calc.exe"},
            "timeout": 1,
        }, timeout=30)
        check(is_error and unknown.get("error") == "UNSUPPORTED_OPERATION",
              "free-form shell operation is rejected before task creation")

        # ---- timeout + automatic cancel on a deaf device ----
        is_error, timeout_payload = client.tool("retro_exec", {
            "device_id": deaf_id,
            "operation": "chat",
            "args": {"text": "will timeout"},
            "timeout": 0.6,
        }, timeout=30)
        check(is_error and timeout_payload.get("error") == "TIMEOUT", "retro_exec timeout returns structured TIMEOUT")
        check(timeout_payload.get("timed_out") is True, "retro_exec flags timed_out")
        task_id = timeout_payload.get("task_id")
        check(isinstance(task_id, str) and task_id, "timeout response includes the cancelled task id")
        task = get_task(manager, port, str(task_id))
        check(task["status"] in ("CANCEL_REQUESTED", "CANCELLED"), "timeout automatically cancels the daemon task")

        # ---- retro_push_file ----
        local_file = Path(root, "local-payload.bin")
        payload_bytes = bytes(range(256)) * 256  # 64 KiB
        local_file.write_bytes(payload_bytes)
        expected_sha = hashlib.sha256(payload_bytes).hexdigest()
        expected_crc = f"{zlib.crc32(payload_bytes) & 0xFFFFFFFF:08x}"
        is_error, push_payload = client.tool("retro_push_file", {
            "device_id": normal_id,
            "local_path": str(local_file),
            "remote_name": "hello.bin",
            "overwrite": False,
        }, timeout=90)
        check(not is_error and push_payload["ok"], "retro_push_file completes")
        file_info = push_payload.get("file", {})
        check(file_info.get("sha256") == expected_sha, "retro_push_file reports correct SHA-256")
        check(file_info.get("crc32") == expected_crc, "retro_push_file reports correct CRC32")
        check(file_info.get("path", "").lower() == "inbox\\hello.bin", "retro_push_file targets inbox\\ sandbox")
        delivered = inbox_normal / "hello.bin"
        check(delivered.is_file() and delivered.read_bytes() == payload_bytes,
              "simulated device received the exact file bytes in its inbox")
        served_code, served_headers, served = download(port, "/dl/hello.bin")
        check(served_code == 200 and served == payload_bytes, "daemon /dl serves the staged file")
        check(served_headers.get("x-content-sha256") == expected_sha,
              "daemon /dl advertises SHA-256")
        check(served_headers.get("x-content-crc32") == expected_crc,
              "daemon /dl advertises CRC32")

        # ---- path traversal / sensitive / oversize ----
        is_error, traversal = client.tool("retro_push_file", {
            "device_id": normal_id,
            "local_path": str(local_file),
            "remote_name": "../evil.bin",
            "overwrite": False,
        }, timeout=30)
        check(is_error and str(traversal.get("error", "")).startswith("REMOTE_NAME"),
              "retro_push_file rejects ../ path traversal")
        check(not (inbox_normal.parent / "evil.bin").exists(), "path traversal writes nothing outside inbox")

        is_error, sensitive = client.tool("retro_push_file", {
            "device_id": normal_id,
            "local_path": str(local_file),
            "remote_name": "autoexec.bat",
            "overwrite": True,
        }, timeout=30)
        check(is_error and sensitive.get("error") == "REMOTE_NAME_SENSITIVE",
              "retro_push_file rejects sensitive system filenames")

        oversized = Path(root, "oversized.bin")
        with oversized.open("wb") as handle:
            handle.write(b"x" * (2 * 1024 * 1024 + 1))
        is_error, too_big = client.tool("retro_push_file", {
            "device_id": normal_id,
            "local_path": str(oversized),
            "remote_name": "too-big.bin",
            "overwrite": False,
        }, timeout=30)
        check(is_error and too_big.get("error") == "FILE_TOO_LARGE", "retro_push_file enforces the 2 MiB default ceiling")

        # overwrite=false on an existing share name is rejected; true succeeds.
        is_error, existing = client.tool("retro_push_file", {
            "device_id": normal_id,
            "local_path": str(local_file),
            "remote_name": "hello.bin",
            "overwrite": False,
        }, timeout=30)
        check(is_error and existing.get("error") == "SHARE_EXISTS", "overwrite=false rejects an existing share file")
        is_error, replaced = client.tool("retro_push_file", {
            "device_id": normal_id,
            "local_path": str(local_file),
            "remote_name": "hello.bin",
            "overwrite": True,
        }, timeout=90)
        check(not is_error and replaced.get("ok"), "overwrite=true replaces an existing file")

        # ---- stdout purity / lifecycle ----
        check(all(isinstance(json.loads(line), dict) for line in client.lines),
              "stdout contains only JSON-RPC frames (no log pollution)")
        ping = client.request("ping", {}, timeout=10)
        check(ping["result"] == {}, "ping returns an empty result")
        shutdown = client.request("shutdown", {}, timeout=10)
        check(shutdown.get("result") is None, "shutdown returns null")
        if not wait_until(lambda: client.process.poll() is not None, timeout=8.0):
            raise AssertionError("MCP server did not exit after shutdown")
        check(client.process.returncode == 0, "MCP server exits cleanly after shutdown")
        try:
            client._stderr.close()
        except OSError:
            pass
        stderr_text = Path(root, "mcp.stderr.log").read_text(encoding="utf-8", errors="replace")
        check("MCP adapter started" in stderr_text, "MCP diagnostics go to stderr")
        check(not any("MCP adapter started" in line for line in client.lines),
              "startup diagnostics never appear on the JSON-RPC stdout channel")

        # Ensure no unexpected response was emitted for notifications.
        check(len(client.lines) >= 10, "MCP produced the expected response frames")
    finally:
        if client is not None:
            try:
                client.stop()
            except Exception:
                pass
        if normal is not None:
            normal.stop()
        if deaf is not None:
            deaf.stop()
        try:
            manager.stop()
        except Exception:
            pass
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    global FAIL
    started = time.time()
    try:
        test_phase2()
    except Exception:
        FAIL += 1
        print("\nFAILED in test_phase2:")
        traceback.print_exc()
    elapsed = time.time() - started
    print("\n" + "=" * 64)
    print(f"Phase 2 acceptance: {CHECK_COUNT} checks, {FAIL} failed in {elapsed:.1f}s")
    print("=" * 64)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
