#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH-98 Bridge - Tkinter management view (Phase 4 / v1.3.0).

This module is a **pure view**.  It owns no device registry, no task table, no
pairing state and no conversation store:

* every device, task, pairing value and conversation rendered here is fetched
  on demand from the daemon through :class:`DaemonManager` and its loopback
  ``/ipc`` surface (protected by ``IPC_SECRET``);
* the top-level notebook has two tabs: 「设备与任务」(all management views) and
  「对话工作区」(read-only session browser fed by ``/ipc/sessions``);
* 「隐藏敏感信息」 is a presentation-only switch: it masks device ids/names,
  non-loopback IPv4 addresses, pairing codes, 64-hex credentials and
  ``C:\\Users\\<name>\\`` paths in every rendered view and in the exported
  Markdown, without changing daemon state;
* management buttons only forward the same IPC calls a human would make
  through the MCP adapter; nothing is cached across refreshes;
* closing the window never stops the daemon and never touches the MCP stdio
  server - the process simply exits.

Run:

    python dsh98_plugin/plugin_gui.py                 # open the window
    python dsh98_plugin/plugin_gui.py --auto-start    # start the daemon first

Headless self-test (used by ``tests/test_phase4.py``; prints JSON, exits):

    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> --action status
    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> --action pair-code
    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> \
        --action push-and-snapshot --device-id <id> --file <path> --remote-name <name>
    python dsh98_plugin/plugin_gui.py --selftest --data-dir <dir> \
        --action sessions|sessions-new --device-id <id>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from dsh98_plugin.core import security as sec
from dsh98_plugin.core.daemon_manager import DaemonError, DaemonManager, DaemonStatus

WINDOW_TITLE = "DSH-98 Bridge 管理视图"
REFRESH_INTERVAL_MS = 2000
ONLINE_WINDOW_SECONDS = 90.0
MAX_PUSH_BYTES = 2 * 1024 * 1024
MAX_PUSH_BYTES_NT5 = 25 * 1024 * 1024


def push_limit_for(device: Any) -> int:
    """v1.3.0: only an explicit nt5 device gets the 25 MiB ceiling."""
    if isinstance(device, dict) and str(device.get("os_tier") or "").lower() == "nt5":
        return MAX_PUSH_BYTES_NT5
    return MAX_PUSH_BYTES


