#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH-98 Bridge - Tkinter management view (Phase 4).

This module is a **pure view**.  It owns no device registry, no task table and
no pairing state:

* every device, task and pairing value rendered here is fetched on demand from
  the daemon through :class:`DaemonManager` and its loopback ``/ipc`` surface
  (protected by ``IPC_SECRET``);
* management buttons only forward the same IPC calls a human would make
  through the MCP adapter; nothing is cached across refreshes;
* closing the window never stops the daemon and never touches the MCP stdio
  server - the process simply exits.

Run:

    python dsh98_plugin/plugin_gui.py                 # open the window
    python dsh98_plugin/plugin_gui.py --auto-start    # start the daemon first

Headless self-test (used by ``tools/test_phase4.py``; prints JSON, exits):

    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> --action status
    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> --action pair-code
    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> \
        --action push-and-snapshot --device-id <id> --file <path> --remote-name <name>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from dsh98_plugin.core import security as sec
from dsh98_plugin.core.daemon_manager import DaemonError, DaemonManager, DaemonStatus

WINDOW_TITLE = "DSH-98 Bridge 管理视图"
REFRESH_INTERVAL_MS = 2000
ONLINE_WINDOW_SECONDS = 90.0
MAX_PUSH_BYTES = 2 * 1024 * 1024
TASK_STATUS_FILTERS = (
    "全部", "QUEUED", "DELIVERED", "ACKED", "RUNNING",
    "CANCEL_REQUESTED", "COMPLETED", "FAILED", "CANCELLED", "EXPIRED",
)


