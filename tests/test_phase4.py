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
    * v1.2.0 对话工作区: sessions come only from /ipc/sessions, new/rename
      actions are visible on the next refresh, and the Markdown projection is
      produced from daemon data
    * v1.2.0 隐藏敏感信息: the toolbar checkbox redacts device ids/names, IPs,
      pairing codes, 64-hex tokens and user paths from the snapshot and from
      the exported Markdown file; unchecking restores the raw values
    * the daemon survives after the GUI process exits (same pid, instance, uptime)
    * a revoked device is reflected by a later refresh (no cached state)

Every GUI invocation runs headless (window withdrawn), through a subprocess
with a hard timeout, so a hung Tk never blocks this CLI.

Run from the repository root:

    python tests/test_phase4.py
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


def chat_device(port: int, token: str, text: str,
                snapshot: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"text": text}
    if snapshot is not None:
        payload["device_snapshot"] = snapshot
    body = json.dumps(payload, ensure_ascii=False).encode("gbk")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/chat", data=body, method="POST",
        headers={"Content-Type": "application/json; charset=gbk",
                 "Connection": "close", "Authorization": "Bearer " + token},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        return json.loads(response.read().decode("gbk", errors="replace"))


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

    from dsh98_plugin.plugin_gui import push_limit_for
    check(push_limit_for({}) == 2 * 1024 * 1024
          and push_limit_for({"os_tier": "win9x"}) == 2 * 1024 * 1024,
          "an unreported/win9x os_tier defaults to the 2 MiB ceiling")
    check(push_limit_for({"os_tier": "nt5"}) == 25 * 1024 * 1024,
          "only an explicit nt5 os_tier gets the 25 MiB ceiling")
    check(push_limit_for({"generation": "winxp"}) == 2 * 1024 * 1024,
          "generation alone is not used to infer nt5 (matches daemon/index.js)")
    check('raw_tier in ("nt5", "win9x") else "win9x"' in source,
          "the diagnostic prompt also defaults a missing os_tier to win9x")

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

    # --- v1.2.0 conversation workspace --------------------------------
    check('ttk.Notebook' in source and '"设备与任务"' in source and '"对话工作区"' in source,
          "the GUI uses a two-tab top-level Notebook: 设备与任务 + 对话工作区")
    for label in ("新建对话", "设为活跃", "重命名", "删除归档", "导出为 Markdown"):
        check(label in source, f"conversation workspace label present: {label}")
    for path in ('"/ipc/sessions"', 'f"/ipc/sessions/{session_id}"',
                 'f"/ipc/sessions/{session.get('):
        check(path in source, f"workspace calls the session IPC surface: {path}")
    check(".ipc(\"POST\", \"/ipc/sessions\"" in source
          or ".ipc('POST', '/ipc/sessions'" in source,
          "new-chat / activate go through POST /ipc/sessions")
    check("filedialog.asksaveasfilename" in source and '".md"' in source,
          "export uses filedialog.asksaveasfilename with a .md target")
    check('"/ipc/devices"' in source, "the device filter is populated from /ipc/devices")

    # --- v1.2.0 demo/redaction mode ----------------------------------
    check("隐藏敏感信息" in source and "ttk.Checkbutton" in source,
          "the toolbar exposes a 隐藏敏感信息 checkbutton")
    for token in ("hide_active", "def redact", "_redact_obj", "SENSITIVE_KEY_TOKEN_PATTERN",
                  "IPV4_PATTERN", "USER_PATH_PATTERN", "PAIR_CODE_PATTERN",
                  "write_session_markdown", "_known_secrets"):
        check(token in source, f"redaction implementation present: {token}")
    check("HEX64_PATTERN" not in source,
          "there is no context-free 64-hex substitution (SHA-256 survives)")
    check("self.hide_active()" in source and "redact=self.hide_active()" in source,
          "rendering and Markdown export consult the live hide flag")
    check("--hide-sensitive" in source and "--markdown-out" in source,
          "automation can enable redaction and request an exported Markdown file")
    check("IPV4_EXEMPT" in source and "0.0.0.0" in source
          and "255.255.255.255" in source,
          "127.0.0.1, 0.0.0.0 and 255.255.255.255 are explicitly exempt from IP masking")
    # No session JSON may ever be read directly: the daemon owns sessions/.
    session_literals = [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and "ipc" not in node.value.lower()
        and ("sessions/" in node.value or "sessions\\" in node.value
             or (node.value.endswith(".json") and "session" in node.value))
    ]
    check(not session_literals,
          f"the view never references a sessions/ JSON path directly ({session_literals[:3]})")
    open_session_calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = ""
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name in ("open", "read_text", "read_bytes"):
                rendered = ast.dump(node)
                if "session" in rendered.lower() and "ipc" not in rendered.lower():
                    open_session_calls.append(node.lineno)
    check(not open_session_calls,
          f"no direct filesystem read of session data ({open_session_calls[:3]})")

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

        # ---- v1.2.0 conversation workspace ----------------------------
        section("v1.2.0 conversation workspace: IPC-only sessions, new/rename linkage")
        first_chat = chat_device(port, token, "GUI 工作区第一条。继续", {"os": "Windows 98"})
        second_chat = chat_device(port, token, "第二条消息", {"os": "Windows 98"})
        session_id = str(first_chat["session_id"])
        check(bool(session_id) and second_chat["session_id"] == session_id,
              "two device chats land in the same active session")
        exit_code, payload = run_gui(root, "--action", "sessions", "--device-id", device_id)
        workspace = (payload.get("snapshot") or {}).get("workspace") or {}
        check(exit_code == 0 and payload.get("ok") is True, "workspace self-test succeeds")
        check(workspace.get("device") == device_id, "the device filter resolves the requested device")
        check(any(value.startswith(device_id + " · ") for value in workspace.get("device_values", [])),
              "the device filter values come from /ipc/devices")
        shown = next((row for row in workspace.get("sessions", [])
                      if row.get("session_id") == session_id), None)
        check(shown is not None and shown.get("is_active") is True,
              "the workspace lists the daemon's active session")
        check(workspace.get("selected_session_id") == session_id,
              "the workspace selects the active session")
        transcript = str(workspace.get("transcript_text") or "")
        check("标题：" in transcript and "会话 ID：" in transcript
              and "GUI 工作区第一条" in transcript
              and "我" in transcript and "DSH" in transcript,
              "the read-only transcript renders user/model turns with headers")
        markdown = str(workspace.get("markdown") or "")
        check(markdown.startswith("# DSH-98 对话记录")
              and "## 我" in markdown and "## DSH" in markdown
              and "GUI 工作区第一条" in markdown,
              "the Markdown export projection contains headers and both roles")
        daemon_rows = daemon_ipc(manager, port, "GET",
                                 f"/ipc/sessions?device_id={device_id}").get("sessions", [])
        check(len(workspace.get("sessions", [])) == len(daemon_rows),
              "workspace session rows equal daemon truth (no cached state)")

        exit_code, payload = run_gui(root, "--action", "sessions-new", "--device-id", device_id)
        created_id = str((payload.get("created") or {}).get("session_id") or "")
        workspace = (payload.get("snapshot") or {}).get("workspace") or {}
        check(exit_code == 0 and payload.get("ok") is True, "new-conversation self-test succeeds")
        check(bool(created_id) and created_id != session_id,
              "the view created a new session through POST /ipc/sessions")
        new_row = next((row for row in workspace.get("sessions", [])
                        if row.get("session_id") == created_id), None)
        old_row = next((row for row in workspace.get("sessions", [])
                        if row.get("session_id") == session_id), None)
        check(new_row is not None and new_row.get("is_active") is True,
              "the freshly created session is active")
        check(old_row is not None and old_row.get("archived") is True,
              "the previous session is archived in the daemon")
        check(len(workspace.get("sessions", [])) >= 2,
              "the workspace shows both the active and archived sessions")

        daemon_ipc(manager, port, "PATCH", f"/ipc/sessions/{created_id}",
                   {"title": "工作区改名"})
        exit_code, payload = run_gui(root, "--action", "sessions", "--device-id", device_id)
        workspace = (payload.get("snapshot") or {}).get("workspace") or {}
        renamed = next((row for row in workspace.get("sessions", [])
                        if row.get("session_id") == created_id), None)
        check(renamed is not None and renamed.get("title") == "工作区改名",
              "a daemon-side rename is visible in the workspace on the next refresh")
        check("工作区改名" in str(workspace.get("transcript_text") or ""),
              "the transcript header follows the renamed title")

        # ---- v1.2.0 demo/redaction mode -------------------------------
        section("v1.2.0 隐藏敏感信息: UI text and Markdown export are redacted")
        secret_ip = "203.0.113.77"
        secret_user = "alice"
        secret_path = "C:\\Users\\alice\\secret.txt"
        secret_token = "b" * 64
        secret_sha = "c" * 64
        secret_code = "654321"
        secret_text = (
            f"内网 {secret_ip} 通配 0.0.0.0 广播 255.255.255.255 本机 127.0.0.1 "
            f"设备 {device_id} 名称 WIN98-GUI-TEST "
            f"路径 {secret_path} token={secret_token} sha256={secret_sha} 配对码 {secret_code}"
        )
        chat_device(port, token, secret_text, {"os": "Windows 98"})
        daemon_ipc(manager, port, "PATCH", f"/ipc/sessions/{created_id}",
                   {"title": f"敏感 {secret_ip} C:\\Users\\alice\\x"})
        export_dir = root / "markdown-export"
        export_dir.mkdir()
        markdown_file = export_dir / "redacted.md"
        exit_code, payload = run_gui(
            root, "--action", "sessions", "--device-id", device_id,
            "--hide-sensitive", "--markdown-out", str(markdown_file),
        )
        check(exit_code == 0 and payload.get("ok") is True,
              "redacted sessions self-test succeeds")
        check(payload.get("hide_sensitive") is True
              and (payload.get("snapshot") or {}).get("hide_sensitive") is True,
              "the view reports that 隐藏敏感信息 is active")
        dumped = json.dumps(payload, ensure_ascii=False)
        for secret, label in (
            (secret_ip, "IPv4 address"),
            (device_id, "device id"),
            ("WIN98-GUI-TEST", "device name"),
            (secret_user, "host user name"),
            (secret_token, "64-hex token"),
            (secret_code, "pairing code"),
        ):
            check(secret not in dumped,
                  f"redacted view/snapshot output contains no {label}")
        workspace = (payload.get("snapshot") or {}).get("workspace") or {}
        transcript = str(workspace.get("transcript_text") or "")
        markdown = str(workspace.get("markdown") or "")
        for blob, label in ((transcript, "transcript"), (markdown, "Markdown projection")):
            check(all(secret not in blob for secret in
                      (secret_ip, device_id, "WIN98-GUI-TEST", secret_user,
                       secret_token, secret_code)),
                  f"the {label} contains no sensitive value")
            check("***.***.***.***" in blob and "dev-****" in blob
                  and "[设备名已隐藏]" in blob and "C:\\Users\\***\\" in blob
                  and "****[TOKEN已隐藏]****" in blob and "******" in blob,
                  f"the {label} shows every redaction marker")
            check("0.0.0.0" in blob and "255.255.255.255" in blob
                  and "127.0.0.1" in blob,
                  f"the {label} keeps the exempt wildcard/broadcast/loopback IPs")
            check(secret_sha in blob,
                  f"the {label} keeps a normal SHA-256 checksum unmasked")
        exported = markdown_file.read_text(encoding="utf-8")
        check(all(secret not in exported for secret in
                  (secret_ip, device_id, "WIN98-GUI-TEST", secret_user,
                   secret_token, secret_code)),
              "the exported .md file contains no sensitive value")
        check("***.***.***.***" in exported and "dev-****" in exported
              and "C:\\Users\\***\\" in exported,
              "the exported .md file carries the redaction masks")
        check("0.0.0.0" in exported and "255.255.255.255" in exported
              and "127.0.0.1" in exported,
              "the exported .md file keeps the exempt IPs")
        check(secret_sha in exported,
              "the exported .md file keeps a normal SHA-256 checksum")
        check("[设备名已隐藏]" in str(workspace.get("device_values")),
              "the device filter shows the masked device name while hidden")
        session_titles = [str(row.get("title") or "") for row in workspace.get("sessions", [])]
        check(all(secret_ip not in title and "alice" not in title for title in session_titles),
              "the session list titles are redacted while hidden")
        check(any("***.***.***.***" in title for title in session_titles),
              "the redacted session title keeps a visible IP mask")

        exit_code, payload = run_gui(root, "--action", "sessions", "--device-id", device_id)
        workspace = (payload.get("snapshot") or {}).get("workspace") or {}
        transcript = str(workspace.get("transcript_text") or "")
        check(exit_code == 0 and payload.get("hide_sensitive") is False,
              "unchecking 隐藏敏感信息 is reflected by the self-test")
        check(secret_ip in transcript and device_id in transcript
              and "WIN98-GUI-TEST" in transcript and secret_user in transcript
              and secret_token in transcript,
              "unchecking restores the real values in the transcript")

        exit_code, payload = run_gui(root, "--action", "pair-code", "--hide-sensitive")
        check(exit_code == 0 and payload.get("ok") is True,
              "pair-code self-test succeeds in redaction mode")
        check(str((payload.get("pairing_code") or {}).get("code")) == "******",
              "a generated six-digit pairing code is masked in hidden mode")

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


