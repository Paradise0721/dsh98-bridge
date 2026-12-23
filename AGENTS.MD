# DSH-98 Bridge 架构冻结版开发与验收规范 (AGENTS.md)

## 0. 核心工程铁律与架构冻结声明
1. **架构冻结与 MVP 边界**：严格锁定以下功能范围，**严禁在开发过程中擅自扩充需求**。每个 Phase 必须完成 **实现 -> 测试 -> 验收报告**，通过后再进入下一阶段。
   - **MVP 第一版目标**：Win98 虚拟机（兼顾 XP）连接台式机、UDP 自动发现与首次配对、MCP 查询与结构化诊断、双向自然语言对话、持久化去重与结果补传、限定目录小文件推送、Tkinter 纯视图监控伴侣。
   - **暂不做（留待 v2）**：远程桌面画面传输、复杂多设备批量编排。v1.4.0 已实现 `inbox\*.part` 断点续传（服务端前缀 CRC32 确认后 HTTP 206 追加，冲突 409 自动从头重下）、受控 `fs.pull` 文件回传与本地「工具箱」单次截图/文件上传分析（BMP 推送至宿主机 `pulls/`，不是远程桌面流）。
2. **禁止阻塞终端**：严禁在 CLI 中无超时直接启动 GUI 进程；所有测试脚本必须带超时控制并自动清理后台进程。
3. **三层单状态源治理**：
   - `dsh98_plugin/core/daemon_manager.py`：单例守护进程管理与 `127.0.0.1` 本地随机 `IPC_SECRET` 鉴权。关闭 Tkinter GUI 绝不影响后台 `daemon` 与 MCP 服务。
   - `dsh98_plugin/mcp_server.py` 与 `dsh98_plugin/plugin_gui.py` 均为无状态适配器，严禁独立维护设备状态。
4. **Win98 / XP 客户端 C89 铁律**：
   - `client/main.c` 源文件必须保存为 **GBK (CP936)** 编码，严格使用 **ANSI C (C89)** 编写（所有局部变量必须在 `{}` 块最顶部声明；目标 `_WIN32_WINDOWS=0x0410`；Winsock 使用 `WSAStartup(MAKEWORD(1, 1), &wsaData)` 并链接 **`wsock32.lib`**）。
5. **跨代际编码隔离契约**：
   - 外网 / DSH 内部：严格 UTF-8。
   - 内网（Bridge Core <-> Win98/XP）：严格 **GBK (CP936)**。发往老客户端的任何文本必须调用 `.encode('gbk', errors='replace')`，**严禁因模型输出 Emoji 或生僻字引发崩溃**；接收老客户端数据时使用 `.decode('gbk', errors='replace')`。
6. **Win98 实机兼容性铁律（Phase 3 Step 3.1 实测）**：
   - **严禁调用 `SetConsoleOutputCP()` / `SetConsoleCP()`**：Win98 未实现这两个 NT 控制台 API，调用返回 **`ERROR_CALL_NOT_IMPLEMENTED (120)`**；Win98 中文系统的 `GetACP()` / `GetOEMCP()` 本身已是 **936**，直接使用系统代码页输出 GBK 字节即可。后续 Step 3.2 正式客户端禁止调用这两个 API。
   - **`CreateThread()` 的最后一个参数 `lpThreadId` 严禁传 `NULL`**：Win98 要求传入有效的 `DWORD dwThreadId` 变量地址（**`&dwThreadId`**），否则返回 **`ERROR_INVALID_PARAMETER (87)`**；正式客户端创建线程必须遵守。
   - **一旦使用 `CreateThread()` 工作线程，必须显式启用 Watcom 多线程 CRT 初始化**：`client/main.c` 必须保留 `extern unsigned char _imthread;` 与 `state_init()` 中的 `g_crt_mt_startup = (const void *)&_imthread;`，强制链接器从 `clib3r.lib` 拉入 `imthread.obj` 的 XI 启动记录；`__WinMain` 的 `__InitRtns()` 会执行 `__NTThreadInit_` → `__InitMultipleThread_`，安装 `__AccessNHeap` / `__ReleaseNHeap` 等锁。缺失时这些钩子退化为裸 `ret`，UI 线程与工作线程并发 `malloc/free` 会破坏近堆并在 `__MemFree` 崩溃（实测 `0xc0000005` @ `0x0040df55`，v1.2.1 修复）。**`-bm` 不会自动引用 `__imthread`（v2 实测无效），禁止删除该显式引用**；`build\dsh98_clienttest.exe --mt-selftest` 必须输出 `hooks=1 heap=0`。
   - **`WM_SIZE` 必须忽略 `SIZE_MINIMIZED`**：最小化窗口客户区为 0×0，禁止把 0/负尺寸代入 `gui_layout` / `viewer_layout` 的坐标与宽度计算。
   - **调用 `%COMSPEC%` / 16 位 `command.com` 获取命令输出时，优先使用临时文件重定向**：`"<COMSPEC>" /c <command> > "<temp_file>"`，等待进程结束后读取临时文件并删除；正式客户端不应依赖 `CreatePipe` 匿名管道读取 `command.com` 输出，以避免 Win98 下管道 / Winoldap 兼容性问题。