# ---------------------------------------------------------------------------
# Pure helpers (presentation only)
# ---------------------------------------------------------------------------
def parse_iso(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def format_iso(value: Any) -> str:
    parsed = parse_iso(value)
    if parsed is None:
        return str(value or "-")
    local = parsed.astimezone()
    return local.strftime("%m-%d %H:%M:%S")


def seconds_since(value: Any) -> Optional[float]:
    parsed = parse_iso(value)
    if parsed is None:
        return None
    return (datetime.now(timezone.utc) - parsed).total_seconds()


def online_label(last_seen: Any, revoked_at: Any) -> str:
    if revoked_at:
        return "已撤销"
    elapsed = seconds_since(last_seen)
    if elapsed is None:
        return "未知"
    return "在线" if elapsed <= ONLINE_WINDOW_SECONDS else f"离线 {int(elapsed)}s"


def short_list(values: Any, limit: int = 6) -> str:
    if not values:
        return "-"
    items = [str(item) for item in values]
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" +{len(items) - limit}"


# ---------------------------------------------------------------------------
# View
# ---------------------------------------------------------------------------
class ManagementView:
    """Tkinter widgets bound to daemon IPC; holds presentation state only."""

    def __init__(
        self,
        manager: DaemonManager,
        *,
        root: Optional[tk.Tk] = None,
        refresh_interval_ms: int = REFRESH_INTERVAL_MS,
    ) -> None:
        self.manager = manager
        self.root = root
        self.refresh_interval_ms = max(500, int(refresh_interval_ms))
        self._built = False
        self._tick_handle: Optional[str] = None
        self._auto_refresh: Optional[tk.BooleanVar] = None
        self._status: Optional[DaemonStatus] = None
        self._status_text = "尚未刷新"
        self._last_error = ""
        self._pairing: dict[str, Any] = {}
        self._last_code = ""
        self._last_code_expires = ""
        self._device_rows: list[str] = []
        self._task_rows: list[str] = []
        self._tasks_filtered: list[dict[str, Any]] = []
        self._devices_shown: list[dict[str, Any]] = []
        self._devices: list[dict[str, Any]] = []
        self._task_detail_id = ""

    # -- construction ---------------------------------------------------
    def build(self) -> tk.Tk:
        if self._built:
            assert self.root is not None
            return self.root
        if self.root is None:
            self.root = tk.Tk()
        self._auto_refresh = tk.BooleanVar(master=self.root, value=True)
        self.root.title(WINDOW_TITLE)
        self.root.geometry("980x620")
        self.root.minsize(780, 520)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._build_toolbar()
        self._build_notebook()
        self._build_status_bar()
        self._built = True
        return self.root

    def _build_toolbar(self) -> None:
        assert self.root is not None
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side="top", fill="x")
        self.start_button = ttk.Button(bar, text="启动/检测 daemon", command=self._on_start)
        self.start_button.pack(side="left")
        self.refresh_button = ttk.Button(bar, text="立即刷新", command=self._on_refresh)
        self.refresh_button.pack(side="left", padx=(6, 0))
        ttk.Checkbutton(bar, text="自动刷新", variable=self._auto_refresh,
                        command=self._on_toggle_auto).pack(side="left", padx=(10, 0))
        self.refresh_label = ttk.Label(bar, text="刷新时间 -")
        self.refresh_label.pack(side="left", padx=(12, 0))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Label(bar, text="配对码：").pack(side="left")
        self.code_label = ttk.Label(bar, text="（未生成）", font=("Consolas", 15, "bold"))
        self.code_label.pack(side="left")
        self.code_expiry_label = ttk.Label(bar, text="")
        self.code_expiry_label.pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="生成配对码", command=self._on_generate_code).pack(side="left", padx=(12, 0))

    def _build_notebook(self) -> None:
        assert self.root is not None
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 4))
        self._build_devices_tab()
        self._build_tasks_tab()
        self._build_push_tab()

    def _build_devices_tab(self) -> None:
        assert self.root is not None and self.notebook is not None
        frame = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(frame, text="设备")
        columns = ("id", "name", "os", "generation", "proto", "caps", "last_seen", "state")
        self.device_tree = ttk.Treeview(frame, columns=columns, show="headings", height=12)
        headings = {
            "id": ("设备 ID", 190), "name": ("名称", 90), "os": ("系统", 110),
            "generation": ("代际", 60), "proto": ("协议", 50), "caps": ("能力", 230),
            "last_seen": ("最后心跳", 100), "state": ("状态", 90),
        }
        for key, (title, width) in headings.items():
            self.device_tree.heading(key, text=title)
            self.device_tree.column(key, width=width, anchor="w", stretch=(key == "caps"))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.device_tree.yview)
        self.device_tree.configure(yscrollcommand=scroll.set)
        self.device_tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        buttons = ttk.Frame(frame)
        buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(buttons, text="撤销选中设备", command=self._on_revoke).pack(side="left")
        ttk.Label(buttons, text="撤销后设备必须重新配对（daemon 只保存 Token 的 SHA-256）").pack(
            side="left", padx=(10, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _build_tasks_tab(self) -> None:
        assert self.root is not None and self.notebook is not None
        frame = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(frame, text="任务")
        top = ttk.Frame(frame)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(top, text="状态过滤：").pack(side="left")
        self.task_filter = tk.StringVar(value="全部")
        self.task_filter_combo = ttk.Combobox(top, textvariable=self.task_filter, state="readonly",
                                              values=TASK_STATUS_FILTERS, width=16)
        self.task_filter_combo.pack(side="left")
        self.task_filter_combo.bind("<<ComboboxSelected>>", lambda _event: self._on_refresh())
        ttk.Button(top, text="取消选中任务", command=self._on_cancel).pack(side="left", padx=(10, 0))
        ttk.Button(top, text="查看详情", command=self._on_show_detail).pack(side="left", padx=(6, 0))
        self.task_count_label = ttk.Label(top, text="0 条")
        self.task_count_label.pack(side="left", padx=(12, 0))

        columns = ("id", "device", "kind", "status", "created", "updated", "delivery", "error")
        self.task_tree = ttk.Treeview(frame, columns=columns, show="headings", height=8)
        headings = {
            "id": ("任务 ID", 200), "device": ("设备", 170), "kind": ("类型", 100),
            "status": ("状态", 120), "created": ("创建", 100), "updated": ("更新", 100),
            "delivery": ("投递次数", 70), "error": ("错误", 240),
        }
        for key, (title, width) in headings.items():
            self.task_tree.heading(key, text=title)
            self.task_tree.column(key, width=width, anchor="w", stretch=(key == "error"))
        task_scroll = ttk.Scrollbar(frame, orient="vertical", command=self.task_tree.yview)
        self.task_tree.configure(yscrollcommand=task_scroll.set)
        self.task_tree.grid(row=1, column=0, sticky="nsew")
        task_scroll.grid(row=1, column=1, sticky="ns")
        self.task_tree.bind("<<TreeviewSelect>>", lambda _event: self._on_show_detail())

        self.detail_text = ScrolledText(frame, height=9, wrap="word")
        self.detail_text.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(6, 0))
        self.detail_text.insert("1.0", "选择任务后在此查看 daemon 返回的完整任务 JSON。")
        self.detail_text.configure(state="disabled")
        frame.rowconfigure(1, weight=2)
        frame.rowconfigure(2, weight=1)
        frame.columnconfigure(0, weight=1)

    def _build_push_tab(self) -> None:
        assert self.root is not None and self.notebook is not None
        frame = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(frame, text="文件下发")
        ttk.Label(frame, text="目标设备：").grid(row=0, column=0, sticky="w", pady=3)
        self.push_device = tk.StringVar(value="")
        self.push_device_combo = ttk.Combobox(frame, textvariable=self.push_device, state="readonly",
                                              width=48, values=[])
        self.push_device_combo.grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(frame, text="本地文件：").grid(row=1, column=0, sticky="w", pady=3)
        self.push_path = tk.StringVar(value="")
        ttk.Entry(frame, textvariable=self.push_path, width=52).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Button(frame, text="浏览…", command=self._on_browse).grid(row=1, column=2, sticky="w", padx=(6, 0))
        ttk.Label(frame, text="远端文件名：").grid(row=2, column=0, sticky="w", pady=3)
        self.push_name = tk.StringVar(value="")
        ttk.Entry(frame, textvariable=self.push_name, width=52).grid(row=2, column=1, sticky="w", pady=3)
        self.push_overwrite = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="允许覆盖同名文件", variable=self.push_overwrite).grid(
            row=3, column=1, sticky="w", pady=(0, 6))
        ttk.Label(frame, text="校验：").grid(row=4, column=0, sticky="w", pady=3)
        self.push_info = ttk.Label(frame, text="（选择文件后自动计算 SHA-256 / CRC32）")
        self.push_info.grid(row=4, column=1, columnspan=2, sticky="w", pady=3)
        actions = ttk.Frame(frame)
        actions.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Button(actions, text="下发到设备 inbox\\", command=self._on_push).pack(side="left")
        ttk.Label(actions, text="最大 2 MiB；文件先暂存到 daemon share/，再由客户端 /dl 下载校验").pack(
            side="left", padx=(10, 0))
        ttk.Label(frame, text="说明：下发只会创建 file.download 任务，进度请在本页“任务”标签查看。",
                  foreground="#444444").grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.push_path.trace_add("write", lambda *_args: self._update_push_info())

    def _build_status_bar(self) -> None:
        assert self.root is not None
        bar = ttk.Frame(self.root, padding=(8, 4))
        bar.pack(side="bottom", fill="x")
        self.status_label = ttk.Label(bar, text="daemon 状态未知")
        self.status_label.pack(side="left")
        self.error_label = ttk.Label(bar, text="", foreground="#a00000")
        self.error_label.pack(side="right")

    # -- IPC (read-only unless a command method is invoked) --------------
    def ipc(self, method: str, path: str, *, payload: Any = None,
            raw_body: Optional[bytes] = None, content_type: Optional[str] = None,
            timeout: float = 8.0) -> dict[str, Any]:
        status = self.manager.status()
        if not status.running or not status.http_port:
            raise DaemonError("DAEMON_NOT_RUNNING", "daemon 未运行；请先启动 daemon")
        return self.manager.ipc_request(
            method, path, payload=payload, raw_body=raw_body,
            content_type=content_type, port=status.http_port, timeout=timeout,
        )

    def ensure_daemon(self) -> DaemonStatus:
        return self.manager.ensure_running()

    # -- commands (no dialogs; used by buttons and by the self-test) -----
    def generate_pairing_code(self) -> dict[str, Any]:
        payload = self.ipc("POST", "/ipc/pairing/new", payload={})
        self._last_code = str(payload.get("code", ""))
        self._last_code_expires = str(payload.get("expires_at", ""))
        return payload

    def revoke_device(self, device_id: str) -> dict[str, Any]:
        if not device_id:
            raise ValueError("device_id is required")
        return self.ipc("POST", f"/ipc/devices/{device_id}/revoke", payload={})

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        if not task_id:
            raise ValueError("task_id is required")
        return self.ipc("POST", f"/ipc/tasks/{task_id}/cancel", payload={})

    def task_detail(self, task_id: str) -> dict[str, Any]:
        if not task_id:
            raise ValueError("task_id is required")
        return self.ipc("GET", f"/ipc/tasks/{task_id}")

    def push_file(self, device_id: str, local_path: str, remote_name: str,
                  *, overwrite: bool = False) -> dict[str, Any]:
        """Stage a file through /ipc/share and enqueue a file.download task."""
        if not device_id:
            raise ValueError("请选择目标设备")
        local = Path(local_path).expanduser()
        try:
            resolved = local.resolve(strict=True)
        except OSError as exc:
            raise ValueError(f"本地文件不存在：{local_path}") from exc
        if not resolved.is_file():
            raise ValueError(f"不是普通文件：{local_path}")
        size = resolved.stat().st_size
        if size > MAX_PUSH_BYTES:
            raise ValueError(f"文件 {size} 字节，超过 {MAX_PUSH_BYTES} 字节上限")
        data = resolved.read_bytes()
        if len(data) != size:
            raise ValueError("读取文件时文件发生变化，请重试")
        clean_name = sec.validate_inbox_name(remote_name.strip())
        sha256 = hashlib.sha256(data).hexdigest()
        crc32 = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
        devices = self.ipc("GET", "/ipc/devices").get("devices", [])
        target = next((item for item in devices if item.get("device_id") == device_id), None)
        if target is None or target.get("revoked_at"):
            raise ValueError("目标设备未注册或已被撤销")
        if "file.download" not in (target.get("caps") or []):
            raise ValueError("目标设备未声明 file.download 能力")
        staged = self.ipc(
            "POST", "/ipc/share?" + urlencode({"name": clean_name, "overwrite": "1" if overwrite else "0"}),
            raw_body=data, content_type="application/octet-stream", timeout=30.0,
        )
        if str(staged.get("sha256", "")).lower() != sha256:
            raise RuntimeError("daemon 暂存 SHA-256 与本地文件不一致")
        if int(staged.get("size", -1)) != size:
            raise RuntimeError("daemon 暂存大小与本地文件不一致")
        download = f"/dl/{clean_name}"
        task = self.ipc("POST", "/ipc/tasks", payload={
            "device_id": device_id,
            "kind": "file.download",
            "payload": {
                "name": clean_name,
                "path": "inbox\\" + clean_name,
                "size": size,
                "sha256": sha256,
                "crc32": crc32,
                "download": download,
                "url": download,
                "overwrite": overwrite,
            },
            "ttl": 300.0,
        }, timeout=10.0).get("task")
        return {
            "file": {"name": clean_name, "size": size, "sha256": sha256,
                     "crc32": crc32, "download": download},
            "staged": staged,
            "task": task,
        }

    # -- refresh and render ---------------------------------------------
    def refresh(self) -> dict[str, Any]:
        self._last_error = ""
        self._status = self.manager.status()
        self._pairing = {}
        self._devices = []
        self._tasks_filtered = []
        if self._status.running and self._status.http_port:
            self._status_text = (
                f"daemon 运行中  pid={self._status.pid}  HTTP={self._status.http_port}  "
                f"UDP={self._status.udp_port}  版本={self._status.version}"
            )
            try:
                self._devices = list(self.ipc("GET", "/ipc/devices").get("devices", []))
                self._pairing = dict(self.ipc("GET", "/ipc/pairing/status"))
                selected = self.task_filter.get() if getattr(self, "task_filter", None) else "全部"
                path = "/ipc/tasks"
                if selected and selected != "全部":
                    path += "?" + urlencode({"status": selected})
                self._tasks_filtered = list(self.ipc("GET", path).get("tasks", []))
            except DaemonError as exc:
                self._last_error = f"{exc.code}: {exc.message}"
        else:
            self._status_text = "daemon 未运行（启动后本视图会自动跟随状态）"
        self._render()
        return self.snapshot()

    def _render(self) -> None:
        if not self._built or self.root is None:
            return
        self.status_label.configure(text=self._status_text)
        self.error_label.configure(text=self._last_error)
        self.refresh_label.configure(text="刷新时间 " + datetime.now().strftime("%H:%M:%S"))

        if self._last_code and self._pairing.get("active"):
            self.code_label.configure(text=self._last_code)
            expires = format_iso(self._last_code_expires or self._pairing.get("expires_at"))
            self.code_expiry_label.configure(text=f"有效至 {expires}")
        elif self._pairing.get("active"):
            self.code_label.configure(text="（本进程未生成）")
            self.code_expiry_label.configure(text=f"有效至 {format_iso(self._pairing.get('expires_at'))}")
        else:
            self.code_label.configure(text="（未生成）")
            self.code_expiry_label.configure(text="")

        self.device_tree.delete(*self.device_tree.get_children())
        self._device_rows = []
        for device in self._devices:
            device_id = str(device.get("device_id", ""))
            self.device_tree.insert("", "end", iid=device_id, values=(
                device_id,
                device.get("name", ""),
                device.get("os", ""),
                device.get("generation", ""),
                device.get("proto", ""),
                short_list(device.get("caps")),
                format_iso(device.get("last_seen")),
                online_label(device.get("last_seen"), device.get("revoked_at")),
            ))
            self._device_rows.append(device_id)

        self.task_tree.delete(*self.task_tree.get_children())
        self._task_rows = []
        for task in self._tasks_filtered:
            task_id = str(task.get("task_id", ""))
            self.task_tree.insert("", "end", iid=task_id, values=(
                task_id,
                task.get("device_id", ""),
                task.get("kind", ""),
                task.get("status", ""),
                format_iso(task.get("created_at")),
                format_iso(task.get("updated_at")),
                task.get("delivery_count", 0),
                "" if not task.get("error") else str(task.get("error"))[:120],
            ))
            self._task_rows.append(task_id)
        self.task_count_label.configure(text=f"{len(self._task_rows)} 条")

        devices_for_push = [
            f"{device.get('device_id')} · {device.get('name')}"
            for device in self._devices
            if not device.get("revoked_at") and "file.download" in (device.get("caps") or [])
        ]
        self.push_device_combo.configure(values=devices_for_push)
        self._devices_shown = self._devices

    def _update_push_info(self) -> None:
        path_text = self.push_path.get().strip()
        if not path_text:
            self.push_info.configure(text="（选择文件后自动计算 SHA-256 / CRC32）")
            return
        path = Path(path_text).expanduser()
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_file():
                raise OSError("not a file")
            size = resolved.stat().st_size
            digest = hashlib.sha256()
            crc = 0
            with resolved.open("rb") as handle:
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    digest.update(chunk)
                    crc = zlib.crc32(chunk, crc)
            limit = "（超出 2 MiB 上限）" if size > MAX_PUSH_BYTES else ""
            self.push_info.configure(
                text=f"{size} 字节{limit}  SHA-256 {digest.hexdigest()[:16]}…  CRC32 {crc & 0xFFFFFFFF:08x}")
        except OSError:
            self.push_info.configure(text="（文件无法读取）")

    # -- dialogs / UI callbacks -----------------------------------------
    def _on_start(self) -> None:
        try:
            self.ensure_daemon()
        except DaemonError as exc:
            messagebox.showerror(WINDOW_TITLE, f"无法启动 daemon：{exc.code}\n{exc.message}")
        self.refresh()

    def _on_refresh(self) -> None:
        self.refresh()

    def _on_toggle_auto(self) -> None:
        self._schedule_next_tick()

    def _on_generate_code(self) -> None:
        try:
            payload = self.generate_pairing_code()
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, f"生成配对码失败：{exc}")
            return
        self.refresh()
        messagebox.showinfo(
            WINDOW_TITLE,
            f"配对码：{payload.get('code', '')}\n"
            f"有效期至：{format_iso(payload.get('expires_at'))}\n\n"
            "请在 Win98/XP 客户端输入该配对码完成首次配对。",
        )

    def _on_revoke(self) -> None:
        selected = self.device_tree.selection()
        if not selected:
            messagebox.showinfo(WINDOW_TITLE, "请先在设备列表中选择一台设备。")
            return
        device_id = str(selected[0])
        if not messagebox.askyesno(WINDOW_TITLE, f"撤销设备 {device_id}？\n撤销后该设备必须重新配对。"):
            return
        try:
            self.revoke_device(device_id)
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, f"撤销失败：{exc}")
        self.refresh()

    def _on_cancel(self) -> None:
        selected = self.task_tree.selection()
        if not selected:
            messagebox.showinfo(WINDOW_TITLE, "请先在任务列表中选择一个任务。")
            return
        task_id = str(selected[0])
        if not messagebox.askyesno(WINDOW_TITLE, f"取消任务 {task_id}？"):
            return
        try:
            self.cancel_task(task_id)
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, f"取消失败：{exc}")
        self.refresh()

    def _on_show_detail(self) -> None:
        selected = self.task_tree.selection()
        if not selected:
            return
        task_id = str(selected[0])
        try:
            detail = self.task_detail(task_id)
        except (DaemonError, ValueError) as exc:
            self._set_detail(f"读取任务详情失败：{exc}")
            return
        self._task_detail_id = task_id
        self._set_detail(json.dumps(detail.get("task", detail), ensure_ascii=False, indent=2))

    def _set_detail(self, text: str) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text)
        self.detail_text.configure(state="disabled")

    def _on_browse(self) -> None:
        chosen = filedialog.askopenfilename(title="选择要下发的文件")
        if not chosen:
            return
        self.push_path.set(chosen)
        if not self.push_name.get().strip():
            self.push_name.set(Path(chosen).name)
        self._update_push_info()

    def _on_push(self) -> None:
        device_text = self.push_device.get().strip()
        if not device_text:
            messagebox.showinfo(WINDOW_TITLE, "请先选择目标设备。")
            return
        device_id = device_text.split(" · ", 1)[0]
        remote_name = self.push_name.get().strip() or Path(self.push_path.get().strip() or "").name
        try:
            result = self.push_file(device_id, self.push_path.get().strip(), remote_name,
                                    overwrite=bool(self.push_overwrite.get()))
        except (DaemonError, ValueError, RuntimeError) as exc:
            messagebox.showerror(WINDOW_TITLE, f"下发失败：{exc}")
            return
        task = result.get("task") or {}
        messagebox.showinfo(
            WINDOW_TITLE,
            "文件已暂存并创建下发任务。\n\n"
            f"任务 ID：{task.get('task_id', '-')}\n"
            f"文件名：{result['file']['name']}\n"
            f"大小：{result['file']['size']} 字节\n"
            f"SHA-256：{result['file']['sha256'][:16]}…",
        )
        self.refresh()

    def _schedule_next_tick(self) -> None:
        if self.root is None:
            return
        if self._tick_handle is not None:
            try:
                self.root.after_cancel(self._tick_handle)
            except tk.TclError:
                pass
            self._tick_handle = None
        if self._auto_refresh is not None and self._auto_refresh.get():
            self._tick_handle = self.root.after(self.refresh_interval_ms, self._tick)

    def _tick(self) -> None:
        self._tick_handle = None
        try:
            self.refresh()
        except Exception as exc:  # a refresh failure must never kill the window
            self._last_error = f"刷新异常：{exc}"
            self.error_label.configure(text=self._last_error)
        self._schedule_next_tick()

    # -- snapshot / lifecycle -------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        status = self._status or DaemonStatus(running=False)
        return {
            "daemon": status.as_dict(),
            "status_text": self._status_text,
            "last_error": self._last_error,
            "pairing": {
                "active": bool(self._pairing.get("active")),
                "expires_at": self._pairing.get("expires_at"),
                "last_generated_code": self._last_code,
                "last_generated_expires_at": self._last_code_expires,
            },
            "devices": [
                {
                    "device_id": device.get("device_id"),
                    "name": device.get("name"),
                    "os": device.get("os"),
                    "generation": device.get("generation"),
                    "proto": device.get("proto"),
                    "caps": list(device.get("caps") or []),
                    "last_seen": device.get("last_seen"),
                    "revoked_at": device.get("revoked_at"),
                }
                for device in self._devices
            ],
            "tasks": [
                {
                    "task_id": task.get("task_id"),
                    "device_id": task.get("device_id"),
                    "kind": task.get("kind"),
                    "status": task.get("status"),
                    "created_at": task.get("created_at"),
                    "updated_at": task.get("updated_at"),
                    "delivery_count": task.get("delivery_count"),
                    "error": task.get("error"),
                }
                for task in self._tasks_filtered
            ],
            "rendered": {
                "device_rows": len(self._device_rows),
                "task_rows": len(self._task_rows),
                "device_ids": list(self._device_rows),
                "task_ids": list(self._task_rows),
            },
            "push": {
                "device_values": (
                    list(self.push_device_combo.cget("values"))
                    if getattr(self, "push_device_combo", None) is not None else []
                ),
                "info": (
                    str(self.push_info.cget("text"))
                    if getattr(self, "push_info", None) is not None else ""
                ),
            },
        }

    def start_refresh_loop(self) -> None:
        self.refresh()
        self._schedule_next_tick()

    def close(self) -> None:
        """Close the window only.  The daemon and MCP server keep running."""
        if self._tick_handle is not None and self.root is not None:
            try:
                self.root.after_cancel(self._tick_handle)
            except tk.TclError:
                pass
            self._tick_handle = None
        if self.root is not None:
            self.root.destroy()
        self._built = False

    def run(self) -> int:
        root = self.build()
        self.start_refresh_loop()
        self.show_window()
        root.mainloop()
        return 0

    def show_window(self) -> None:
        """Bring a just-created management window to the foreground."""
        root = self.root
        if root is None:
            return
        try:
            root.deiconify()
            root.lift()
            root.focus_force()
            root.attributes("-topmost", True)
            root.after(350, self._release_topmost)
        except tk.TclError:
            pass

    def _release_topmost(self) -> None:
        try:
            if self.root is not None:
                self.root.attributes("-topmost", False)
        except tk.TclError:
            pass


