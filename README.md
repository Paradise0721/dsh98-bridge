# DSH-98 Bridge

Native **DeepSeek Harness (DSH)** bridge for **Windows 98 SE / Windows 2000 / Windows XP** retro machines.

[中文](#中文) | [English](#english)

> 台式机原生插件 + 老设备零依赖单文件客户端：让 20 多年前的机器用上当前 DSH 账号模型、工具调用、双向文件传输、本地只读排障与多模态看图。  
> A native DSH plugin plus a zero-dependency single-file client: bring current DSH models, tool calling, two-way file transfer, local read-only diagnostics and multimodal vision to machines from the late 1990s.

## v1.4.0 实机演示 / Live demo

Both screenshots come from real virtual machines running the same v1.4.0 `dsh98.exe` with the client's built-in **Hide sensitive info** mode on (IPs, device ids and pairing codes are masked in the UI, with no post-processing). The same binary reports `os_tier=win9x` on Windows 98 SE and `os_tier=nt5` on Windows XP.

| Windows XP SP3：工具箱 [1] 驱动检查 + 模型分析 |
|---|
| ![Windows XP SP3 running the v1.4.0 toolbox driver check with the model's Code 24 analysis](assets/xp-v140-toolbox.png) |
| **Windows XP SP3**：`[1] 驱动检查` 在本地完成只读采集后交给模型；回复指出唯一异常为 Serial 设备（Code 24），并给出排查建议。 / **Windows XP SP3**: local `[1]` driver collection followed by the model's analysis (a single Serial device, Code 24). |

| Windows 98 SE 4.10.2222：v1.4.0 工具箱菜单 |
|---|
| ![Windows 98 SE running the v1.4.0 toolbox menu](assets/win98-v140-toolbox.png) |
| **Windows 98 SE 4.10.2222**：点击「工具箱」后显示 `[1]~[8]` 编号菜单和「工具箱模式」状态；菜单本身不发起网络请求，脱敏模式已开启。 / **Windows 98 SE 4.10.2222**: the `[1]`–`[8]` toolbox menu and Toolbox mode status; opening the menu makes no network request. |

---

## 中文

### 项目价值

DSH-98 Bridge 把 **Windows 98 SE / Windows 2000 / Windows XP** 老机器接入 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)。台式机侧是 DSH 原生插件，老设备侧只有一个零依赖的 `dsh98.exe`（C89 / GBK / Win32 GUI / Winsock 1.1）。老机器不需要安装 Python、Node.js 或任何运行时；插件直接使用当前 DSH profile 的账号与模型，不需要 `DEEPSEEK_API_KEY`。设备只能执行白名单能力，文件只能进入客户端 `inbox\` 沙盒。

### v1.4.0 核心特性

- **零依赖单文件复古客户端（Win98 SE / Win2K / XP 自适应）**：同一枚 `dsh98.exe` 启动时自动判断 `win9x` / `nt5`。Win98 SE / Me 走保底模式（3,000 字节回复预览、64 KB 日志上限、2 MiB 文件上限）；Win2K / XP 走增强模式（16,000 字节预览、1 MB 日志上限、25 MiB 文件上限）。
- **双向大文件传输与断点续传**：host→device 使用 256 KiB 分块与 HTTP 206 续传（`inbox\*.part` + 前缀 CRC32 校验，冲突 409 自动从头重下）；device→host 支持 `outbox\` 主动 `POST /upload` 与受控 `fs.pull` 回传；整文件 SHA-256/CRC32 校验、原子改名、nt5 最高 25 MiB / win9x 严格 2 MiB。文件夹推送自动打包为 `.zip`。
- **本地零消耗「工具箱」**：主窗口「工具箱」按钮进入 `1~8` 编号模式，点击菜单本身不发起网络请求；`[1]~[4]` 纯本地只读采集后再交给模型，`[5]/[7]` 只上传不调用模型，`[6]/[8]` 上传后再调用模型，`[7]/[8]` 先由 UI 线程最小化窗口、用 GDI 抓取全屏 BMP 再还原；`0` 取消。编号说明见下表。
- **双端脱敏模式**：客户端与 Tkinter 管理视图各有一键「隐藏敏感信息」；自动遮蔽 IP、配对码、设备 ID/名称、Token 与宿主用户路径，覆盖日志、16 KB 阅读器、历史归档与导出 Markdown；磁盘原文与后台通信保持真实。
- **原生插件与多模态附件**：`retro_status`、`retro_exec`、`retro_push_file`、`retro_processes`、`retro_diagnose`、`retro_session_context`、`retro_pull_file`、`retro_screenshot`；`/chat` 附件最多 16 项且只能是 `<data_dir>/pulls/<device_id>/` 内的普通文件，BMP 截图在主机侧转成标准 RGB PNG 后注入多模态上下文。
- **可审计**：只接受能力名，不接受自由拼接 Shell；每个任务有状态机与终态；管理视图和 MCP 只经 `127.0.0.1` + 随机 `IPC_SECRET` 读取 daemon 状态。

### 工具箱 1~8 速查

| 编号 | 功能 | 说明 |
|---|---|---|
| 1 | 驱动异常排查 | PnP 异常设备（仅 `Problem != 0`）+ 启动驱动加载失败；只读 |
| 2 | 蓝屏筛查 | NT5 事件日志 1001/1003 + Minidump 元信息；Win9x 扫 FAULTLOG/BOOTLOG |
| 3 | 空间清理建议 | 统计临时目录、缓存、回收站与大文件，只给建议，不删除 |
| 4 | 系统信息 | 合并 `sys.info` 与 `diag.snapshot` |
| 5 | 一键上传 | 递归上传 `outbox\`，不调用模型 |
| 6 | 上传并分析 | 上传后把附件路径/清单交给模型（最多 16 项） |
| 7 | 最小化截屏 | 最小化 → GDI 抓全屏 BMP → 还原并上传，不调用模型 |
| 8 | 截屏并分析 | 同 `[7]`，再以图像附件调用多模态模型 |

### 架构

```text
DSH Desktop (Cordis Host)
 └─ dsh98-bridge plugin
     ├─ native tools + /dsh98 command + Tkinter pure-view companion
     └─ loopback /chat bridge (current DSH account model + tools)
          ↕ loopback IPC (X-IPC-Secret, 127.0.0.1)

DSH-98 daemon (Python, single state source)
 ├─ HTTP 0.0.0.0:8765  (/pair /poll /result /chat /dl /upload)
 └─ UDP 0.0.0.0:8081   (discovery)
          ↕ LAN / GBK (Win98/XP text boundary)

Win98 / Win2K / XP client (client/dsh98.exe, C89 + GBK, pure Win32 GUI)
```

### 快速上手

| 位置 | 要求 |
|---|---|
| 宿主机 | Windows 10/11（x64），已安装并登录 DSH Desktop |
| 宿主机 Python | Python 3.10+（默认 `python`；可用 `DSH98_PYTHON` 指定） |
| 目标机 | Windows 98 SE / Windows 2000 / Windows XP，32 位，Winsock 1.1 |
| 网络 | 同一局域网；TCP 8765 与 UDP 8081 可达 |
| 客户端构建（可选） | Open Watcom v2（`tools/watcom`，`build.bat` 使用局部环境变量） |

1. **安装插件**：在 DSH 的 **设置 → 插件 → 添加插件** 中选择仓库根目录（根 `package.json` 即 manifest）；或在 DSH 中执行 `plugin_manager install_bundle target=<repo>`。确认状态为 `application: applied`，左侧栏出现 **DSH-98**。
2. **获取客户端**：从 GitHub Releases 下载 `dsh98-client-win98-xp-v1.4.0.zip`，解压得到 `dsh98.exe` 与说明文件，把 `dsh98.exe` 放到老设备任意目录（推荐 `C:\DSH98\`）。也可自行编译：`build.bat client` → `client\dsh98.exe`。
3. **首次配对**：在 DSH 输入 `/dsh98 code` 获取六位一次性配对码（600 秒有效）；在客户端填写台式机地址/端口与配对码，点击 **配对并连接**。Token 保存在客户端同目录 `dsh98_client.ini`，之后自动重连。
4. **开始使用**：在客户端输入框直接聊天，或点击「工具箱」使用 1~8 本地诊断、截图与上传；`/dsh98` 打开 Tkinter 管理视图。

常用命令：

| 命令 | 作用 |
|---|---|
| `/dsh98` 或 `/dsh98 gui` | 打开 Tkinter 管理视图（设备、任务、配对码、文件下发、对话工作区） |
| `/dsh98 status` | 输出 daemon 与设备摘要 |
| `/dsh98 code` | 生成六位一次性配对码 |
| `/dsh98 new [device_id]` | 为设备开启新对话 |
| `/dsh98 sessions [device_id]` | 列出近期会话归档 |

可选环境变量：`DSH98_PYTHON`（宿主机 Python 路径）、`DSH98_REPO_ROOT`（仓库根）、`DSH98_DATA_DIR`（daemon 数据目录，默认 `%LOCALAPPDATA%\DSH98`）。

### 端口、权限与安全边界

- **仅限局域网**：daemon 监听 HTTP `0.0.0.0:8765` 与 UDP `0.0.0.0:8081`；不要把端口映射或转发到公网，防火墙只需放行 `LocalSubnet`。
- **配对**：六位一次性码，默认 600 秒；每 IP 每分钟最多 5 次失败；设备 Token 为 32 字节随机值，服务端只保存 SHA-256。
- **白名单能力**：客户端声明 10 项能力：`sys.info`、`fs.list`、`fs.read`、`file.download`、`chat`、`diag.snapshot`、`proc.list`、`diag.logs`、`fs.pull`、`screen.capture`；不声明 `fs.push`，不接受任意 Shell。
- **文件沙盒**：host→device 只写客户端 `inbox\`（`.part` 后原子改名），拒绝路径穿越、绝对路径、UNC、ADS 与保留设备名；device→host 只允许 `share\` / `inbox\` / `outbox\` 的受控上传，落在 `<data_dir>/pulls/<device_id>/`；`/chat` 附件同样只接受该目录内的普通文件。
- **聊天桥**：只监听 `127.0.0.1`，每次启动使用随机 Token；设备等待回复期间，同设备 `retro_exec` 直接拒绝，文件推送 queue-only；不自动执行下载物。
- **数据位置**：`%LOCALAPPDATA%\DSH98`（`daemon.json`、`security.json`、`tasks.json`、`audit.log`、`sessions/`、`share/`、`pulls/` 等）；客户端配置在 `dsh98.exe` 同目录。

### 构建与测试

```powershell
cmd /c build.bat client        # client\dsh98.exe
cmd /c build.bat clienttest    # build\dsh98_clienttest.exe（自动化 harness）
python tests/test_phase1.py    # daemon / security / core
python tests/test_phase2.py    # MCP stdio（历史兼容）
python tests/test_phase3.py    # C89/GBK client + 真实 Win32 GUI
python tests/test_phase4.py    # Tkinter 纯视图
```

当前代码基线：**Phase 1/2/3/4 = 367/51/553/165，合计 1,136 项，0 失败**（v1.4.0 Gate 1/2 验收；本次仅更新文档与发行包，未改源码）。

### 许可证

[MIT](LICENSE)。图标与源码均由本项目贡献者原创或按兼容许可证提供。

---

## English

### Overview

DSH-98 Bridge connects **Windows 98 SE / Windows 2000 / Windows XP** machines to [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness). The host side is a native DSH plugin; the retro side is a single zero-dependency `dsh98.exe` (C89 / GBK / Win32 GUI / Winsock 1.1). The old machine needs no Python, Node.js or other runtime. The plugin uses the current DSH profile's account and model, so no `DEEPSEEK_API_KEY` is required. The device can run only whitelisted capabilities, and files can land only in the client-side `inbox\` sandbox.

### v1.4.0 highlights

- **Zero-dependency single-file client (Win98 SE / Win2K / XP adaptive)**: the same `dsh98.exe` probes `win9x` / `nt5` at startup. Win98 SE / Me stays on the fallback tier (3,000-byte reply preview, 64 KB log limit, 2 MiB file limit); Win2K / XP uses the enhanced tier (16,000-byte preview, 1 MB log limit, 25 MiB file limit).
- **Bidirectional large-file transfer with resume**: host→device uses 256 KiB ranges and HTTP 206 resume (`inbox\*.part` plus a prefix CRC32 check; a conflict returns 409 and restarts from zero); device→host supports proactive `POST /upload` from `outbox\` and controlled `fs.pull`; whole-file SHA-256/CRC32 verification, atomic rename, 25 MiB on nt5 / strictly 2 MiB on win9x. Folder pushes are zipped automatically.
- **Local zero-cost toolbox**: the **Toolbox** button opens the `1`–`8` menu and makes no network request by itself. `1` driver anomaly check, `2` blue-screen screening, `3` disk-cleanup advice, `4` system info, `5` upload only, `6` upload + analyze, `7` minimise and GDI screenshot, `8` screenshot + image analysis, `0` cancel. `1`–`4` collect locally read-only and only then call the model; `5/7` upload without calling the model; `6/8` upload and then analyze; `7/8` minimise the UI, capture the full screen as BMP, and restore.
- **Redaction mode on both ends**: the client and the Tkinter management view each have a **Hide sensitive info** checkbox. It masks IPs, pairing codes, device ids/names, tokens and host user paths across the log, 16 KB reader, history archive and exported Markdown; on-disk transcripts and background traffic stay real.
- **Native tools and multimodal attachments**: `retro_status`, `retro_exec`, `retro_push_file`, `retro_processes`, `retro_diagnose`, `retro_session_context`, `retro_pull_file`, `retro_screenshot`. `/chat` accepts up to 16 attachments and only regular files under `<data_dir>/pulls/<device_id>/`; BMP screenshots are transcoded to true-colour RGB PNG on the host and injected as multimodal content.
- **Auditable**: only capability names, never free-form shell; every task has a state machine and a terminal state; the management view and MCP read daemon state only over `127.0.0.1` with a random `IPC_SECRET`.

### Toolbox quick reference (1–8)

| # | Function | Notes |
|---|---|---|
| 1 | Driver anomaly check | PnP devices with `Problem != 0` plus boot-time driver load failures; read-only |
| 2 | Blue-screen screening | NT5 event log 1001/1003 + Minidump metadata; Win9x FAULTLOG/BOOTLOG |
| 3 | Disk-cleanup advice | Reports temp/cache/recycle-bin/large-file sizes; never deletes |
| 4 | System information | Combines `sys.info` and `diag.snapshot` |
| 5 | Upload only | Recursively uploads `outbox\`; no model call |
| 6 | Upload + analyze | Uploads, then sends attachment paths/list to the model (max 16) |
| 7 | Minimised screenshot | Minimise → GDI full-screen BMP → restore and upload; no model call |
| 8 | Screenshot + analyze | Same as `7`, then calls the multimodal model with the image |

### Architecture

```text
DSH Desktop (Cordis Host)
 └─ dsh98-bridge plugin
     ├─ native tools + /dsh98 command + Tkinter pure-view companion
     └─ loopback /chat bridge (current DSH account model + tools)
          ↕ loopback IPC (X-IPC-Secret, 127.0.0.1)

DSH-98 daemon (Python, single state source)
 ├─ HTTP 0.0.0.0:8765  (/pair /poll /result /chat /dl /upload)
 └─ UDP 0.0.0.0:8081   (discovery)
          ↕ LAN / GBK (Win98/XP text boundary)

Win98 / Win2K / XP client (client/dsh98.exe, C89 + GBK, pure Win32 GUI)
```

### Quick start

| Side | Requirement |
|---|---|
| Host | Windows 10/11 (x64) with DSH Desktop installed and signed in |
| Host Python | Python 3.10+ (`python` by default; override with `DSH98_PYTHON`) |
| Target | Windows 98 SE / Windows 2000 / Windows XP, 32-bit, Winsock 1.1 |
| Network | Same LAN; TCP 8765 and UDP 8081 reachable |
| Client build (optional) | Open Watcom v2 (`tools/watcom`; `build.bat` uses local env only) |

1. **Install the plugin**: in DSH choose **Settings → Plugins → Add plugin** and select the repository root (its `package.json` is the manifest), or run `plugin_manager install_bundle target=<repo>`. Confirm `application: applied` and the **DSH-98** sidebar entry.
2. **Get the client**: download `dsh98-client-win98-xp-v1.4.0.zip` from GitHub Releases, extract `dsh98.exe` and the usage text, and place `dsh98.exe` anywhere on the retro machine (recommended: `C:\DSH98\`). Or build it with `build.bat client` → `client\dsh98.exe`.
3. **Pair once**: in DSH run `/dsh98 code` for a six-digit one-time code (600 seconds); enter the host address/port and the code in the client, then click **Pair and connect**. The token is saved in `dsh98_client.ini` beside the client for later reconnects.
4. **Use it**: chat in the client input, click **Toolbox** for the 1–8 local diagnostics/screenshot/upload options, or run `/dsh98` for the Tkinter management view.

Commands:

| Command | Purpose |
|---|---|
| `/dsh98` or `/dsh98 gui` | Open the Tkinter management view (devices, tasks, pairing, file delivery, conversation workspace) |
| `/dsh98 status` | Print the daemon and device summary |
| `/dsh98 code` | Generate a six-digit one-time pairing code |
| `/dsh98 new [device_id]` | Start a new conversation for a device |
| `/dsh98 sessions [device_id]` | List recent conversation archives |

Optional environment variables: `DSH98_PYTHON` (host Python path), `DSH98_REPO_ROOT` (repository root), `DSH98_DATA_DIR` (daemon data directory, default `%LOCALAPPDATA%\DSH98`).

### Ports, permissions and security boundary

- **LAN only**: the daemon listens on HTTP `0.0.0.0:8765` and UDP `0.0.0.0:8081`. Never port-forward or expose these ports to the public internet; allow only `LocalSubnet` in the firewall.
- **Pairing**: six-digit one-time code, 600 seconds by default; at most five failed attempts per IP per minute; device tokens are 32 random bytes and only their SHA-256 is stored.
- **Whitelisted capabilities**: the client declares exactly ten: `sys.info`, `fs.list`, `fs.read`, `file.download`, `chat`, `diag.snapshot`, `proc.list`, `diag.logs`, `fs.pull`, `screen.capture`. It does **not** declare `fs.push` and never accepts a free-form shell.
- **File sandbox**: host→device writes only to the client `inbox\` (`.part` then atomic rename) and rejects traversal, absolute paths, UNC, ADS and reserved device names. device→host only allows controlled uploads from `share\` / `inbox\` / `outbox\`, stored under `<data_dir>/pulls/<device_id>/`; `/chat` attachments are restricted to regular files in that directory.
- **Chat bridge**: listens on `127.0.0.1` only with a per-launch random token; while the device waits for a reply, same-device `retro_exec` is rejected and file pushes are queue-only; downloaded files are never executed.
- **Data location**: `%LOCALAPPDATA%\DSH98` (`daemon.json`, `security.json`, `tasks.json`, `audit.log`, `sessions/`, `share/`, `pulls/`, …); client config lives beside `dsh98.exe`.

### Build and test

```powershell
cmd /c build.bat client        # client\dsh98.exe
cmd /c build.bat clienttest    # build\dsh98_clienttest.exe (automation harness)
python tests/test_phase1.py    # daemon / security / core
python tests/test_phase2.py    # MCP stdio (legacy)
python tests/test_phase3.py    # C89/GBK client + real Win32 GUI
python tests/test_phase4.py    # Tkinter pure view
```

Current baseline: **Phase 1/2/3/4 = 367/51/553/165, 1,136 checks, 0 failed** (v1.4.0 Gate 1/2 acceptance; this change only updates docs and release assets, not source).

### License

[MIT](LICENSE). Icons and source are original or provided under compatible licenses.

---

## 更多实机截图 / More screenshots

以下均为真实虚拟机截图，客户端开启内置「隐藏敏感信息」，无需后期打码。  
All screenshots below are from real virtual machines with the client's built-in Hide sensitive info mode on; no manual blurring was applied.

| Windows XP SP3：22 MiB 分块传输 / ranged transfer | Windows 98 SE：只读排障 / read-only diagnostics | 宿主机管理视图（脱敏）/ redacted companion |
|---|---|---|
| ![Windows XP 22 MiB transfer progress](assets/xp-v130-progress.png) | ![Windows 98 SE diagnostics and health summary](assets/win98-v130-diag.png) | ![Redacted Tkinter management view](assets/host-v130-companion.png) |
| v1.3.0：`os_tier=nt5`，状态栏实时显示接收进度 / `os_tier=nt5`, live receive progress | v1.3.0：`os_tier=win9x`，8 项能力与健康摘要 / `os_tier=win9x`, capabilities and health summary | v1.3.0：设备、任务、配对码与「复制诊断提示词」 / devices, tasks, pairing and copy-diagnostic-prompt |

| Windows 98 SE：隐藏敏感信息 / hide mode | 多轮连续对话 / multi-turn context | 16 KB 分页阅读 / paged reader | 新建对话 / new conversation |
|---|---|---|---|
| ![Windows 98 SE with hide sensitive info enabled](assets/win98-v120-main.png) | ![Multi-turn context memory](assets/win98-v120-context.png) | ![16 KB paged reader](assets/win98-v120-reader.png) | ![New conversation starts an isolated session](assets/win98-v120-new-session.png) |
| v1.2.0：自动遮蔽 IP、设备 ID 与配对码 / masks IPs, device ids and codes | v1.2.0：模型记住上一轮测试暗号 / recalls the previous turn | v1.2.0：长回复按 16 KB/页阅读 / 16 KB per page | v1.2.0：旧会话上下文隔离 / previous context is isolated |