7. **客户端能力集与构建产物冻结（Phase 3 Step 3.2；v1.4.0 M2 扩至 10 项）**：
   - `client/main.c` 声明且只声明 **10 项**能力：`sys.info`、`fs.list`、`fs.read`、`file.download`、`chat`、`diag.snapshot`、`proc.list`、`diag.logs`、`fs.pull`、`screen.capture`。
   - v1.3.0 新增的 `proc.list` / `diag.logs` 必须**纯只读**：ToolHelp32 + 主窗口标题（≤4 KB）、NT5 事件日志/网络配置或 Win9x `BOOTLOG.TXT`/`FAULTLOG.TXT` + 仅本机 IP（禁止调用 `ipconfig`，≤6 KB）；严禁调用 `CreateProcess` 执行 shell，严禁弹出控制台黑框。
   - `OpenEventLogA` / `ReadEventLogA` / `CloseEventLog` 在 Win98 的 `advapi32.dll` 可能不存在，**必须**通过 `GetModuleHandleA` + `GetProcAddress` 动态解析，禁止静态导入，否则单二进制在 Win98 无法加载。
   - **不声明 `fs.push`**：客户端→宿主只有受控上传通道：`fs.pull`（仅允许读取设备 `share\` 或 `inbox\` 沙箱内单个文件，经 `POST /upload?task_id=&offset=&total=` 每块 ≤256 KB 上传到 `<data_dir>/pulls/<device_id>/`）与设备主动上传（`POST /upload?name=<safe name>&offset=&total=`，用于工具箱 outbox/截图与 `screen.capture` 任务；同样 256 KB 分块、整文件 SHA-256/CRC32 校验、原子改名与设备 tier 上限）；文件推送仍必须走 `retro_push_file → file.download → /dl`。host 侧对未声明能力排队任务返回 `OP_NOT_CAPABLE` 是正确行为，**禁止放宽**。
   - v1.4.0 断点续传：客户端发现 `inbox\<name>.part` 时按 8 KB 流式读取已有字节并计算前缀 CRC32/SHA-256，首个请求携带 `resume_offset`/`resume_crc32`；仅当 daemon 返回 HTTP 206（或 `X-Resume-Accepted: 1`）且整文件 `X-Content-SHA256` 与任务声明一致时追加，否则截断 `.part` 从 0 重下。daemon 前缀 CRC32 不匹配/偏移非法返回 409。
   - **v1.4.0 分块 206 协议口径（消除字面歧义）**：`/dl` 继续使用 256 KB 分块：请求带 `offset`/`len`，客户端 `len=262144`（末块为剩余字节）；成功响应（普通分块 `200`，续传确认后 `206`）必须满足 `Content-Length = X-Chunk-Length = min(262144, total - offset)`，`X-Chunk-Offset` 等于请求偏移，`X-Chunk-CRC32` 为本次响应正文切片 CRC32；整文件 `X-Content-SHA256`/`X-Content-CRC32`/`X-Content-Size` 始终同时携带。仅当携带 `resume_offset`/`resume_crc32` 且服务端前缀 CRC32 匹配时返回 `206 Partial Content` + `X-Resume-Accepted: 1` + `X-Resume-Offset`；不匹配/偏移非法返回 `409 RESUME_CONFLICT`。任务声明 `sha256` 时，续传响应缺失 `X-Content-SHA256` 视为不可确认，客户端必须截断 `.part` 从 0 重下。
   - v1.4.0 任务详情：任务列表支持 `LBN_DBLCLK` 弹窗查看任务 ID、能力类型、完整文件名、字节数、SHA-256/CRC32 摘要（脱敏模式同样过滤）。
   - v1.4.0 `local_dest` 隔离：`retro_pull_file` 的显式落盘目标必须拒绝 `DATA_DIR`、`REPO_ROOT`、DSH 安装/配置目录、系统目录与 `ipc.secret`/`security.json`/`dsh_bridge.json` 等文件；比较时同时使用规范化大小写路径与 `fs.realpathSync` 结果，防大小写/符号链接/junction 绕过。
   - 构建产物路径冻结：`build.bat client` → **`client\dsh98.exe`**；`build.bat clienttest` → `build\dsh98_clienttest.exe`（同一 `main.c` + `-DDSH98_HEADLESS_TEST`，仅用于自动化）。
   - `client/main.c` 是 **GBK 单一源**：编辑必须先转 UTF-8、改完再严格转回 GBK；禁止用 PowerShell 5.1 的 `Set-Content` / 重定向直接改写。
   - 客户端“运行日志”必须是**只读多行 EDIT**：`WS_CHILD | WS_VISIBLE | WS_BORDER | WS_VSCROLL | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL`，**禁止 `ES_AUTOHSCROLL` / `WS_HSCROLL`**（保证长段落按窗口宽度折行），并用 `EM_SETLIMITTEXT` 解除 32 KB 默认上限。
   - **长文本 / 分页契约（v1.1.0）**：聊天输入上限 32768 字节；回复中的孤立 `\n` / `\r` 必须归一化为 `\r\n` 并保留空行段落；正文超过 3,000 字节时必须 100% 落盘到客户端 `inbox\chat_*.txt`（GBK+CRLF，`.part` + `MoveFileA`），主日志只显示 3,000 字节预览与文件名提示；“查看全文”窗口按 **16 KB/页** 只读渲染，分页边界必须对齐 GBK 双字节与 `\r\n`，禁止把整段长文塞进单个 EDIT。批量追加日志必须用 `WM_SETREDRAW(FALSE/TRUE)` 包裹。
   - `POST /chat` 负载必须包含 `text` 与 `device_snapshot`（客户端 `sys.info` 即时快照）。设备在等待聊天回复时无法 `/poll` 任务，桌面端必须用该快照回答系统信息，禁止在聊天阻塞期间等待同一设备的 `sys.info` 任务。

8. **纯视图铁律（Phase 4）**：
   - `dsh98_plugin/plugin_gui.py` 只能经 `DaemonManager.ipc_request`（`IPC_SECRET`，127.0.0.1）读状态、发管理动作。
   - 禁止读取 `daemon.json` / `security.json` / `tasks.json` / `ipc.secret` / `audit.log`，禁止维护设备/任务状态副本，禁止调用 `manager.stop`。
   - 关闭窗口只销毁 Tk；daemon 与 MCP 必须继续运行（自动化已断言同 pid 存活、MCP 仍可 `initialize` / `tools/list`）。
   - 纯视图必须保留无交互 `--selftest` 契约，GUI 测试一律带超时，禁止阻塞 CLI。

9. **原生插件交付冻结（最终形态；v1.3.0 扩展）**：
   - 交付入口为**仓库根目录** `package.json` + `cordis.patch.yml`（根级 `dsh.bundle.patch` + `dsh.client`），运行源码在 `dsh98_native_plugin/`（`index.js`、`client.js`、`locale/`、`icon.svg`），Python 后端在 `dsh98_plugin/`；工具名固定 `retro_status`、`retro_exec`、`retro_push_file`，v1.3.0 新增 `retro_processes`、`retro_diagnose`、`retro_session_context`（宿主侧读取会话摘要与状态快照），v1.4.0 新增 `retro_pull_file`（`share\`/`inbox\` 沙箱回传到台式机，默认 `<data_dir>/pulls/`，可安全原子写 `local_dest`）与 Milestone 2 的 `retro_screenshot`（触发设备 `screen.capture`，把全屏 BMP 读到宿主机 `pulls/`）。
   - `dsh98_native_plugin/package.json` 仅保留为本地 Junction 兼容入口，**不得**出现在发行 zip 中；市场扫描以根 manifest 为准。
   - 插件只能经 daemon loopback IPC（`X-IPC-Secret`）访问状态，不得自带设备/任务状态；加载时与每次工具调用前必须确保 daemon 单例运行。
   - `/chat` 必须优先使用 `%LOCALAPPDATA%\DSH98\dsh_bridge.json` 指向的 DSH 原生桥（`ctx.llm.stream()` + 当前 profile 模型选择），**不得要求 `DEEPSEEK_API_KEY`**；仅在无桥时允许旧 headless 回退。
   - daemon 必须把发起 `/chat` 的当前 `device_id` 传给桥；桥必须注入“已配对 Win98/XP 设备”上下文并允许模型调用 `retro_status` / `retro_exec` / `retro_push_file`。桥内私有 `retro_download_to_device` 只做“公开 http(s) 下载到临时目录 → `retro_push_file` → 设备 `inbox\`”，**不得注册为全局工具，不得执行或安装下载物**；回环/私网/链路本地地址必须拒绝。
   - 设备在等待 `/chat` 回复期间无法轮询任务：桥不得等待同一设备的 `retro_exec` 任务（直接拒绝并用随消息快照/`retro_status` 回答）；`retro_push_file` / `retro_download_to_device` 对当前设备必须 **queue-only**（返回 `queued=true`，任务在回复后由设备执行），禁止同步等待导致死锁。
   - 关闭管理窗口、卸载插件都不得停止 daemon；插件不得删除已配对设备数据。

10. **v1.3.0 单二进制运行时 OS 自适应与 25 MiB 传输铁律**：
   - `detect_runtime_os()` 必须用 `GetVersion()` 探测：非 9x（bit31=0）且 NT 主版本 `>=5` 时 `g_is_nt_2k_plus=1`、`os_tier="nt5"`；否则 `0` / `"win9x"`。Win98 SE / Me **严格走保底分支**，不得放宽任何 Win98 限制。
   - 自适应阈值：回复预览/落盘 3,000 → 16,000 字节；`EM_SETLIMITTEXT` `0xFFFF` → `0x100000`；任务历史列表 100 → 200。Win98 分支保持原值。
   - 启动日志、`/pair`、`/register`、`sys.info` 与 `diag.snapshot` 必须上报 `os_tier` 与运行模式（`Win98/9x 保底模式` / `Win2K/XP 增强模式`）；daemon 以设备显式上报的 `os_tier=="nt5"` 判定 25 MiB，否则一律 2 MiB。
   - `file.download` 严禁按 `Content-Length` 一次性 `malloc` 整文件：固定 8,192 字节 `recv()` 循环 + 增量 CRC32/SHA-256 + `inbox\*.part` + `MoveFileA`；大文件按 256 KB `offset/len` 分块拉取，并校验 `X-Chunk-CRC32`、`X-Content-SIZE` 与整文件摘要。
   - `/dl` 必须继续兼容 HTTP/1.0，支持 `offset`/`len` 与 `task_id` 查询；响应附带 `X-Chunk-CRC32`、`X-Chunk-Offset`、`X-Chunk-Length`、`X-Content-SIZE` 与整文件 SHA-256/CRC32。
   - 任务终态写入日志后必须**立即**刷新顶部 `(待处理任务 X)`，不得等待下一次 `/poll` 心跳。
   - 文件夹推送由 daemon 以 Python `zipfile`（`ZIP_DEFLATED`）透明打包为 `.zip`；nt5 单文件上限 25 MiB（26,214,400 字节）、下载/轮询超时 180 s；win9x 或未上报 `os_tier` 严格 2 MiB。
   - `SessionStore` 必须保存每轮工具参数/结果摘要（单条 ≤300 字符，含文件名、字节数、queued/completed 等），并在历史上下文中带上 `[工具记录]` 行；系统提示词必须强制模型在文件工具后总结已入队/已送达的文件名与用途，禁止空回复。
   - 原生桥必须暴露 `retro_processes`、`retro_diagnose`、`retro_session_context`；`plugin_gui.py` 必须提供「复制诊断提示词」按钮（仅经 IPC 读取，保持纯视图）。

11. **v1.3.0 审查打回修复约束（2026-12-12）**：
   - **B1 头体合包**：`dl_stream_request` 的 `headers` 缓冲必须 ≥ `DSH98_DOWNLOAD_BUF`，并在找到 `\r\n\r\n` 后把头部缓冲内与本次 `recv()` 剩余字节都按 body 写入 `.part` 并计入 CRC32/SHA-256；禁止因首包同时含 header+body 而误报「响应头过大」。`test_phase3.py` 必须保留真实网络的 ≥3 分块（≥768 KB）端到端下载断言。
   - **B2 无黑框 / win9x 隔离**：`run_comspec_command` 必须 `creation_flags = runtime_is_nt5() ? CREATE_NO_WINDOW : 0` 并保留 `STARTF_USESHOWWINDOW + SW_HIDE`；`diag.logs` 的 win9x 分支禁止调用 `ipconfig`/`COMSPEC`，只允许 `gethostbyname` + `BOOTLOG.TXT`/`FAULTLOG.TXT`（Win98 的 `ipconfig` 会触发 `WINOA386.MOD` DOS 窗口）。
   - **B3 事件日志硬上限**：`diag_read_nt5_events` 外层最多 64 次 `ReadEventLogA` 且总耗时 ≤ 8,000 ms（`GetTickCount()` 差值），内层同样检查时间上限；字符串读取一律以 `record->Length`/`StringOffset` 为边界。
   - **M1 进度百分比**：禁止 `written * 100L`；必须使用 KB 先除后乘的无符号计算，22–25 MiB 仍为 0%–100%。
   - **M2 入队二次校验**：`/ipc/tasks` 的 `file.download` 必须以 `share\` 实际字节数为准（覆盖或补全 `payload.size`），再按设备 `os_tier` 执行 `device_push_limit()`；不得因省略 `size` 绕过 win9x 2 MiB 限制。
   - **M3 未上报 tier 默认 win9x**：`plugin_gui.py`、daemon、`index.js` 三端一致，`generation=winxp` 不足以推断 nt5。
   - **M4/M5 proc.list**：Win9x 完整路径必须取 basename；截断必须走 `gbk_chunk_length`；PID 使用 `%ld` 有符号十进制；`truncated`/`bytes` 必须在写闭合 JSON 前定稿。
   - **M6/M7**：`downloadBuffer` 超时按 tier（win9x 30 s / nt5 180 s）；`/ipc/zipdir` 按 `device_id` 限制并在超限/失败时删除临时 `.zip`；`/ipc/share/delete` 供 `retro_push_file` 在超限或入队失败时清理暂存文件。

12. **v1.4.0 Milestone 2 本地工具箱、截图与受控附件铁律**：
    - `client/main.c` 主窗口必须有原生「工具箱」按钮（`IDC_TOOLBOX`，640×480 工作区可见，脱敏模式对工具箱输出同样生效）。点击只设 `g_toolbox_armed=1`、更新状态栏并打印编号菜单，**严禁发起网络请求**；`1`~`8` 在后台工作线程执行对应管线后复位，`0` 取消，其他文本复位后按普通聊天发送。
    - 工具箱 `[1]`~`[4]` 为纯只读本地采集（驱动异常/启动日志、NT5 事件日志 1001/1003 + Minidump 或 Win9x FAULTLOG/BOOTLOG、系统盘冗余目录/大文件、`sys.info`+`diag.snapshot`），结果不超过 6 KB（系统信息可合并）后自动经 `/chat` 交给模型；**严禁删除任何文件**。`SetupDi*`/`CM_Get_DevNode_Status` 必须用 `LoadLibraryA`+`GetProcAddress` 动态解析，禁止静态导入。
    - 客户端启动时创建 `outbox\`；`[5]/[6]` 递归扫描并按文件逐个走 `POST /upload?name=<safe name>&offset=&total=` 分块推送（≤256 KB/块、整文件 SHA-256/CRC32、原子改名、宿主机响应摘要回校验），win9x ≤2 MiB、nt5 ≤25 MiB；空目录必须本地提示并结束。`[5]` 上传全部文件且不调用模型；`[6]` 上传后把宿主机 `pulls/` 路径列表与文件清单附带 `/chat`，但附件最多 16 项，超出部分必须明确提示未附带，prompt 必须按 GBK 安全截断到 ≤32,000 字节。
    - `[7]/[8]` 必须先通过 UI 线程最小化窗口（worker 用 `PostMessage` 请求并由 UI 线程执行 `ShowWindow(SW_MINIMIZE)`，事件确认、超时保护，**worker 严禁直接调用 `ShowWindow` / `SetForegroundWindow`**）、等待约 300 ms、用纯 Win32 GDI（`GetDC(NULL)`/`CreateCompatibleDC`/`CreateCompatibleBitmap`/`BitBlt`/`GetDIBits`）抓全屏为 `inbox\shot_YYYYMMDD_HHMMSS.bmp` 并由 UI 线程 `SW_RESTORE`；**`GetDIBits` 前必须先恢复旧位图（hbm 不得选入任何 DC）**；Win9x 24-bit 超过 1.8 MiB 自动降为 16-bit，仍超过 2 MiB 再降为 8-bit（必要时整数降采样）保证 ≤2 MiB。`[7]` 仅推送不调用模型；`[8]` 推送后附带 `screenshot=true` 与附件路径触发 `/chat`。
    - 客户端能力集正式包含 `screen.capture`（Win98/XP 均可用，共 10 项）；原生插件注册 `retro_screenshot` 工具，对当前聊天设备必须拒绝同步执行以避免死锁。
    - `/chat` 的 `attachments`（≤16 项）只能指向 `<data_dir>/pulls/<device_id>/` 内的普通文件；daemon 必须以 `Path.resolve(strict=True)` 校验路径边界、设备 tier 大小与客户端声明 SHA-256，越界/其他设备/目录/缺失返回 400，摘要不符 409，`screenshot=true` 无图像附件返回 400。`index.js` 必须再次校验并仅读取这些路径。
    - 多模态实现必须遵循当前 DSH `ctx.llm.stream()` 内容块契约：BMP 先转标准 RGB PNG（支持 8/16/24/32-bit BI_RGB 与 16/32-bit BI_BITFIELDS masks），再以规范 base64 通过 `ctx.attachments.admitPromptContent`/`saveImages` 生成 `{type:'image', attachment}` 图像块（DSH 的 `image_url` 原始字段并非有效内容块；RGB PNG 转换是实际可用的多模态入口），同时把文本附件以有界文本块注入；不得读取或泄露宿主机其他目录/凭据。
    - `tests/test_phase1.py` 必须覆盖 daemon 附件路径/摘要限制与原生桥 BMP→PNG/base64 图像注入；`tests/test_phase3.py` 必须包含真实 Win32 窗口的工具箱回归（点击无 `/chat`、`1`~`8` 分支、`5/7` 仅上传、`6/8` 先上传后 `/chat`、BMP 头/尺寸/像素、最小化恢复与脱敏）。

## 1. 目录结构规范
```text
DSH98/
├── package.json               # 根 DSH bundle manifest（dsh.bundle.patch / dsh.client）
├── cordis.patch.yml           # 根 patch：insert dsh98-bridge
├── LICENSE                    # MIT
├── .gitignore                 # 二进制/构建/缓存/运行时数据/凭据
├── .gitattributes
├── README.md                  # 中英双语安装、架构、安全边界
├── AGENTS.MD                  # 本规范
├── build.bat                  # Open Watcom 局部环境变量与编译脚本
├── docs/                      # 阶段性开发、验收与发版文档（归档，不参与发行包）
│   ├── HANDOFF.md             # 跨会话交接（起点、契约、Next Action）
│   ├── ACCEPTANCE_PHASE3_4.md # Phase 3 Step 3.2 & Phase 4 验收报告
│   ├── ACCEPTANCE_PLUGIN_FINAL.md # 原生插件化结项验收报告
│   ├── RELEASE_READINESS.md   # 开源与插件市场发布就绪报告
│   └── legacy_mcp/            # 历史 Phase 2 MCP 兼容残留（可选，不参与发行包）
│       ├── dsh_mcp_config.json    # 标准 mcpServers 配置示例
│       └── dsh98_mcp_bundle/      # DSH 配置型 bundle（历史 MCP 方案）
│           ├── package.json
│           └── cordis.patch.yml
├── tests/                     # 自动化测试与验证桩
│   ├── test_phase1.py         # 367 项核心测试
│   ├── test_phase2.py         # 51 项 MCP 测试
│   ├── test_phase3.py         # 515 项客户端验收（GUI 冒烟、长文本/落盘/分页、脱敏、续传/回传、工具箱/截图）
│   ├── test_phase4.py         # 165 项纯视图验收（含脱敏与 Markdown 导出）
│   ├── fake_win98_device.py   # Phase 2 测试用模拟设备
│   └── verify_win98.c         # GBK/C89 Win98 验证程序（build.bat verify）
├── tools/
│   ├── make_icon.py           # 纯函数生成未压缩 DIB 帧复古图标
│   └── watcom/                # Open Watcom v2 便携工具链
├── assets/
│   └── dsh98.ico              # 32x32 + 16x16 Win98 兼容复古图标
├── client/
│   ├── main.c                 # Win98/XP 通用 C89 瘦客户端（GBK 单一源）
│   ├── dsh98.rc               # 图标与版本资源脚本
│   └── dsh98.exe              # 编译产物（build.bat client；被 .gitignore 忽略）
├── build/                     # 临时构建产物（dsh98_clienttest.exe、verify_win98.exe 等；被忽略）
├── dsh98_native_plugin/       # 插件运行源码（根 manifest 指向此处）
│   ├── package.json           # 仅本地 Junction 兼容入口；不进入发行 zip
│   ├── cordis.patch.yml       # 仅本地兼容入口；不进入发行 zip
│   ├── index.js               # Host 插件
│   ├── client.js              # Client 半边：sidebar.footer.action 入口
│   ├── locale/{en,zh}.json
│   ├── icon.svg
│   └── docs/DETAIL.md
└── dsh98_plugin/
    ├── core/
    │   ├── daemon_manager.py  # 守护进程单例管理与本地 IPC 鉴权
    │   ├── daemon.py          # 唯一状态核心（能力表、完整任务状态机、HTTP/UDP 引擎、dsh-native 桥）
    │   ├── security.py        # 一次性配对码 -> 32字节安全Token + 参数安全校验
    │   └── dsh_adapter.py     # 旧 headless 回退适配器
    ├── mcp_server.py          # 标准 MCP stdio 适配器（历史/可选）
    └── plugin_gui.py          # Tkinter 纯管理视图伴侣（/dsh98 gui）
```