TASK_STATUS_FILTERS = (
    "全部", "QUEUED", "DELIVERED", "ACKED", "RUNNING",
    "CANCEL_REQUESTED", "COMPLETED", "FAILED", "CANCELLED", "EXPIRED",
)
SESSION_ID_RE = re.compile(r"^sess-[A-Za-z0-9_-]{4,48}$")
# v1.2.0 demo/redaction mode.  These patterns are presentation-only: the
# daemon still owns the real device/session data.
IPV4_PATTERN = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
IPV4_EXEMPT = frozenset(("127.0.0.1", "0.0.0.0", "255.255.255.255"))
# 64-hex values are only secret when they follow a sensitive key name (or are
# one of the known real credentials); a normal SHA-256 checksum must survive.
SENSITIVE_KEY_TOKEN_PATTERN = re.compile(
    r"(?i)("
    r"\b[A-Za-z0-9_-]*(?:token|secret)\b"
    r"|\bauthorization\b"
    r"|\bbearer\b"
    r")"
    r"(\s*(?:[:=]\s*)?[\"']?\s*)"
    r"([0-9A-Fa-f]{64})(?![0-9A-Fa-f])"
)
DEVICE_ID_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])dev-[A-Za-z0-9_-]+")
USER_PATH_PATTERN = re.compile(r"C:\\Users\\[^\\\r\n]+\\", re.IGNORECASE)
PAIR_CODE_PATTERN = re.compile(r"(?<!\d)\d{6}(?!\d)")
HIDDEN_IP = "***.***.***.***"
HIDDEN_TOKEN = "****[TOKEN已隐藏]****"
HIDDEN_DEVICE = "dev-****"
HIDDEN_NAME = "[设备名已隐藏]"
HIDDEN_USER_PATH = "C:\\Users\\***\\"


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
        self._hide_sensitive: Optional[tk.BooleanVar] = None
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
        # Conversation workspace (v1.2.0): rows/selection are presentation
        # only, refreshed from /ipc/sessions on every interaction.
        self._sessions: list[dict[str, Any]] = []
        self._session_rows: list[str] = []
        self._selected_session_id = ""
        self._transcript_text = ""
        self._workspace_device = ""
        self._loading_session = False
        self._session_detail: dict[str, Any] = {}
        self._known_device_names: list[str] = []
        self._known_secrets: set[str] = set()
        self._workspace_choices: list[tuple[str, str]] = []
        self._push_device_ids: list[str] = []
        self._push_real_path = ""
        self._push_real_name = ""
        self._updating_push_path = False
        self._updating_push_name = False

    # -- construction ---------------------------------------------------
    def build(self) -> tk.Tk:
        if self._built:
            assert self.root is not None
            return self.root
        if self.root is None:
            self.root = tk.Tk()
        self._auto_refresh = tk.BooleanVar(master=self.root, value=True)
        self._hide_sensitive = tk.BooleanVar(master=self.root, value=False)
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
        ttk.Checkbutton(bar, text="隐藏敏感信息", variable=self._hide_sensitive,
                        command=self._on_toggle_hide).pack(side="left", padx=(10, 0))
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
        # v1.2.0: two top-level tabs - all existing management views stay under
        # 「设备与任务」, the new read-only conversation workspace is separate.
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 4))
        management = ttk.Frame(self.notebook)
        self.notebook.add(management, text="设备与任务")
        self.management_notebook = ttk.Notebook(management)
        self.management_notebook.pack(side="top", fill="both", expand=True, padx=2, pady=2)
        self._build_devices_tab()
        self._build_tasks_tab()
        self._build_push_tab()
        self._build_conversation_tab()

    def _build_devices_tab(self) -> None:
        assert self.root is not None and self.management_notebook is not None
        frame = ttk.Frame(self.management_notebook, padding=6)
        self.management_notebook.add(frame, text="设备")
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
        self.diagnostic_button = ttk.Button(buttons, text="复制诊断提示词",
                                            command=self._on_copy_diagnostic_prompt)
        self.diagnostic_button.pack(side="left", padx=(6, 0))
        ttk.Label(buttons, text="撤销后设备必须重新配对（daemon 只保存 Token 的 SHA-256）").pack(
            side="left", padx=(10, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _build_tasks_tab(self) -> None:
        assert self.root is not None and self.management_notebook is not None
        frame = ttk.Frame(self.management_notebook, padding=6)
        self.management_notebook.add(frame, text="任务")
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
        assert self.root is not None and self.management_notebook is not None
        frame = ttk.Frame(self.management_notebook, padding=10)
        self.management_notebook.add(frame, text="文件下发")
        ttk.Label(frame, text="目标设备：").grid(row=0, column=0, sticky="w", pady=3)
        self.push_device = tk.StringVar(value="")
        self.push_device_combo = ttk.Combobox(frame, textvariable=self.push_device, state="readonly",
                                              width=48, values=[])
        self.push_device_combo.grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(frame, text="本地文件：").grid(row=1, column=0, sticky="w", pady=3)
        self.push_path = tk.StringVar(value="")
        self.push_path_entry = ttk.Entry(frame, textvariable=self.push_path, width=52)
        self.push_path_entry.grid(row=1, column=1, sticky="w", pady=3)
        ttk.Button(frame, text="浏览…", command=self._on_browse).grid(row=1, column=2, sticky="w", padx=(6, 0))
        ttk.Label(frame, text="远端文件名：").grid(row=2, column=0, sticky="w", pady=3)
        self.push_name = tk.StringVar(value="")
        self.push_name_entry = ttk.Entry(frame, textvariable=self.push_name, width=52)
        self.push_name_entry.grid(row=2, column=1, sticky="w", pady=3)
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
        self.push_path.trace_add("write", lambda *_args: self._on_push_path_changed())
        self.push_name.trace_add("write", lambda *_args: self._on_push_name_changed())

    def _build_conversation_tab(self) -> None:
        """Read-only conversation workspace fed exclusively by /ipc/sessions."""
        assert self.root is not None and self.notebook is not None
        frame = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(frame, text="对话工作区")

        top = ttk.Frame(frame)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="设备筛选：").pack(side="left")
        self.workspace_device = tk.StringVar(value="全部设备")
        self.workspace_device_combo = ttk.Combobox(
            top, textvariable=self.workspace_device, state="readonly", width=52,
            values=["全部设备"],
        )
        self.workspace_device_combo.pack(side="left")
        self.workspace_device_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh_sessions())
        self.workspace_new_button = ttk.Button(top, text="新建对话", command=self._on_workspace_new)
        self.workspace_new_button.pack(side="left", padx=(10, 0))
        self.workspace_refresh_button = ttk.Button(top, text="刷新会话", command=self.refresh_sessions)
        self.workspace_refresh_button.pack(side="left", padx=(6, 0))
        self.workspace_count_label = ttk.Label(top, text="0 条会话")
        self.workspace_count_label.pack(side="left", padx=(12, 0))
        ttk.Label(top, text="只读视图；所有会话数据来自 daemon IPC",
                  foreground="#555555").pack(side="right")

        body = ttk.Frame(frame)
        body.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew")
        columns = ("active", "title", "turns", "updated")
        self.session_tree = ttk.Treeview(left, columns=columns, show="headings", height=16)
        headings = {
            "active": ("状态", 62), "title": ("标题", 220),
            "turns": ("轮数", 52), "updated": ("更新时间", 132),
        }
        for key, (title, width) in headings.items():
            self.session_tree.heading(key, text=title)
            self.session_tree.column(key, width=width, anchor="w",
                                     stretch=(key == "title"))
        session_scroll = ttk.Scrollbar(left, orient="vertical", command=self.session_tree.yview)
        self.session_tree.configure(yscrollcommand=session_scroll.set)
        self.session_tree.grid(row=0, column=0, sticky="nsew")
        session_scroll.grid(row=0, column=1, sticky="ns")
        self.session_tree.bind("<<TreeviewSelect>>", lambda _event: self._on_session_selected())
        session_buttons = ttk.Frame(left)
        session_buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(session_buttons, text="设为活跃", command=self._on_workspace_activate).pack(side="left")
        ttk.Button(session_buttons, text="重命名", command=self._on_workspace_rename).pack(side="left", padx=(6, 0))
        ttk.Button(session_buttons, text="删除归档", command=self._on_workspace_delete).pack(side="left", padx=(6, 0))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self.transcript_view = ScrolledText(right, wrap="word", width=52, height=18)
        self.transcript_view.pack(side="top", fill="both", expand=True)
        self.transcript_view.configure(state="disabled")
        self.transcript_view.tag_configure("meta", foreground="#666666")
        self.transcript_view.tag_configure("divider", foreground="#aaaaaa")
        self.transcript_view.tag_configure("user", foreground="#0b3d91",
                                           font=("TkDefaultFont", 10, "bold"))
        self.transcript_view.tag_configure("assistant", foreground="#0b6b2f",
                                           font=("TkDefaultFont", 10, "bold"))
        self.transcript_view.tag_configure("tool", foreground="#8a5a00",
                                           font=("TkDefaultFont", 9, "italic"))
        self.transcript_view.tag_configure("body", foreground="#000000")
        export_bar = ttk.Frame(right)
        export_bar.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Button(export_bar, text="导出为 Markdown",
                   command=self._on_export_markdown).pack(side="left")
        ttk.Label(export_bar, text="导出仅写入你选择的 .md 文件").pack(side="left", padx=(10, 0))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=4)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)
        self._set_transcript_text("选择设备并点击“刷新会话”后，这里显示只读的多轮对话记录。")

    def _build_status_bar(self) -> None:
        assert self.root is not None
        bar = ttk.Frame(self.root, padding=(8, 4))
        bar.pack(side="bottom", fill="x")
        self.status_label = ttk.Label(bar, text="daemon 状态未知")
        self.status_label.pack(side="left")
        self.error_label = ttk.Label(bar, text="", foreground="#a00000")
        self.error_label.pack(side="right")

    # -- demo / redaction mode ------------------------------------------
    def hide_active(self) -> bool:
        return bool(self._hide_sensitive is not None and self._hide_sensitive.get())

    @staticmethod
    def _redact_ip(match: re.Match[str]) -> str:
        value = match.group(0)
        return value if value in IPV4_EXEMPT else HIDDEN_IP

    def redact(self, value: Any) -> str:
        """Mask sensitive identifiers in any text shown to a human."""
        text = str(value)
        if not self.hide_active():
            return text
        for secret in sorted(self._known_secrets, key=len, reverse=True):
            if isinstance(secret, str) and re.fullmatch(r"[0-9A-Fa-f]{64}", secret):
                bounded = r"(?<![0-9A-Fa-f])" + re.escape(secret) + r"(?![0-9A-Fa-f])"
                text = re.sub(bounded, HIDDEN_TOKEN, text, flags=re.IGNORECASE)
        text = SENSITIVE_KEY_TOKEN_PATTERN.sub(
            lambda match: match.group(1) + match.group(2) + HIDDEN_TOKEN, text,
        )
        text = IPV4_PATTERN.sub(self._redact_ip, text)
        text = USER_PATH_PATTERN.sub(lambda _match: HIDDEN_USER_PATH, text)
        text = DEVICE_ID_PATTERN.sub(HIDDEN_DEVICE, text)
        for name in sorted(self._known_device_names, key=len, reverse=True):
            if not name:
                continue
            text = re.sub(re.escape(name), HIDDEN_NAME, text, flags=re.IGNORECASE)
        text = PAIR_CODE_PATTERN.sub("******", text)
        return text

    def _redact_obj(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, list):
            return [self._redact_obj(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self._redact_obj(item) for item in value)
        if isinstance(value, dict):
            return {key: self._redact_obj(item) for key, item in value.items()}
        return value

    def set_hide_sensitive(self, enabled: bool) -> None:
        if self._hide_sensitive is None:
            return
        self._hide_sensitive.set(bool(enabled))
        if not self._built:
            return
        self._refresh_hide_visibility()
        self.refresh()
        if self._selected_session_id:
            self.refresh_sessions()

    def _on_toggle_hide(self) -> None:
        if self._hide_sensitive is not None:
            self.set_hide_sensitive(bool(self._hide_sensitive.get()))

    def _refresh_hide_visibility(self) -> None:
        entry = getattr(self, "push_path_entry", None)
        if entry is None:
            return
        self._updating_push_path = True
        try:
            if self.hide_active():
                entry.configure(state="readonly")
                self.push_path.set(self.redact(self._push_real_path) if self._push_real_path else "")
            else:
                entry.configure(state="normal")
                self.push_path.set(self._push_real_path)
        finally:
            self._updating_push_path = False
        name_entry = getattr(self, "push_name_entry", None)
        if name_entry is not None:
            self._updating_push_name = True
            try:
                if self.hide_active():
                    name_entry.configure(state="readonly")
                    self.push_name.set(self.redact(self._push_real_name) if self._push_real_name else "")
                else:
                    name_entry.configure(state="normal")
                    self.push_name.set(self._push_real_name)
            finally:
                self._updating_push_name = False
        self._update_push_info()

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
        devices = self.ipc("GET", "/ipc/devices").get("devices", [])
        target = next((item for item in devices if item.get("device_id") == device_id), None)
        if target is None or target.get("revoked_at"):
            raise ValueError("目标设备未注册或已被撤销")
        if "file.download" not in (target.get("caps") or []):
            raise ValueError("目标设备未声明 file.download 能力")
        limit = push_limit_for(target)
        size = resolved.stat().st_size
        if size > limit:
            raise ValueError(f"文件 {size} 字节，超过该设备 {limit} 字节上限")
        data = resolved.read_bytes()
        if len(data) != size:
            raise ValueError("读取文件时文件发生变化，请重试")
        clean_name = sec.validate_inbox_name(remote_name.strip())
        sha256 = hashlib.sha256(data).hexdigest()
        crc32 = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
        staged = self.ipc(
            "POST", "/ipc/share?" + urlencode({
                "name": clean_name,
                "overwrite": "1" if overwrite else "0",
                "device_id": device_id,
            }),
            raw_body=data, content_type="application/octet-stream",
            timeout=180.0 if limit > MAX_PUSH_BYTES else 30.0,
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
        self._known_device_names = sorted(
            {str(device.get("name")) for device in self._devices if device.get("name")},
            key=len, reverse=True,
        )
        self.status_label.configure(text=self.redact(self._status_text))
        self.error_label.configure(text=self.redact(self._last_error))
        self.refresh_label.configure(text="刷新时间 " + datetime.now().strftime("%H:%M:%S"))

        if self._last_code and self._pairing.get("active"):
            self.code_label.configure(text=self.redact(self._last_code))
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
                self.redact(device_id),
                self.redact(device.get("name", "")),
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
                self.redact(task.get("device_id", "")),
                task.get("kind", ""),
                task.get("status", ""),
                format_iso(task.get("created_at")),
                format_iso(task.get("updated_at")),
                task.get("delivery_count", 0),
                self.redact("" if not task.get("error") else str(task.get("error"))[:120]),
            ))
            self._task_rows.append(task_id)
        self.task_count_label.configure(text=f"{len(self._task_rows)} 条")

        push_devices = [
            device for device in self._devices
            if not device.get("revoked_at") and "file.download" in (device.get("caps") or [])
        ]
        devices_for_push = [
            f"{self.redact(device.get('device_id'))} · {self.redact(device.get('name'))}"
            for device in push_devices
        ]
        self._push_device_ids = [str(device.get("device_id")) for device in push_devices]
        self.push_device_combo.configure(values=devices_for_push)
        if self.push_device.get() not in devices_for_push:
            self.push_device.set(devices_for_push[0] if len(devices_for_push) == 1 else "")
        self._devices_shown = self._devices
        self._sync_workspace_devices()

    def _on_push_path_changed(self) -> None:
        if not self._updating_push_path and not self.hide_active():
            self._push_real_path = self.push_path.get().strip()
        self._update_push_info()

    def _on_push_name_changed(self) -> None:
        if not self._updating_push_name and not self.hide_active():
            self._push_real_name = self.push_name.get().strip()

    def _update_push_info(self) -> None:
        path_text = self._push_real_path.strip()
        if not path_text and not self.hide_active():
            path_text = self.push_path.get().strip()
        if not path_text:
            self.push_info.configure(text="（选择文件后自动计算 SHA-256 / CRC32）")
            return
        limit_bytes = MAX_PUSH_BYTES
        try:
            index = self.push_device_combo.current()
            if 0 <= index < len(self._push_device_ids):
                device_id = self._push_device_ids[index]
                selected = next(
                    (item for item in self._devices
                     if str(item.get("device_id")) == device_id), None)
                limit_bytes = push_limit_for(selected)
        except (ValueError, tk.TclError):
            limit_bytes = MAX_PUSH_BYTES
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
            limit = (f"（超出 {limit_bytes // (1024 * 1024)} MiB 上限）"
                     if size > limit_bytes else "")
            info = f"{size} 字节{limit}  SHA-256 {digest.hexdigest()[:16]}…  CRC32 {crc & 0xFFFFFFFF:08x}"
            self.push_info.configure(text=self.redact(info))
        except OSError:
            self.push_info.configure(text="（文件无法读取）")

    # -- dialogs / UI callbacks -----------------------------------------
    def _on_start(self) -> None:
        try:
            self.ensure_daemon()
        except DaemonError as exc:
            messagebox.showerror(WINDOW_TITLE,
                                 self.redact(f"无法启动 daemon：{exc.code}\n{exc.message}"))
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
            self.redact(
                f"配对码：{payload.get('code', '')}\n"
                f"有效期至：{format_iso(payload.get('expires_at'))}\n\n"
                "请在 Win98/XP 客户端输入该配对码完成首次配对。"
            ),
        )

    def _on_revoke(self) -> None:
        selected = self.device_tree.selection()
        if not selected:
            messagebox.showinfo(WINDOW_TITLE, "请先在设备列表中选择一台设备。")
            return
        device_id = str(selected[0])
        if not messagebox.askyesno(
                WINDOW_TITLE,
                self.redact(f"撤销设备 {device_id}？\n撤销后该设备必须重新配对。")):
            return
        try:
            self.revoke_device(device_id)
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, self.redact(f"撤销失败：{exc}"))
        self.refresh()

    def _on_copy_diagnostic_prompt(self) -> None:
        selected = self.device_tree.selection()
        if not selected:
            messagebox.showinfo(WINDOW_TITLE, "请先在设备列表中选择一台设备。")
            return
        device_id = str(selected[0])
        try:
            text = self.diagnostic_prompt(device_id)
        except ValueError as exc:
            messagebox.showerror(WINDOW_TITLE, str(exc))
            return
        try:
            self.root.clipboard_clear()  # type: ignore[union-attr]
            self.root.clipboard_append(text)  # type: ignore[union-attr]
            self.root.update()  # type: ignore[union-attr]
        except tk.TclError as exc:
            messagebox.showerror(WINDOW_TITLE, f"复制到剪贴板失败：{exc}")
            return
        messagebox.showinfo(
            WINDOW_TITLE,
            "诊断提示词已复制到剪贴板。\n\n粘贴到 DSH 原生聊天框即可让模型接管这台设备的排查。",
        )

    def diagnostic_prompt(self, device_id: str) -> str:
        """Format the selected device's live state as a paste-ready prompt.

        Pure view: every field comes from the IPC snapshot already loaded by
        ``refresh()``; no state file is read and nothing is cached.
        """
        device = next(
            (item for item in self._devices if str(item.get("device_id")) == device_id),
            None,
        )
        if device is None:
            raise ValueError("设备不在当前刷新结果中，请先点击「立即刷新」。")
        raw_tier = str(device.get("os_tier") or "").strip().lower()
        # Match daemon/index.js: only an explicit nt5 may exceed 2 MiB; an
        # unreported tier is always treated as win9x.
        tier = raw_tier if raw_tier in ("nt5", "win9x") else "win9x"
        mode = "Win2K/XP 增强模式 (nt5)" if tier == "nt5" else "Win98/9x 保底模式 (win9x)"
        limit = ("25 MiB (26,214,400 字节)" if tier == "nt5"
                 else "2 MiB (2,097,152 字节)")
        tasks = [
            item for item in self._tasks_filtered
            if str(item.get("device_id")) == device_id
        ]
        tasks.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        lines = [
            "请接管这台 DSH-98 老设备的排障（宿主机 DSH 原生聊天框）。",
            "",
            f"设备名称：{device.get('name', '')}",
            f"设备 ID：{device.get('device_id', '')}",
            f"系统：{device.get('os', '')}",
            f"代际：{device.get('generation', '')}",
            f"运行模式：{mode}",
            f"单文件推送上限：{limit}",
            f"在线状态：{online_label(device.get('last_seen'), device.get('revoked_at'))}",
            f"最后心跳：{format_iso(device.get('last_seen'))}",
            f"能力：{short_list(device.get('caps'), limit=12)}",
            "",
        ]
        if tasks:
            lines.append(f"近期任务（{len(tasks)} 条，最新 8 条）：")
            for task in tasks[:8]:
                error = str(task.get("error") or "").strip()
                suffix = f" 错误：{error[:120]}" if error else ""
                lines.append(
                    f"- {task.get('kind', '')} [{task.get('status', '')}] "
                    f"{format_iso(task.get('updated_at'))}{suffix}"
                )
        else:
            lines.append("近期任务：无")
        errors = [task for task in tasks if str(task.get("error") or "").strip()]
        lines.append("")
        if errors:
            lines.append("近期报错摘要：")
            for task in errors[:5]:
                lines.append(
                    f"- {task.get('kind', '')} {task.get('status', '')}: "
                    f"{str(task.get('error') or '')[:160]}"
                )
        else:
            lines.append("近期报错摘要：无")
        lines.extend([
            "",
            f"请调用 retro_status 与 retro_session_context 读取设备 {device.get('device_id', '')} 的当前状态，"
            "必要时使用 retro_processes / retro_diagnose 收集只读排障信息，"
            "然后给出可执行的下一步。不要执行自由 shell，也不要声称未验证的送达。",
        ])
        text = "\n".join(lines)
        return self.redact(text) if self.hide_active() else text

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
            messagebox.showerror(WINDOW_TITLE, self.redact(f"取消失败：{exc}"))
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
        text = self.redact(text)
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text)
        self.detail_text.configure(state="disabled")

    def _on_browse(self) -> None:
        chosen = filedialog.askopenfilename(title="选择要下发的文件")
        if not chosen:
            return
        self._push_real_path = chosen
        self._updating_push_path = True
        try:
            self.push_path.set(self.redact(chosen) if self.hide_active() else chosen)
        finally:
            self._updating_push_path = False
        if not self._push_real_name.strip():
            self._push_real_name = Path(chosen).name
            self._updating_push_name = True
            try:
                self.push_name.set(self.redact(self._push_real_name)
                                   if self.hide_active() else self._push_real_name)
            finally:
                self._updating_push_name = False
        self._update_push_info()

    def _on_push(self) -> None:
        index = self.push_device_combo.current()
        if 0 <= index < len(self._push_device_ids):
            device_id = self._push_device_ids[index]
        else:
            device_text = self.push_device.get().strip()
            if not device_text:
                messagebox.showinfo(WINDOW_TITLE, "请先选择目标设备。")
                return
            device_id = device_text.split(" · ", 1)[0]
        real_path = self._push_real_path.strip() or self.push_path.get().strip()
        if not real_path:
            messagebox.showinfo(WINDOW_TITLE, "请先选择要下发的本地文件。")
            return
        remote_name = (self._push_real_name.strip()
                       or self.push_name.get().strip()
                       or Path(real_path).name)
        try:
            result = self.push_file(device_id, real_path, remote_name,
                                    overwrite=bool(self.push_overwrite.get()))
        except (DaemonError, ValueError, RuntimeError) as exc:
            messagebox.showerror(WINDOW_TITLE, f"下发失败：{exc}")
            return
        task = result.get("task") or {}
        messagebox.showinfo(
            WINDOW_TITLE,
            self.redact(
                "文件已暂存并创建下发任务。\n\n"
                f"任务 ID：{task.get('task_id', '-')}\n"
                f"文件名：{result['file']['name']}\n"
                f"大小：{result['file']['size']} 字节\n"
                f"SHA-256：{result['file']['sha256'][:16]}…"
            ),
        )
        self.refresh()

    # -- conversation workspace (all reads via /ipc/sessions) -----------
    def _set_transcript_text(self, text: str) -> None:
        text = self.redact(text)
        self._transcript_text = text
        if getattr(self, "transcript_view", None) is None:
            return
        self.transcript_view.configure(state="normal")
        self.transcript_view.delete("1.0", "end")
        self.transcript_view.insert("1.0", text)
        self.transcript_view.configure(state="disabled")

    def _build_workspace_choices(self) -> list[tuple[str, str]]:
        choices: list[tuple[str, str]] = [("全部设备", "")]
        for device in self._devices:
            if device.get("revoked_at"):
                continue
            device_id = str(device.get("device_id") or "")
            choices.append((f"{self.redact(device_id)} · {self.redact(device.get('name'))}", device_id))
        return choices

    def _sync_workspace_devices(self) -> None:
        if getattr(self, "workspace_device_combo", None) is None:
            return
        current_real = self.selected_workspace_device_id()
        choices = self._build_workspace_choices()
        self._workspace_choices = choices
        values = [display for display, _real in choices]
        self.workspace_device_combo.configure(values=values)
        if not current_real:
            reals = [real for _display, real in choices if real]
            current_real = reals[0] if len(reals) == 1 else ""
        display = next((item for item, real in choices if real == current_real), "全部设备")
        self.workspace_device.set(display)

    def select_workspace_device(self, device_id: str) -> bool:
        target = str(device_id or "").strip()
        if not target:
            return False
        choices = self._workspace_choices if self._workspace_choices else self._build_workspace_choices()
        for display, real in choices:
            if real == target:
                self.workspace_device.set(display)
                return True
        return False

    def selected_workspace_device_id(self) -> str:
        value = self.workspace_device.get().strip()
        if not value or value == "全部设备":
            return ""
        choices = self._workspace_choices if self._workspace_choices else self._build_workspace_choices()
        for display, real in choices:
            if display == value:
                return real
        return ""

    def refresh_sessions(self) -> dict[str, Any]:
        self._last_error = ""
        if self._status is None:
            self._status = self.manager.status()
        if not self._status.running or not self._status.http_port:
            self._sessions = []
            self._render_session_rows()
            self._set_transcript_text("daemon 未运行；启动 daemon 后会话列表会从 IPC 重新读取。")
            return self.workspace_snapshot()
        device_id = self.selected_workspace_device_id()
        path = "/ipc/sessions"
        if device_id:
            path += "?" + urlencode({"device_id": device_id})
        try:
            payload = self.ipc("GET", path)
            self._workspace_device = device_id
            self._sessions = [row for row in payload.get("sessions", []) if isinstance(row, dict)]
        except DaemonError as exc:
            self._last_error = f"{exc.code}: {exc.message}"
            self._sessions = []
            self.error_label.configure(text=self.redact(self._last_error))
        self._render_session_rows()
        wanted = self._selected_session_id
        known = {row.get("session_id") for row in self._sessions}
        if wanted not in known:
            active = next((row for row in self._sessions if row.get("is_active")), None)
            wanted = str((active or (self._sessions[0] if self._sessions else {})).get("session_id") or "")
        if wanted:
            self.load_session(wanted)
        else:
            self._selected_session_id = ""
            self._session_detail = {}
            self._set_transcript_text(
                "该设备暂无会话记录。\n\n发送第一条聊天消息，或点击“新建对话”开始。")
        return self.workspace_snapshot()

    def _render_session_rows(self) -> None:
        if getattr(self, "session_tree", None) is None:
            return
        self.session_tree.delete(*self.session_tree.get_children())
        self._session_rows = []
        for session in self._sessions:
            session_id = str(session.get("session_id", ""))
            if not session_id:
                continue
            title = self.redact(session.get("title") or "新对话")
            if session.get("archived"):
                title += "（归档）"
            self.session_tree.insert("", "end", iid=session_id, values=(
                "[活跃]" if session.get("is_active") else "",
                title,
                int(session.get("turn_count") or 0),
                format_iso(session.get("updated_at")),
            ))
            self._session_rows.append(session_id)
        self.workspace_count_label.configure(text=f"{len(self._session_rows)} 条会话")

    def _on_session_selected(self) -> None:
        if self._loading_session:
            return
        selection = self.session_tree.selection()
        if not selection:
            return
        self.load_session(str(selection[0]))

    def load_session(self, session_id: str) -> None:
        if self._loading_session:
            return
        if not SESSION_ID_RE.fullmatch(str(session_id or "")):
            self._set_transcript_text("会话 ID 不合法，已拒绝读取。")
            return
        self._loading_session = True
        try:
            payload = self.ipc("GET", f"/ipc/sessions/{session_id}")
            session = payload.get("session") or {}
            self._selected_session_id = session_id
            self._session_detail = session
            self._render_transcript(session)
            if self.session_tree.exists(session_id):
                self.session_tree.selection_set(session_id)
                self.session_tree.see(session_id)
        except DaemonError as exc:
            self._last_error = f"{exc.code}: {exc.message}"
            self._set_transcript_text(f"读取会话失败：{exc.code}\n{exc.message}")
        finally:
            self._loading_session = False

    def _render_transcript(self, session: dict[str, Any]) -> None:
        view = self.transcript_view
        view.configure(state="normal")
        view.delete("1.0", "end")
        meta = (
            f"标题：{session.get('title') or '新对话'}\n"
            f"会话 ID：{session.get('session_id') or '-'}\n"
            f"设备：{session.get('device_id') or '-'}    轮数：{int(session.get('turn_count') or 0)}    "
            f"更新时间：{format_iso(session.get('updated_at'))}\n"
        )
        view.insert("end", self.redact(meta), "meta")
        view.insert("end", "=" * 72 + "\n\n", "divider")
        messages = session.get("messages") or []
        if not messages:
            view.insert("end", "（该会话还没有聊天记录）\n", "meta")
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            label = "我" if role == "user" else "DSH"
            tag = "user" if role == "user" else "assistant"
            view.insert("end", f"[{format_iso(message.get('at'))}] {label}\n", tag)
            view.insert("end", self.redact(message.get("text") or "") + "\n", "body")
            tools = message.get("tools")
            if role == "assistant" and isinstance(tools, list) and tools:
                view.insert("end", self.redact(
                    "工具调用：" + ", ".join(str(name) for name in tools)) + "\n", "tool")
            view.insert("end", "-" * 72 + "\n", "divider")
        view.configure(state="disabled")
        self._transcript_text = view.get("1.0", "end-1c")

    def _selected_session(self) -> Optional[dict[str, Any]]:
        selection = self.session_tree.selection() if getattr(self, "session_tree", None) else ()
        if not selection:
            return None
        target = str(selection[0])
        return next((row for row in self._sessions if row.get("session_id") == target), None)

    def create_session(self, device_id: str = "") -> dict[str, Any]:
        target = str(device_id or self.selected_workspace_device_id()).strip()
        if not target:
            raise ValueError("请先选择具体设备（不是“全部设备”）")
        payload = self.ipc("POST", "/ipc/sessions",
                           payload={"device_id": target, "action": "new"})
        self._selected_session_id = str(payload.get("session_id") or "")
        return payload

    def activate_session(self, session_id: str, device_id: str = "") -> dict[str, Any]:
        target = str(device_id or "").strip()
        session = next((row for row in self._sessions if row.get("session_id") == session_id), None)
        if not target and session is not None:
            target = str(session.get("device_id") or "")
        if not target:
            target = self.selected_workspace_device_id()
        if not target:
            raise ValueError("无法确定会话所属设备")
        return self.ipc("POST", "/ipc/sessions", payload={
            "device_id": target, "action": "activate", "session_id": session_id,
        })

    def rename_session(self, session_id: str, title: str) -> dict[str, Any]:
        if not SESSION_ID_RE.fullmatch(str(session_id or "")):
            raise ValueError("会话 ID 不合法")
        return self.ipc("PATCH", f"/ipc/sessions/{session_id}", payload={"title": title})

    def delete_session(self, session_id: str) -> dict[str, Any]:
        if not SESSION_ID_RE.fullmatch(str(session_id or "")):
            raise ValueError("会话 ID 不合法")
        return self.ipc("DELETE", f"/ipc/sessions/{session_id}")

    def session_markdown(self, session: dict[str, Any], *, redact: bool = False) -> str:
        title = str(session.get("title") or "新对话")
        lines = [
            f"# DSH-98 对话记录 · {title}",
            "",
            f"- 会话 ID：`{session.get('session_id')}`",
            f"- 设备：`{session.get('device_id')}`",
            f"- 轮数：{int(session.get('turn_count') or 0)}",
            f"- 更新时间：{session.get('updated_at')}",
            "",
        ]
        for message in session.get("messages") or []:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            label = "我" if role == "user" else "DSH"
            lines.append(f"## {label} · {format_iso(message.get('at'))}")
            lines.append("")
            lines.append(str(message.get("text") or ""))
            lines.append("")
            tools = message.get("tools")
            if role == "assistant" and isinstance(tools, list) and tools:
                lines.append(f"**工具调用**：{', '.join(str(name) for name in tools)}")
                lines.append("")
        text = "\n".join(lines).rstrip() + "\n"
        return self.redact(text) if redact else text

    def write_session_markdown(self, session: dict[str, Any], filename: str) -> None:
        text = self.session_markdown(session, redact=self.hide_active())
        Path(filename).write_text(text, encoding="utf-8")

    def _on_workspace_new(self) -> None:
        try:
            self.create_session()
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, self.redact(f"新建对话失败：{exc}"))
            return
        self.refresh_sessions()

    def _on_workspace_activate(self) -> None:
        session = self._selected_session()
        if session is None:
            messagebox.showinfo(WINDOW_TITLE, "请先在左侧会话列表中选择一个会话。")
            return
        try:
            self.activate_session(str(session.get("session_id")), str(session.get("device_id") or ""))
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, self.redact(f"切换会话失败：{exc}"))
            return
        self.refresh_sessions()

    def _on_workspace_rename(self) -> None:
        session = self._selected_session()
        if session is None:
            messagebox.showinfo(WINDOW_TITLE, "请先在左侧会话列表中选择一个会话。")
            return
        new_title = simpledialog.askstring(
            "重命名会话", "新的标题：", parent=self.root,
            initialvalue=self.redact(session.get("title") or ""),
        )
        if not new_title or not new_title.strip():
            return
        try:
            self.rename_session(str(session.get("session_id")), new_title.strip())
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, self.redact(f"重命名失败：{exc}"))
            return
        self.refresh_sessions()

    def _on_workspace_delete(self) -> None:
        session = self._selected_session()
        if session is None:
            messagebox.showinfo(WINDOW_TITLE, "请先在左侧会话列表中选择一个会话。")
            return
        if not messagebox.askyesno(
                WINDOW_TITLE,
                self.redact(
                    f"删除会话归档“{session.get('title') or '新对话'}”？\n"
                    f"会话 {session.get('session_id')} 的聊天记录会被永久删除。"
                )):
            return
        try:
            self.delete_session(str(session.get("session_id")))
        except (DaemonError, ValueError) as exc:
            messagebox.showerror(WINDOW_TITLE, self.redact(f"删除失败：{exc}"))
            return
        self._selected_session_id = ""
        self.refresh_sessions()

    def _on_export_markdown(self) -> None:
        session = self._selected_session()
        if session is None:
            messagebox.showinfo(WINDOW_TITLE, "请先在左侧会话列表中选择一个会话。")
            return
        safe_title = re.sub(r"[\\/:*?\"<>|\s]+", "_",
                            self.redact(session.get("title") or "session"))[:40]
        filename = filedialog.asksaveasfilename(
            title="导出对话为 Markdown",
            defaultextension=".md",
            initialfile=f"{safe_title or 'session'}.md",
            filetypes=[("Markdown", "*.md"), ("所有文件", "*.*")],
        )
        if not filename:
            return
        try:
            payload = self.ipc("GET", f"/ipc/sessions/{session.get('session_id')}")
            full = payload.get("session") or session
            self.write_session_markdown(full, filename)
        except (DaemonError, OSError) as exc:
            messagebox.showerror(WINDOW_TITLE, self.redact(f"导出失败：{exc}"))
            return
        messagebox.showinfo(WINDOW_TITLE, self.redact(f"已导出：{filename}"))

    def workspace_snapshot(self) -> dict[str, Any]:
        data = {
            "device_values": (
                list(self.workspace_device_combo.cget("values"))
                if getattr(self, "workspace_device_combo", None) is not None else []
            ),
            "device": self._workspace_device,
            "sessions": [
                {
                    "session_id": row.get("session_id"),
                    "device_id": row.get("device_id"),
                    "title": row.get("title"),
                    "turn_count": row.get("turn_count"),
                    "updated_at": row.get("updated_at"),
                    "archived": row.get("archived"),
                    "is_active": row.get("is_active"),
                }
                for row in self._sessions
            ],
            "rendered_rows": len(self._session_rows),
            "session_ids": list(self._session_rows),
            "selected_session_id": self._selected_session_id,
            "transcript_text": self._transcript_text,
            "markdown": (
                self.session_markdown(self._session_detail, redact=self.hide_active())
                if self._session_detail else ""
            ),
        }
        return self._redact_obj(data) if self.hide_active() else data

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
            self.error_label.configure(text=self.redact(self._last_error))
        self._schedule_next_tick()

    # -- snapshot / lifecycle -------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        status = self._status or DaemonStatus(running=False)
        data = {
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
            "workspace": self.workspace_snapshot(),
        }
        data["hide_sensitive"] = self.hide_active()
        return self._redact_obj(data) if self.hide_active() else data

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
    parser.add_argument("--action", default="status",
                        choices=("status", "pair-code", "push-and-snapshot", "sessions", "sessions-new"))
    parser.add_argument("--device-id", default="")
    parser.add_argument("--file", default="")
    parser.add_argument("--remote-name", default="")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--hide-sensitive", action="store_true",
                        help="start the view in demo/redaction mode")
    parser.add_argument("--markdown-out", default="",
                        help="with --action sessions, write the selected session as Markdown")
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
    if args.hide_sensitive:
        view.set_hide_sensitive(True)
    payload: dict[str, Any] = {"ok": True, "action": args.action,
                               "hide_sensitive": view.hide_active()}
    try:
        if args.action == "status":
            view.refresh()
        elif args.action == "pair-code":
            view.ensure_daemon()
            pairing = view.generate_pairing_code()
            payload["pairing_code"] = view._redact_obj(pairing) if view.hide_active() else pairing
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
        elif args.action in ("sessions", "sessions-new"):
            view.ensure_daemon()
            view.refresh()
            if args.device_id:
                view.select_workspace_device(args.device_id)
            if args.action == "sessions-new":
                payload["created"] = view.create_session()
            payload["sessions"] = view.refresh_sessions()
            payload["workspace"] = view.workspace_snapshot()
            if args.markdown_out and view._session_detail:
                view.write_session_markdown(view._session_detail, args.markdown_out)
                payload["markdown_out"] = args.markdown_out
        payload["snapshot"] = view.snapshot()
    except (DaemonError, ValueError, RuntimeError) as exc:
        payload["ok"] = False
        payload["error"] = str(exc)
        payload["snapshot"] = view.snapshot()
    finally:
        view.close()
    if view.hide_active():
        payload = view._redact_obj(payload)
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
            messagebox.showerror(WINDOW_TITLE,
                                 view.redact(f"无法启动 daemon：{exc.code}\n{exc.message}"))
    return view.run()


if __name__ == "__main__":
    sys.exit(main())