# ---------------------------------------------------------------------------
# Single-instance window guard (the sidebar click should focus one window)
# ---------------------------------------------------------------------------
_GUI_MUTEX_HANDLE: Optional[int] = None
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9


def _activate_existing_window(timeout: float = 3.0) -> bool:
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            return True
        time.sleep(0.1)
    return False


def acquire_gui_singleton(data_dir: str) -> bool:
    """Keep one management window per data directory; focus it on repeat opens."""
    global _GUI_MUTEX_HANDLE
    if os.name != "nt":
        return True
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    key = hashlib.sha256(str(data_dir or "default").lower().encode("utf-8")).hexdigest()[:16]
    name = f"Local\\DSH98BridgeManagementView_{key}"
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True
    _GUI_MUTEX_HANDLE = handle
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        if _activate_existing_window():
            return False
        # A stale mutex without a visible window must not make the click a no-op.
        return True
    return True


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="DSH-98 Bridge Tkinter management view (pure view; state lives in the daemon)")
    parser.add_argument("--data-dir", default="", help="daemon data directory (default: DSH98_DATA_DIR or LOCALAPPDATA/DSH98)")
    parser.add_argument("--http-port", type=int, default=0, help="expected daemon HTTP port (0 = read from state file)")
    parser.add_argument("--udp-port", type=int, default=0, help="expected daemon UDP port (0 = read from state file)")
    parser.add_argument("--refresh-ms", type=int, default=REFRESH_INTERVAL_MS)
    parser.add_argument("--auto-start", action="store_true", help="start the daemon at launch if it is not running")
    parser.add_argument("--selftest", action="store_true", help="run headless, print a JSON snapshot and exit")
    parser.add_argument("--action", default="status", choices=("status", "pair-code", "push-and-snapshot"))
    parser.add_argument("--device-id", default="")
    parser.add_argument("--file", default="")
    parser.add_argument("--remote-name", default="")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--snapshot-out", default="")
    return parser


