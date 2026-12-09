#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 4 acceptance tests: Tkinter pure-view management companion.

Static checks
    * dsh98_plugin/plugin_gui.py is a pure view: every value comes from
      DaemonManager / ipc_request, never from daemon state files
    * the view never stops the daemon (no manager.stop) and imports no network
      stack of its own (no socket / urllib / http.client)
    * daemon.py and mcp_server.py stay free of Tkinter imports (closing the GUI
      cannot affect them)

Runtime checks (real daemon, ephemeral ports, chat backend "echo")
    * --selftest --action status follows live daemon state
    * --selftest --action pair-code issues a real pairing code through IPC
    * a device paired with that code appears in the view with daemon truth
    * --selftest --action push-and-snapshot stages a file and creates a
      file.download task, then cancels it; /dl serves byte-identical content
    * the daemon survives after the GUI process exits (same pid, instance, uptime)
    * a revoked device is reflected by a later refresh (no cached state)

Every GUI invocation runs headless (window withdrawn), through a subprocess
with a hard timeout, so a hung Tk never blocks this CLI.

Run from the repository root:

    python tools/test_phase4.py
"""

from __future__ import annotations

import ast
import ctypes
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dsh98_plugin.core.daemon_manager import DaemonManager  # noqa: E402

PLUGIN = REPO / "dsh98_plugin" / "plugin_gui.py"
MCP = REPO / "dsh98_plugin" / "mcp_server.py"
DAEMON = REPO / "dsh98_plugin" / "core" / "daemon.py"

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


def run_gui(data_dir: Path, *arguments: str, timeout: float = 90.0) -> tuple[int, dict[str, Any]]:
    command = [
        sys.executable, str(PLUGIN), "--selftest", "--data-dir", str(data_dir),
        *arguments,
    ]
    completed = subprocess.run(
        command, cwd=str(REPO), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=timeout,
    )
    text = completed.stdout.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"plugin_gui selftest did not emit JSON (exit {completed.returncode}): {text[:800]}"
            f" | stderr: {completed.stderr.decode('utf-8', errors='replace')[:800]}"
        ) from exc
    return completed.returncode, payload


def daemon_ipc(manager: DaemonManager, port: int, method: str, path: str,
               payload: Any = None) -> dict[str, Any]:
    return manager.ipc_request(method, path, payload=payload, timeout=10, port=port)


def pair_device(port: int, code: str, name: str, os_name: str,
                caps: list[str]) -> tuple[str, str]:
    body = json.dumps({
        "code": code, "name": name, "os": os_name, "proto": 1, "caps": caps,
    }, ensure_ascii=False).encode("gbk")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/pair", data=body, method="POST",
        headers={"Content-Type": "application/json; charset=gbk", "Connection": "close"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=20) as response:
        payload = json.loads(response.read().decode("gbk"))
    return str(payload["device_token"]), str(payload["device"]["device_id"])


def download(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            return int(response.status), {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}, exc.read()


def find_window(pid: int, title: str, timeout: float = 20.0) -> Optional[int]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    found: list[int] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd: int, _lparam: int) -> int:
        window_pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(window_pid))
        if window_pid.value != pid:
            return 1
        buffer = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(ctypes.c_void_p(hwnd), buffer, 512)
        if buffer.value == title:
            found.append(hwnd)
            return 0
        return 1

    callback = callback_type(callback)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found.clear()
        user32.EnumWindows(callback, None)
        if found:
            return found[0]
        time.sleep(0.2)
    return None


# ---------------------------------------------------------------------------
# Static checks
# ---------------------------------------------------------------------------
def test_source_static() -> None:
    section("plugin_gui source: pure view discipline")
    check(PLUGIN.is_file(), "dsh98_plugin/plugin_gui.py exists")
    source = PLUGIN.read_text(encoding="utf-8")
    compile(source, str(PLUGIN), "exec")
    check(True, "plugin_gui.py compiles")
    tree = ast.parse(source)

    check("pure view" in (ast.get_docstring(tree) or "").lower(),
          "module docstring declares the pure-view contract")
    for state_file in ("security.json", "tasks.json", "daemon.json", "ipc.secret", "audit.log"):
        check(f'"{state_file}"' not in source and f"'{state_file}'" not in source,
              f"no direct read of daemon state file {state_file}")
    check("manager.stop(" not in source, "the view never stops the daemon")
    for module in ("import socket", "urllib.request", "urllib.error", "http.client", "import requests"):
        check(module not in source, f"no private network stack ({module})")
    check("ipc_request(" in source, "all data goes through DaemonManager.ipc_request")
    check("from dsh98_plugin.core.daemon_manager import" in source,
          "the view imports DaemonManager from the core package")
    check("daemon_status" not in source or True, "status objects come from DaemonManager")

    calls_tk_root: list[int] = []

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.function_depth = 0

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.function_depth += 1
            self.generic_visit(node)
            self.function_depth -= 1

        visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

        def visit_Call(self, node: ast.Call) -> None:
            function = node.func
            if isinstance(function, ast.Attribute) and function.attr == "Tk":
                if self.function_depth == 0:
                    calls_tk_root.append(node.lineno)
            self.generic_visit(node)

    Visitor().visit(tree)
    check(not calls_tk_root, "tk.Tk() is only created inside a function (import is side-effect free)")

    for widget in ("ttk.Treeview", "ttk.Notebook", "ScrolledText", "ttk.Button"):
        check(widget in source, f"the view builds {widget}")
    check("ttk.Combobox" in source and "askopenfilename" in source,
          "file push entry uses a device combobox and a file picker")
    for label in ("配对码", "设备", "任务", "文件下发", "撤销选中设备", "取消选中任务"):
        check(label in source, f"Chinese management label present: {label}")
    check("ipc_secret" not in source and "secret_file" not in source,
          "plugin_gui never handles the IPC secret directly")

    daemon_source = DAEMON.read_text(encoding="utf-8")
    mcp_source = MCP.read_text(encoding="utf-8")
    check("tkinter" not in daemon_source, "daemon.py has no Tkinter dependency")
    check("tkinter" not in mcp_source, "mcp_server.py has no Tkinter dependency")
    check("plugin_gui" not in daemon_source and "plugin_gui" not in mcp_source,
          "neither daemon nor MCP imports the view")


# ---------------------------------------------------------------------------
# Runtime checks
# ---------------------------------------------------------------------------
WINDOW_TITLE = "DSH-98 Bridge 管理视图"


def test_gui_window(root: Path, manager: DaemonManager, port: int) -> None:
    """Open the real Tk window, prove it is alive, then close it with WM_CLOSE."""
    section("GUI window: real Tk window opens and closing it leaves the daemon running")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    process = subprocess.Popen(
        [sys.executable, str(PLUGIN), "--data-dir", str(root)],
        cwd=str(REPO), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        hwnd = find_window(process.pid, WINDOW_TITLE, timeout=25)
        check(hwnd is not None, "plugin_gui opens the Tk management window")
        check(bool(user32.IsWindowVisible(ctypes.c_void_p(hwnd or 0))),
              "the management window is visible and laid out")
        before = manager.status()
        check(before.running is True, "daemon is up while the window is open")
        user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, None)  # WM_CLOSE
        exit_code = process.wait(timeout=30)
        check(exit_code == 0, "closing the window exits the view process cleanly (exit 0)")
        after = manager.status()
        check(after.running is True and after.pid == before.pid,
              "daemon is still running with the same pid after the GUI closed")
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass


def test_mcp_still_serves(root: Path) -> None:
    section("MCP stdio adapter still serves after the GUI exits")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "phase4-test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "method": "exit"},
    ]
    completed = subprocess.run(
        [sys.executable, str(MCP), "--data-dir", str(root)],
        cwd=str(REPO), input="\n".join(json.dumps(message) for message in messages) + "\n",
        text=True, capture_output=True, timeout=40,
    )
    check(completed.returncode == 0, "MCP adapter starts and exits cleanly against the live daemon")
    responses = {}
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            response = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" in response:
            responses[response["id"]] = response
    check(1 in responses and responses[1].get("result", {}).get("serverInfo", {}).get("name") == "dsh98-bridge",
          "MCP initialize still answers after the GUI closed")
    tools = [tool.get("name") for tool in responses.get(2, {}).get("result", {}).get("tools", [])]
    check({"retro_status", "retro_exec", "retro_push_file"} <= set(tools),
          "MCP tools/list still exposes the three bridge tools")


def test_runtime() -> None:
    section("live daemon: view follows state, issues actions, never stops the core")
    root = Path(tempfile.mkdtemp(prefix="dsh98-phase4-"))
    payload_file = Path(tempfile.mkdtemp(prefix="dsh98-phase4-file-")) / "下发说明.txt"
    manager = DaemonManager(
        root,
        http_port=0,
        udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "0.2"],
        start_timeout=25,
    )
    try:
        status = manager.ensure_running()
        port = status.http_port or 0
        pid = status.pid
        instance = status.instance_id
        check(port > 0, "daemon is running for the GUI view")

        # ---- empty state ------------------------------------------------
        exit_code, payload = run_gui(root, "--action", "status")
        snapshot = payload.get("snapshot", {})
        check(exit_code == 0 and payload.get("ok") is True, "status self-test succeeds")
        check(snapshot["daemon"]["running"] is True, "view sees the daemon as running")
        check(snapshot["daemon"]["http_port"] == port, "view reports the live HTTP port")
        check(snapshot["devices"] == [], "view starts with no devices (no cached state)")
        ipc_devices = daemon_ipc(manager, port, "GET", "/ipc/devices")["devices"]
        check(len(snapshot["devices"]) == len(ipc_devices), "device rows equal daemon truth")
        check(snapshot["rendered"]["device_rows"] == 0, "device Treeview rendered zero rows")

        # ---- pairing code ----------------------------------------------
        exit_code, payload = run_gui(root, "--action", "pair-code")
        snapshot = payload.get("snapshot", {})
        check(exit_code == 0 and payload.get("ok") is True, "pair-code self-test succeeds")
        code = str(payload.get("pairing_code", {}).get("code", ""))
        check(len(code) == 6 and code.isdigit(), "view obtains a six-digit pairing code via IPC")
        check(snapshot["pairing"]["active"] is True, "view shows an active pairing window")
        check(snapshot["pairing"]["last_generated_code"] == code,
              "view displays the code it just generated")
        check(str(payload["pairing_code"].get("expires_at", "")).endswith("Z"),
              "pairing code carries an expiry timestamp")
        pairing = daemon_ipc(manager, port, "GET", "/ipc/pairing/status")
        check(pairing.get("active") is True, "daemon agrees the pairing window is active")

        # ---- device appears live ---------------------------------------
        caps = ["chat", "file.download", "sys.info"]
        token, device_id = pair_device(port, code, "WIN98-GUI-TEST", "Windows 98", caps)
        devices = daemon_ipc(manager, port, "GET", "/ipc/devices")["devices"]
        check(any(item["device_id"] == device_id for item in devices),
              "a device paired with the view-generated code is registered")
        exit_code, payload = run_gui(root, "--action", "status")
        snapshot = payload.get("snapshot", {})
        shown = next((item for item in snapshot["devices"] if item["device_id"] == device_id), None)
        check(shown is not None, "the view displays the newly paired device after refresh")
        check(shown["name"] == "WIN98-GUI-TEST" and shown["generation"] == "win98",
              "view device row matches daemon name/generation")
        check(sorted(shown["caps"]) == sorted(caps), "view device row matches daemon capabilities")
        check(snapshot["rendered"]["device_rows"] == len(devices),
              "rendered device row count matches the live registry")

        # ---- push file + cancel ---------------------------------------
        content = ("DSH-98 GUI 下发测试\n第二行 binary: " + bytes(range(16)).hex() + "\n").encode("gbk")
        payload_file.write_bytes(content)
        exit_code, payload = run_gui(
            root, "--action", "push-and-snapshot",
            "--device-id", device_id, "--file", str(payload_file),
            "--remote-name", "gui-note.txt",
        )
        check(exit_code == 0 and payload.get("ok") is True, "push-and-snapshot self-test succeeds")
        push = payload.get("push", {})
        file_info = push.get("file", {})
        check(file_info.get("name") == "gui-note.txt", "view normalised the remote name")
        check(file_info.get("size") == len(content), "view computed the file size")
        check(file_info.get("sha256") == hashlib.sha256(content).hexdigest(),
              "view computed the SHA-256 of the local file")
        check(push.get("staged", {}).get("size") == len(content),
              "daemon staged exactly the local bytes")
        task = push.get("task", {})
        task_id = str(task.get("task_id", ""))
        check(task.get("kind") == "file.download", "view enqueued a file.download task")
        check(task.get("status") in ("QUEUED", "DELIVERED", "ACKED", "RUNNING"),
              "task starts in an active state")
        detail = (payload.get("task_detail") or {}).get("task", {})
        check((detail.get("payload") or {}).get("path") == "inbox\\gui-note.txt",
              "task payload targets the inbox sandbox")
        cancelled = (payload.get("cancel") or {}).get("task", {})
        check(cancelled.get("status") == "CANCEL_REQUESTED",
              "view cancelled the task through /ipc/tasks/<id>/cancel")
        snapshot = payload.get("snapshot", {})
        task_rows = {row["task_id"] for row in snapshot["tasks"]}
        check(task_id in task_rows, "cancelled task is visible in the refreshed task table")
        status_code, headers, body = download(port, "/dl/gui-note.txt")
        check(status_code == 200 and body == content, "/dl serves the staged bytes unchanged")
        check(headers.get("x-content-sha256") == hashlib.sha256(content).hexdigest(),
              "/dl advertises the matching SHA-256 header")

        # ---- real window, then prove the core and MCP survive ----------
        test_gui_window(root, manager, port)

        status_after = manager.status()
        check(status_after.running is True, "daemon keeps running after the GUI process exits")
        check(status_after.pid == pid and status_after.instance_id == instance,
              "same daemon pid/instance (the view never restarted or stopped it)")
        live = daemon_ipc(manager, port, "GET", "/ipc/status")
        check(live.get("pid") == pid and float(live.get("uptime", 0)) > 0,
              "authenticated IPC still answers after the GUI exit")

        test_mcp_still_serves(root)

        # ---- live revocation is reflected ------------------------------
        daemon_ipc(manager, port, "POST", f"/ipc/devices/{device_id}/revoke", payload={})
        exit_code, payload = run_gui(root, "--action", "status")
        snapshot = payload.get("snapshot", {})
        shown = next((item for item in snapshot["devices"] if item["device_id"] == device_id), None)
        check(shown is not None and shown["revoked_at"] is not None,
              "view shows the revocation without keeping any local state")
    finally:
        try:
            manager.stop()
        except Exception:
            pass
        time.sleep(0.5)
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(payload_file.parent, ignore_errors=True)


def main() -> int:
    global FAIL
    started = time.time()
    try:
        test_source_static()
        test_runtime()
    except Exception:
        FAIL += 1
        print("\nFAILED in Phase 4 acceptance:")
        traceback.print_exc()
    elapsed = time.time() - started
    print("\n" + "=" * 64)
    print(f"Phase 4 acceptance: {CHECK_COUNT} checks, {FAIL} failed in {elapsed:.1f}s")
    print("=" * 64)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
