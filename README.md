# DSH-98 Bridge

[中文](#中文) | [English](#english)

![DSH-98 Bridge 在 Windows 98 SE 实机运行（内置隐藏敏感信息模式自动脱敏）](assets/win98-v120-main.png)

*Windows 98 SE 实机运行：已开启内置「隐藏敏感信息」模式，IP、设备 ID 与配对码由客户端自动遮蔽，无需后期手工打码。*  
*Real Windows 98 SE running the client with the built-in "Hide sensitive info" mode: IP addresses, device IDs and pairing codes are redacted automatically — no manual blurring required.*

Native **DeepSeek Harness (DSH)** bridge for **Windows 98 SE / Windows XP** retro
devices. The v1.3.0 plugin exposes audited device tools, manages a local daemon,
streams large downloads safely, and lets the Win98/XP chat box reuse your DSH
account model with real tool calling and persistent multi-turn context.

---

## 中文

### 简介

DSH-98 Bridge 把一台运行 **Windows 98 SE** 或 **Windows XP** 的老设备接入
[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)。台式机侧是
一个 DSH 原生插件（Cordis Host 插件），老设备侧是一个零依赖的单文件 Win32
客户端（C89 / GBK / Winsock 1.1）。

- 老设备无需安装 Python、Node.js 或任何运行时；
- 插件使用 DSH 当前 profile 的账号与模型，不需要 `DEEPSEEK_API_KEY`；
- 设备只能执行白名单能力，文件只能进入客户端 `inbox\` 沙盒。

### 架构

```text
DSH Desktop (Cordis Host)
 └─ dsh98-bridge plugin
     ├─ native tools: retro_status / retro_exec / retro_push_file
     ├─ /dsh98 command → Tkinter management view
     ├─ daemon autostart (pythonw + CREATE_NO_WINDOW, no console window)
     └─ loopback /chat bridge (X-Bridge-Token, DSH account model + tools)
          ↕ loopback IPC (X-IPC-Secret, 127.0.0.1)

DSH-98 daemon (Python, single state source)
 ├─ HTTP/1.0 gateway 0.0.0.0:8765 (GBK boundary; /pair /poll /result /chat /dl)
 └─ UDP discovery 0.0.0.0:8081

          ↕ LAN / GBK

Win98 / XP client (client/dsh98.exe, C89 + GBK, pure Win32 GUI)
```

### 核心特性

- **原生工具**：`retro_status`（设备/在线/任务）、`retro_exec`（白名单能力）、
  `retro_push_file`（本地文件/文件夹 → 设备 `inbox\`，SHA-256/CRC32 校验）；
  v1.3.0 新增 `retro_processes`、`retro_diagnose` 与 `retro_session_context`
  （在台式机原生聊天框直接读取老机器会话摘要与状态快照）。
- **带工具的聊天桥**：Win98 聊天框中的模型可查询设备、使用即时系统快照，并把
  文件排队推送到 `inbox\`；聊天阻塞期间不会等待同一设备的轮询任务。
- **守护进程静默自启**：Windows 下使用 `pythonw.exe`、`CREATE_NO_WINDOW` 和隐藏
  `STARTUPINFO`，不弹出黑色控制台窗口。
- **管理入口**：左侧栏 **DSH-98** 按钮打开单实例 Tkinter 管理视图（设备、任务、
  配对码、文件下发）。
- **自动发现与配对**：UDP 广播发现台式机；六位一次性配对码换取 32 字节设备 Token。
- **跨代际编码隔离**：DSH/外网 UTF-8，Bridge ↔ 老设备严格 GBK（`errors="replace"`）。
- **长文本完整显示**：聊天输入上限 32768 字节；回复保留原有换行（LF→CRLF），超过
  3,000 字节自动落盘 `inbox\chat_*.txt`，主日志只显示 3,000 字节预览；底部
  **查看全文** 按钮以 16 KB 分页阅读，5,000 字或 10 万字都不会撑爆 EDIT 控件。
  窗口尺寸跟随桌面工作区，640×480 也能完整露出输入行。
- **多轮连续对话上下文（v1.2.0）**：daemon 的 `SessionStore` 自动维护最近 10 轮
  （最多 20 条 / ≤16,000 字符）滑动窗口；历史按完整 `(user, assistant)` 问答对
  裁切，实时设备快照仅随最新一轮发送，重启客户端后可断点续聊。
- **双端新建对话与归档工作区（v1.2.0）**：Win98 客户端新增「新建对话」与
  「历史归档」（支持切换继续与 16 KB 分页阅读，当前会话连续写入
  `inbox\session_*.txt`）；DSH 管理伴侣新增「对话工作区」标签页（会话管理、
  只读多轮阅读、导出 Markdown）；新增 `/dsh98 new` 与 `/dsh98 sessions` 命令。
- **一键「隐藏敏感信息」（v1.2.0）**：双端各自提供复选框，开启后自动遮蔽宿主机
  IP、配对码、设备 ID、设备名、鉴权 Token 与宿主机用户路径，覆盖日志、16 KB
  阅读器、历史归档与导出的 Markdown 文件；磁盘原始记录与后台通信保持真实。
- **长时间并发下载与后台静默运行稳定性（v1.2.1）**：客户端显式链接 Open Watcom
  多线程 CRT 启动记录（`_imthread` → `__InitMultipleThread_`），为 UI 线程与网络
  工作线程的 `malloc/free` 安装堆锁，修复实机 `0xc0000005`（`0x0040df55`）崩溃；
  `WM_SIZE` 不再把最小化窗口的 0×0 客户区代入布局计算。已在真实 Windows XP SP3
  上完成长时间并发下载与最小化后台静默运行验证（0 崩溃）。
- **可审计**：操作只接受能力名，不接受自由拼接 Shell；所有任务有状态机与终态。
- **单二进制运行时自适应（v1.3.0）**：同一份 `dsh98.exe` 启动时用 `GetVersion()`
  判定 `win9x` / `nt5`。Win2K/XP 下回复预览放宽到 16,000 字节、EDIT 上限 1 MB、
  任务历史翻倍；Win98 SE/Me 严格保持 3,000 字节 / 64 KB / 100 条。运行模式与
  `os_tier` 随注册载荷、`sys.info` 快照一起上报。
- **低内存安全的大文件传输（v1.3.0）**：`file.download` 不再按 `Content-Length`
  一次性分配整块内存，改为 8 KB `recv()` 流式写 `inbox\*.part` 并增量计算
  CRC32/SHA-256；大文件按 256 KB 分块拉取，状态栏实时显示
  `正在接收: xxx (4.2/18.0 MB - 23%)`，完成后原子改名。nt5 设备单文件上限
  25 MiB、传输/轮询超时 180 s；Win98 或未上报 `os_tier` 严格 2 MiB。文件夹推送
  由 daemon 自动打包为 `.zip`。
- **只读系统排障（v1.3.0）**：新增 `proc.list`（进程名/PID/主窗口标题，≤4 KB）与
  `diag.logs`（Win2K/XP 事件日志 + IP/网关/DNS；Win98 BOOTLOG/FAULTLOG + 仅本机 IP，
  不调用 ipconfig，≤6 KB），全部只读、无控制台黑框、不开放自由 Shell；Tkinter 管理窗口新增
  「复制诊断提示词」按钮，可一键粘贴进 DSH 原生聊天框接管排障。

### 环境要求

| 位置 | 要求 |
|---|---|
| 宿主机 | Windows 10/11（x64），已安装并登录 DSH Desktop |
| 宿主机 Python | Python 3.10+（默认 `python`；可用 `DSH98_PYTHON` 指定） |
| 目标机 | Windows 98 SE 或 Windows XP，32 位，Winsock 1.1 |
| 网络 | 同一局域网；TCP 8765 与 UDP 8081 可达 |
| 构建客户端（可选） | Open Watcom v2（`tools/watcom`，`build.bat` 使用局部环境变量） |

### 安装

#### 方式一：DSH 插件市场（推荐）

插件提交到 [dsh.so](https://www.dsh.so/) / [dshplugins.ai](https://dshplugins.ai/)
后，可在 DSH 的 **设置 → 插件** 中搜索 **DSH-98 Bridge** 并安装。审核通过前，请使用
下面的 GitHub / 本地目录方式。

#### 方式二：GitHub / 源码

```powershell
git clone https://github.com/Paradise0721/dsh98-bridge.git
cd dsh98-bridge
```

在 DSH 中任选一种方式安装仓库根目录（根 `package.json` 即插件 manifest）：

- **设置 → 插件 → 添加插件**，选择仓库根目录；
- 或在 DSH 对话中调用：
  ```text
  plugin_manager install_bundle target=<repo>
  ```

安装后确认插件状态为 `application: applied`、`warnings: []`，左侧栏出现 **DSH-98**。

常用环境变量（均可选）：

| 变量 | 说明 |
|---|---|
| `DSH98_PYTHON` | 宿主机 Python 路径；默认 `python` |
| `DSH98_REPO_ROOT` | 仓库根；默认取插件源码目录父级 |
| `DSH98_DATA_DIR` | daemon 数据目录；默认 `%LOCALAPPDATA%\DSH98` |

#### Win98 / XP 客户端

从 GitHub Releases 下载 `dsh98-client-win98-xp-v1.3.0.zip`，解压得到：

```text
dsh98.exe
使用说明_Win98_XP.txt
```

把 `dsh98.exe` 放到老设备上的任意目录（推荐 `C:\DSH98\`），双击运行。首次使用
需要配对：

1. 在 DSH 对话输入 `/dsh98 code`，得到六位一次性配对码（600 秒有效）；
2. 在客户端输入台式机地址/端口与配对码，点击 **配对并连接**；
3. 配对成功后 Token 保存在客户端同目录 `dsh98_client.ini`，后续自动重连。

也可以从源码自行编译：

```bat
build.bat client
:: 产物：client\dsh98.exe
```

### 使用

```text
/dsh98                  打开 Tkinter 管理视图（设备 / 任务 / 配对码 / 文件下发）
/dsh98 status           输出 daemon 与设备摘要
/dsh98 code             生成六位一次性配对码
/dsh98 new [device_id]  为设备开启新对话（省略 device_id 时自动选择唯一设备）
/dsh98 sessions [device_id]  列出近期会话归档摘要
```

在 Win98 聊天框里可以直接说：

- “查看这台设备的系统信息” → 使用客户端随聊天附带的快照回答；
- “把文件推到设备” → 排队到本条回复后写入 `inbox\`；
- 设备离线或任务超时会如实说明，不会伪造成功。

### v1.2.0 实机演示

以下截图均来自真实 **Windows 98 SE 4.10.2222** 虚拟机；全部使用客户端内置的
「隐藏敏感信息」模式自动脱敏，没有后期手工打码。

| 多轮连续对话上下文 | 16 KB 分页阅读器 |
|---|---|
| ![多轮连续对话上下文记忆](assets/win98-v120-context.png) | ![16 KB 分页阅读器浏览 3826 字节长回复](assets/win98-v120-reader.png) |
| 模型记住上一轮的测试暗号与系统版本，验证 daemon 滑动上下文窗口与聊天桥联动。 | 「查看全文」以 16 KB/页打开 3,826 字节长回复，状态栏显示第 1/1 页，长文本不撑爆控件。 |

| 新建对话与上下文隔离 |
|---|
| ![新建对话开启独立会话](assets/win98-v120-new-session.png) |
| 点击「新建对话」开启独立会话：旧会话的暗号不再被带入，模型明确回答“不知道”，验证上下文隔离。 |

### v1.3.0 实机演示（OS 自适应 · 25 MiB 分块传输 · 只读排障）

以下截图来自真实虚拟机（Windows 98 SE 4.10.2222 与 Windows XP SP3 5.1.2600），
运行的是同一枚 127,488 字节的 `dsh98.exe` 单二进制；全部开启客户端内置
「隐藏敏感信息」模式，IP、设备 ID 与配对码在界面内自动遮蔽为
`[IP已隐藏]` / `dev-****`，没有后期手工打码。

| Windows XP：增强模式 + 22 MiB 分块传输实时进度 |
|---|
| ![Windows XP 客户端推送 22 MiB 时的实时进度](assets/xp-v130-progress.png) |
| 同一二进制在 XP 上识别为 `os_tier=nt5`（日志 EDIT 1048576 字节、回复预览 16000 字节）；顶部状态栏实时显示 `正在接收: v130-demo-22MiB.bin (17.0/22.0 MB - 77%)`，后台按 256 KB 分块拉取、逐块校验 CRC32，整文件 SHA-256 一致后由 `.part` 原子改名。 |

| Windows 98：保底模式 + 8 项能力 + 只读排障 |
|---|
| ![Windows 98 客户端显示保底模式、8 项能力与健康摘要](assets/win98-v130-diag.png) |
| 同一二进制在 Win98 SE 上识别为 `os_tier=win9x`（EDIT 65535 字节、预览 3000 字节）；任务记录可见 `diag.logs`、`proc.list` 与两轮问答，主日志的回答里列出 8 项白名单能力，并给出内存/磁盘健康摘要与下一步排障建议。 |

| 宿主机管理 companion（Tkinter 纯视图，脱敏） |
|---|
| ![脱敏的管理视图显示双设备与「复制诊断提示词」按钮](assets/host-v130-companion.png) |
| `/dsh98 gui` 管理视图：设备 ID/名称自动脱敏、配对码未生成，两台在线设备的代际（win98/winxp）与能力一览，并提供「复制诊断提示词」按钮把当前设备状态整理成可粘贴的排障提示词（仅经 loopback IPC 只读获取）。 |

### 端口、权限与安全边界

- **只用于局域网**：daemon 监听 `0.0.0.0:8765`（HTTP）与 `0.0.0.0:8081`（UDP
  发现），面向同一局域网内已配对设备。**不要把端口映射/转发到公网**；防火墙只需
  放行 `LocalSubnet`。不建议在不可信共享网络使用。
- **配对**：六位一次性码，默认 600 秒；每 IP 每分钟最多 5 次失败；设备 Token 为
  32 字节随机值，服务端只保存 SHA-256，不存明文。
- **本地 IPC**：管理视图与 MCP 只经 `127.0.0.1` + 随机 `IPC_SECRET` 访问 daemon。
- **白名单操作**：客户端只声明 8 项能力：`sys.info`、`fs.list`、`fs.read`、
  `file.download`、`chat`、`diag.snapshot`、`proc.list`、`diag.logs`；不声明
  `fs.push`。不接受任意 Shell。
- **文件沙盒**：`file.download` 只能写入客户端同目录 `inbox\`，先写 `.part` 再
  `MoveFileA`；拒绝路径穿越、绝对路径、盘符、UNC、ADS、保留设备名与敏感系统文件名；
  默认单文件上限 2 MiB，设备显式上报 `os_tier=nt5` 时放宽到 25 MiB，并校验
  SHA-256/CRC32 与分块 CRC。
- **聊天桥**：只监听 `127.0.0.1`，使用每次启动随机 Token；系统信息用客户端快照回答；
  同设备 `retro_exec` 在聊天阻塞期间直接拒绝，文件推送 queue-only，回复后设备才下载。
- **不执行下载物**：桥内下载工具只接受公开 http(s)（拒绝回环/私网/链路本地/凭据
  URL），下载到宿主机临时目录后推送，绝不安装或运行。
- **数据位置**：`%LOCALAPPDATA%\DSH98`（daemon.json、security.json、tasks.json、
  audit.log、share/ 等）；客户端配置在 `dsh98.exe` 同目录。

### 构建与测试

```powershell
cmd /c build.bat client        # client\dsh98.exe
cmd /c build.bat clienttest    # build\dsh98_clienttest.exe（自动化 harness）
cmd /c build.bat verify        # build\verify_win98.exe
python tests/test_phase1.py    # daemon/security/core   286 checks
python tests/test_phase2.py    # MCP stdio               51 checks
python tests/test_phase3.py    # C89/GBK client         412 checks
python tests/test_phase4.py    # Tkinter pure view      165 checks
# 合计 914 checks，0 failed
```

### 许可证

[MIT](LICENSE)。图标与源码均由本项目贡献者原创或按兼容许可证提供。

---

## English

### Overview

DSH-98 Bridge connects a **Windows 98 SE** or **Windows XP** machine to
[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness). The host side
is a native DSH plugin (Cordis Host plugin); the retro side is a zero-dependency,
single-file Win32 client written in ANSI C89 with GBK and Winsock 1.1.

- The retro device needs no Python, Node.js, or extra runtime.
- The plugin uses the current DSH profile's account and model; no
  `DEEPSEEK_API_KEY` is required.
- The device can execute only whitelisted capabilities, and files can land only in
  the client-side `inbox\` sandbox.

### Architecture

```text
DSH Desktop (Cordis Host)
 └─ dsh98-bridge plugin
     ├─ native tools: retro_status / retro_exec / retro_push_file
     ├─ /dsh98 command → Tkinter management view
     ├─ daemon autostart (pythonw + CREATE_NO_WINDOW, no console window)
     └─ loopback /chat bridge (X-Bridge-Token, DSH account model + tools)
          ↕ loopback IPC (X-IPC-Secret, 127.0.0.1)

DSH-98 daemon (Python, single source of state)
 ├─ HTTP/1.0 gateway 0.0.0.0:8765 (GBK boundary; /pair /poll /result /chat /dl)
 └─ UDP discovery 0.0.0.0:8081

          ↕ LAN / GBK

Win98 / XP client (client/dsh98.exe, C89 + GBK, pure Win32 GUI)
```

### Features

- **Native tools**: `retro_status` (devices/online/tasks), `retro_exec`
  (whitelisted capabilities), and `retro_push_file` (local file/folder → device
  `inbox\`, SHA-256/CRC32 verified). v1.3.0 adds `retro_processes`,
  `retro_diagnose`, and `retro_session_context` (read a device's conversation
  summary and latest snapshot from the desktop DSH chat).
- **Tool-calling chat bridge**: the model in the Win98 chat can inspect devices,
  answer from a fresh device snapshot, and queue file pushes to `inbox\` without
  deadlocking on the device's own polling loop.
- **Silent daemon autostart**: uses `pythonw.exe`, `CREATE_NO_WINDOW`, and a hidden
  `STARTUPINFO` on Windows; no black console window.
- **Management entry**: the **DSH-98** sidebar button opens a single-instance
  Tkinter view (devices, tasks, pairing code, file delivery).
- **Discovery and pairing**: UDP broadcast discovery; a six-digit one-time code
  exchanges a 32-byte device token.
- **Encoding boundary**: UTF-8 inside DSH; strict GBK between the bridge and the
  retro device (`errors="replace"`).
- **Long-text fidelity**: the chat input accepts 32 KB; replies keep their line
  breaks (LF normalised to CRLF), replies above 3,000 bytes are spilled to
  `inbox\chat_*.txt` with only a 3,000-byte preview in the run log, and the
  **查看全文** reader pages through the complete file 16 KB at a time so even a
  100,000-character answer cannot overload the Win9x EDIT control. The window
  follows the desktop work area, so a 640×480 display still shows the send row.
- **Multi-turn conversation context (v1.2.0)**: the daemon's `SessionStore`
  keeps the most recent 10 turns (at most 20 messages / 16,000 characters) in a
  sliding window. History is clipped on complete `(user, assistant)` pairs, the
  live device snapshot is attached only to the newest turn, and a restarted
  client can resume the same conversation.
- **New conversation and archive workspace on both sides (v1.2.0)**: the Win98
  client adds **New conversation** and **History archive** (resume, 16 KB paged
  reading, continuous `inbox\session_*.txt`); the DSH companion adds a
  **Conversation workspace** tab (session management, read-only transcript,
  Markdown export); `/dsh98 new` and `/dsh98 sessions` commands are available.
- **One-click Hide sensitive info (v1.2.0)**: an independent checkbox on both
  sides masks host IPs, pairing codes, device IDs/names, auth tokens and host
  user paths across the log, the 16 KB reader, archive history and exported
  Markdown. On-disk transcripts and background traffic keep their real values.
- **Long-running download and minimised-idle stability (v1.2.1)**: the client now
  force-links Open Watcom's multi-threaded CRT start-up record (`_imthread` →
  `__InitMultipleThread_`), which installs the heap locks used by the UI thread
  and the network worker thread; this fixes the observed `0xc0000005`
  (`0x0040df55`) crash. `WM_SIZE` no longer feeds a minimised window's 0×0 client
  rect into the layout maths. Verified on a real Windows XP SP3 machine with
  long concurrent downloads while minimised (zero crashes).
- **Auditable**: only capability names, never free-form shell; every task has a
  state machine and a terminal state.
- **Single-binary runtime adaptation (v1.3.0)**: the same `dsh98.exe` probes the
  OS with `GetVersion()` and selects `win9x` or `nt5`. Win2K/XP lifts the reply
  preview to 16,000 bytes, the EDIT limit to 1 MB and doubles task history;
  Win98 SE/Me keeps 3,000 bytes / 64 KB / 100 rows. The mode and `os_tier` are
  reported in the registration payload and `sys.info` snapshot.
- **Low-memory large transfers (v1.3.0)**: `file.download` no longer allocates
  the whole `Content-Length`; it streams 8 KB `recv()` blocks into
  `inbox\*.part` while updating CRC32/SHA-256, pulls large files in 256 KB
  ranges, shows live progress in the status bar and atomically renames on
  completion. nt5 devices get a 25 MiB / 180 s budget; win9x or missing
  `os_tier` stays at 2 MiB. Folder pushes are zipped transparently.
- **Read-only troubleshooting (v1.3.0)**: new `proc.list` (process name/PID/main
  window title, ≤4 KB) and `diag.logs` (Win2K/XP event log + IP/gateway/DNS;
  Win98 BOOTLOG/FAULTLOG + local IP only, no ipconfig, ≤6 KB) capabilities. Both
  are read-only, use
  no console window, and never expose a free-form shell. The Tkinter view adds a
  **Copy diagnostic prompt** button for the desktop DSH chat.

### Requirements

| Side | Requirement |
|---|---|
| Host | Windows 10/11 (x64) with DSH Desktop installed and signed in |
| Host Python | Python 3.10+ (`python` by default; override with `DSH98_PYTHON`) |
| Target | Windows 98 SE or Windows XP, 32-bit, Winsock 1.1 |
| Network | Same LAN; TCP 8765 and UDP 8081 reachable |
| Client build (optional) | Open Watcom v2 (`tools/watcom`; `build.bat` uses local env only) |

### Installation

#### Option 1: DSH plugin marketplace (recommended)

Once listed on [dsh.so](https://www.dsh.so/) / [dshplugins.ai](https://dshplugins.ai/),
install **DSH-98 Bridge** from **Settings → Plugins**. Until then, use the GitHub or
local-directory option below.

#### Option 2: GitHub / source

```powershell
git clone https://github.com/Paradise0721/dsh98-bridge.git
cd dsh98-bridge
```

Install the repository root in DSH (the root `package.json` is the plugin manifest):

- **Settings → Plugins → Add plugin**, select the repository root; or
- call in DSH:
  ```text
  plugin_manager install_bundle target=<repo>
  ```

Confirm `application: applied`, `warnings: []`, and the **DSH-98** sidebar entry.

Optional environment variables:

| Variable | Purpose |
|---|---|
| `DSH98_PYTHON` | Host Python path (default `python`) |
| `DSH98_REPO_ROOT` | Repository root (defaults to the plugin source parent) |
| `DSH98_DATA_DIR` | Daemon data directory (default `%LOCALAPPDATA%\DSH98`) |

#### Windows 98 / XP client

Download `dsh98-client-win98-xp-v1.3.0.zip` from GitHub Releases. It contains:

```text
dsh98.exe
使用说明_Win98_XP.txt
```

Place `dsh98.exe` anywhere on the retro machine (recommended `C:\DSH98\`) and run
it. First use requires pairing:

1. In DSH, run `/dsh98 code` to get a six-digit one-time code (600 seconds);
2. Enter the host address/port and the code in the client, then click
   **Pair and connect**;
3. The token is saved in `dsh98_client.ini` beside the client for later reconnects.

Build from source instead:

```bat
build.bat client
:: output: client\dsh98.exe
```

### Usage

```text
/dsh98          open the Tkinter management view (devices / tasks / pairing / files)
/dsh98 status   print daemon and device summary
/dsh98 code     generate a six-digit one-time pairing code
/dsh98 new [device_id]       start a new conversation for a device
/dsh98 sessions [device_id]  list recent conversation archives
```

In the Win98 chat you can say:

- "Show this device's system information" → answered from the snapshot attached by
  the client;
- "Push this file to the device" → queued and executed after the current reply;
- Offline devices and timed-out tasks are reported honestly; success is never
  fabricated.

### v1.2.0 live demo

All screenshots below come from a real **Windows 98 SE 4.10.2222** virtual machine.
They use the client's built-in **Hide sensitive info** mode, so no manual blurring
was applied.

| Multi-turn conversation context | 16 KB paged reader |
|---|---|
| ![Multi-turn context memory](assets/win98-v120-context.png) | ![16 KB reader showing a 3,826-byte reply](assets/win98-v120-reader.png) |
| The model recalls the previous test code and OS version, proving the daemon's sliding context window and the chat bridge work together. | **View full text** opens the 3,826-byte reply at 16 KB per page; the status bar shows page 1/1 without overloading the Win9x EDIT control. |

| New conversation and context isolation |
|---|
| ![New conversation starts an isolated session](assets/win98-v120-new-session.png) |
| **New conversation** starts an isolated session: the previous session's test code is no longer in context and the model explicitly answers that it does not know it, proving context isolation. |

### v1.3.0 live demo (runtime OS adaptation · 25 MiB ranged transfers · read-only diagnostics)

Screenshots below come from real virtual machines (Windows 98 SE 4.10.2222 and
Windows XP SP3 5.1.2600) running the **same 127,488-byte `dsh98.exe`**. The
client's built-in **Hide sensitive info** mode is on, so IPs, device ids and the
pairing code are masked in the UI (`[IP已隐藏]` / `dev-****`); nothing was
blurred afterwards.

| Windows XP: enhanced tier + live 22 MiB transfer progress |
|---|
| ![Live progress while pushing 22 MiB to the XP client](assets/xp-v130-progress.png) |
| The same binary probes as `os_tier=nt5` on XP (1048576-byte log EDIT, 16000-byte reply preview); the status bar shows `正在接收: v130-demo-22MiB.bin (17.0/22.0 MB - 77%)` while the client pulls 256 KB ranges, verifies each chunk CRC32 and the whole-file SHA-256, then renames `.part` atomically. |

| Windows 98: fallback tier + 8 capabilities + read-only diagnostics |
|---|
| ![Win98 client showing the fallback tier, 8 capabilities and a health summary](assets/win98-v130-diag.png) |
| The same binary probes as `os_tier=win9x` on Win98 SE (65535-byte log EDIT, 3000-byte preview); the task list shows `diag.logs`, `proc.list` and two chat turns, and the run log lists the eight whitelisted capabilities plus a memory/disk health summary with next-step advice. |

| Host management companion (pure-view Tkinter, redacted) |
|---|
| ![Redacted management view with both devices and the copy-diagnostic-prompt button](assets/host-v130-companion.png) |
| `/dsh98 gui` shows both online devices with their generation (win98/winxp) and capability lists, masks ids/names automatically, and offers **Copy diagnostic prompt** to turn the current device state into a paste-ready troubleshooting prompt (read-only over loopback IPC). |

### Ports, permissions, and security boundary

- **LAN only**: the daemon listens on `0.0.0.0:8765` (HTTP) and `0.0.0.0:8081`
  (UDP discovery) for paired devices on the same LAN. **Never port-forward or expose
  these ports to the public internet.** Allow only `LocalSubnet` in the firewall;
  avoid untrusted shared networks.
- **Pairing**: six-digit one-time code, 600 seconds by default; at most five failed
  attempts per IP per minute; device tokens are 32 random bytes and only their
  SHA-256 is stored.
- **Local IPC**: the management view and MCP use `127.0.0.1` plus a random
  `IPC_SECRET`.
- **Whitelisted operations**: the client declares exactly eight capabilities:
  `sys.info`, `fs.list`, `fs.read`, `file.download`, `chat`, `diag.snapshot`,
  `proc.list`, `diag.logs`; it does **not** declare `fs.push`. Free-form shell
  commands are rejected.
- **File sandbox**: `file.download` writes only to the client's `inbox\` (`.part`
  then `MoveFileA`); traversal, absolute paths, drive letters, UNC, ADS, reserved
  device names, and sensitive system filenames are rejected. Default limit: 2 MiB,
  raised to 25 MiB only when the device reports `os_tier=nt5`, verified with
  SHA-256/CRC32 and per-chunk CRC.
- **Chat bridge**: loopback-only, per-launch random token; system information comes
  from the client snapshot; same-device `retro_exec` is rejected while the device is
  waiting for a reply, and file pushes are queue-only.
- **No execution of downloads**: the private download tool accepts public http(s)
  only (loopback/private/link-local/credential URLs are rejected), downloads to a
  host temp directory, then pushes to `inbox\`; it never installs or runs the file.
- **Data location**: `%LOCALAPPDATA%\DSH98` (daemon.json, security.json, tasks.json,
  audit.log, share/, …); client config lives beside `dsh98.exe`.

### Build and test

```powershell
cmd /c build.bat client        # client\dsh98.exe
cmd /c build.bat clienttest    # build\dsh98_clienttest.exe (automation harness)
cmd /c build.bat verify        # build\verify_win98.exe
python tests/test_phase1.py    # daemon/security/core   286 checks
python tests/test_phase2.py    # MCP stdio               51 checks
python tests/test_phase3.py    # C89/GBK client         412 checks
python tests/test_phase4.py    # Tkinter pure view      165 checks
# total: 914 checks, 0 failed
```

### License

[MIT](LICENSE). Icons and source are original or provided under compatible licenses.
