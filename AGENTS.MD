# DSH-98 Bridge 架构冻结版开发与验收规范 (AGENTS.md)

## 0. 核心工程铁律与架构冻结声明
1. **架构冻结与 MVP 边界**：严格锁定以下功能范围，**严禁在开发过程中擅自扩充需求**。每个 Phase 必须完成 **实现 -> 测试 -> 验收报告**，通过后再进入下一阶段。
   - **MVP 第一版目标**：Win98 虚拟机（兼顾 XP）连接台式机、UDP 自动发现与首次配对、MCP 查询与结构化诊断、双向自然语言对话、持久化去重与结果补传、限定目录小文件推送、Tkinter 纯视图监控伴侣。
   - **暂不做（留待 v2）**：大文件断点续传、远程桌面画面传输、复杂多设备批量编排。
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

7. **客户端能力集与构建产物冻结（Phase 3 Step 3.2）**：
   - `client/main.c` 声明且只声明 **6 项**能力：`sys.info`、`fs.list`、`fs.read`、`file.download`、`chat`、`diag.snapshot`。
   - **不声明 `fs.push`**：冻结的 HTTP 面只有 loopback `/ipc/share`，没有 client→host 上传通道；文件推送必须走 `retro_push_file → file.download → /dl`。host 侧对未声明能力排队任务返回 `OP_NOT_CAPABLE` 是正确行为，**禁止放宽**。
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

9. **原生插件交付冻结（最终形态）**：
   - 交付入口为**仓库根目录** `package.json` + `cordis.patch.yml`（根级 `dsh.bundle.patch` + `dsh.client`），运行源码在 `dsh98_native_plugin/`（`index.js`、`client.js`、`locale/`、`icon.svg`），Python 后端在 `dsh98_plugin/`；工具名固定 `retro_status`、`retro_exec`、`retro_push_file`。
   - `dsh98_native_plugin/package.json` 仅保留为本地 Junction 兼容入口，**不得**出现在发行 zip 中；市场扫描以根 manifest 为准。
   - 插件只能经 daemon loopback IPC（`X-IPC-Secret`）访问状态，不得自带设备/任务状态；加载时与每次工具调用前必须确保 daemon 单例运行。
   - `/chat` 必须优先使用 `%LOCALAPPDATA%\DSH98\dsh_bridge.json` 指向的 DSH 原生桥（`ctx.llm.stream()` + 当前 profile 模型选择），**不得要求 `DEEPSEEK_API_KEY`**；仅在无桥时允许旧 headless 回退。
   - daemon 必须把发起 `/chat` 的当前 `device_id` 传给桥；桥必须注入“已配对 Win98/XP 设备”上下文并允许模型调用 `retro_status` / `retro_exec` / `retro_push_file`。桥内私有 `retro_download_to_device` 只做“公开 http(s) 下载到临时目录 → `retro_push_file` → 设备 `inbox\`”，**不得注册为全局工具，不得执行或安装下载物**；回环/私网/链路本地地址必须拒绝。
   - 设备在等待 `/chat` 回复期间无法轮询任务：桥不得等待同一设备的 `retro_exec` 任务（直接拒绝并用随消息快照/`retro_status` 回答）；`retro_push_file` / `retro_download_to_device` 对当前设备必须 **queue-only**（返回 `queued=true`，任务在回复后由设备执行），禁止同步等待导致死锁。
   - 关闭管理窗口、卸载插件都不得停止 daemon；插件不得删除已配对设备数据。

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
│   ├── test_phase1.py         # 241 项核心测试
│   ├── test_phase2.py         # 51 项 MCP 测试
│   ├── test_phase3.py         # 373 项客户端验收（GUI 冒烟、发现回填、长文本/落盘/分页、脱敏、崩溃回归）
│   ├── test_phase4.py         # 161 项纯视图验收（含脱敏与 Markdown 导出）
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