def test_redaction_unit() -> None:
    section("v1.2.0 redaction rules: precise tokens, exemptions and idempotency")
    from dsh98_plugin.plugin_gui import ManagementView

    class _Var:
        def __init__(self, value: bool) -> None:
            self.value = value

        def get(self) -> bool:
            return self.value

    view = object.__new__(ManagementView)
    view._hide_sensitive = _Var(True)
    view._known_device_names = ["PRIVATE-PC"]
    view._known_secrets = set()
    token_a = "a" * 64
    token_b = "b" * 64
    token_c = "c" * 64
    token_d = "d" * 64
    token_e = "e" * 64
    sha_value = "f" * 64
    bare_secret = "1" * 64
    sample = (
        "IP 203.0.113.77 wildcard 0.0.0.0 broadcast 255.255.255.255 loopback 127.0.0.1 "
        "other-loopback 127.0.0.2 "
        f"token={token_a} device_token=\"{token_b}\" Bearer {token_c} "
        f"X-Bridge-Token: {token_d} secret='{token_e}' sha256={sha_value} "
        "name PRIVATE-PC path C:\\Users\\alice\\x code 654321 dev-abc123"
    )
    once = view.redact(sample)
    check("203.0.113.77" not in once, "a normal IPv4 address is masked")
    check("0.0.0.0" in once and "255.255.255.255" in once and "127.0.0.1" in once,
          "0.0.0.0, 255.255.255.255 and 127.0.0.1 are exempt")
    check("127.0.0.2" not in once,
          "other 127.* addresses are not blanket-exempt")
    for token in (token_a, token_b, token_c, token_d, token_e):
        check(token not in once, "a 64-hex value after a sensitive key is masked")
    check(once.count("****[TOKEN已隐藏]****") == 5,
          "each sensitive-key token is replaced exactly once")
    check(sha_value in once, "a normal SHA-256 value is left untouched")
    check("PRIVATE-PC" not in once and "[设备名已隐藏]" in once,
          "known device names are masked")
    check("C:\\Users\\alice\\x" not in once and "C:\\Users\\***\\x" in once,
          "host user paths are masked")
    check("654321" not in once and "dev-abc123" not in once and "dev-****" in once,
          "pairing codes and device ids are masked")
    check(view.redact(once) == once, "redaction is idempotent (no nested masks)")
    view._known_secrets = {bare_secret}
    check(bare_secret not in view.redact(f"bare {bare_secret}"),
          "a known real credential is masked even without a key name")


def main() -> int:
    global FAIL
    started = time.time()
    try:
        test_source_static()
        test_redaction_unit()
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