def create_manager(args: argparse.Namespace) -> DaemonManager:
    kwargs: dict[str, Any] = {}
    if args.http_port:
        kwargs["http_port"] = int(args.http_port)
    if args.udp_port:
        kwargs["udp_port"] = int(args.udp_port)
    return DaemonManager(Path(args.data_dir) if args.data_dir else None, **kwargs)


def run_selftest(args: argparse.Namespace) -> int:
    manager = create_manager(args)
    view = ManagementView(manager, refresh_interval_ms=args.refresh_ms)
    view.build()
    view.root.withdraw()  # never flash a window in automation
    payload: dict[str, Any] = {"ok": True, "action": args.action}
    try:
        if args.action == "status":
            view.refresh()
        elif args.action == "pair-code":
            view.ensure_daemon()
            payload["pairing_code"] = view.generate_pairing_code()
            view.refresh()
        elif args.action == "push-and-snapshot":
            view.ensure_daemon()
            view.refresh()
            result = view.push_file(args.device_id, args.file, args.remote_name,
                                    overwrite=bool(args.overwrite))
            payload["push"] = result
            view.refresh()
            task_id = str((result.get("task") or {}).get("task_id", ""))
            payload["task_detail"] = view.task_detail(task_id) if task_id else None
            payload["cancel"] = view.cancel_task(task_id) if task_id else None
            view.refresh()
        payload["snapshot"] = view.snapshot()
    except (DaemonError, ValueError, RuntimeError) as exc:
        payload["ok"] = False
        payload["error"] = str(exc)
        payload["snapshot"] = view.snapshot()
    finally:
        view.close()
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    if args.snapshot_out:
        Path(args.snapshot_out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if payload["ok"] else 1


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.selftest:
        return run_selftest(args)
    manager = create_manager(args)
    data_dir = str(getattr(getattr(manager, "paths", None), "data_dir", args.data_dir or ""))
    if not acquire_gui_singleton(data_dir):
        return 0
    view = ManagementView(manager, refresh_interval_ms=args.refresh_ms)
    view.build()
    if args.auto_start:
        try:
            view.ensure_daemon()
        except DaemonError as exc:
            messagebox.showerror(WINDOW_TITLE, f"无法启动 daemon：{exc.code}\n{exc.message}")
    return view.run()


if __name__ == "__main__":
    sys.exit(main())
