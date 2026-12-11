# DSH-98 Bridge Phase 3 Step 3.2 & Phase 4 验收报告

> 仓库：`<repo>`　验收时间：2026-12-09　验收主机：Windows（开发机），Open Watcom v2（`tools/watcom`），Python 3.14.10 + Tk 9.0
> 规范依据：[AGENTS.MD](../AGENTS.MD)（架构冻结版）与 [HANDOFF.md](HANDOFF.md) 第 5 节 Next Action。
>
> **v1.1.0 更新（2026-12-10）**：Phase 3 现为 **214 项，0 失败**（新增长文本落盘、
> CRLF 段落保留、16 KB 分页边界断言）；下表为 v1.0.0 时的原始 167 项记录。
>
> **v1.0.1 更新（2026-12-10）**：Phase 3 当时为 **186 项，0 失败**（新增超长 GBK 回复完整显示、
> 1200 字节输入不截断、运行日志控件与 4096 上限断言）。
>
> **v1.2.1 更新（2026-12-11，客户端崩溃修复）**：Phase 3 现为 **373 项，0 失败**。
> 新增 `--mt-selftest`（CRT 堆锁 `hooks=1`、并发 malloc/free 后 `_heapchk()=0`）与
> 真实 GUI 现场回归「隐藏敏感信息 + 两个 `file.download` + 6 轮最小化/还原 +
> 连续后台 `/poll`」。根因：`CreateThread` 工作线程未启用 Watcom 多线程 CRT
> 初始化，`__AccessNHeap` / `__ReleaseNHeap` 仍是裸 `ret`，UI 线程与工作线程并发
> `malloc/free` 破坏近堆，`free()` 在 `__MemFree+0x35`（`0x0040df55`）写入坏链
> 触发 `0xc0000005`。修复：显式引用 `_imthread` 强制链接 `imthread.obj` 启动记录，
> 并在 `WM_SIZE` 忽略 `SIZE_MINIMIZED`。v1.2.1 发版时全仓版本统一为
> **1.2.1**（客户端 rc 1.2.1.0；daemon / 插件同为 1.2.1），真实 Windows XP SP3
> 长时间并发下载与最小化后台运行验证 0 崩溃。

## 0. 结论

| 阶段 | 范围 | 自动化检查 | 结果 |
|---|---|---|---|
| Phase 3 Step 3.2 | Win98/XP 通用 C89 + GBK 瘦客户端（`client/main.c`、`client/dsh98.rc`、`client/dsh98.exe`） | **167 项，0 失败** | **通过** |
| Phase 4 | Tkinter 纯视图管理伴侣（`dsh98_plugin/plugin_gui.py`） | **75 项，0 失败** | **通过** |
| 回归 | Phase 1 / Phase 2 / `build.bat verify` / `build.bat selftest` | 112 / 51 项，0 失败；两个构建自检 OK | **无回归** |

编译期硬指标：`client/main.c` 在 `wcc386 -w4 -ox -bt=nt -D_WIN32_WINDOWS=0x0410` 下 **0 warnings / 0 errors**（GUI 与自动化 harness 两个变体均如此），源码为 **GBK(CP936)、无 BOM**。

---

## 1. 交付物清单

| 文件 | 说明 |
|---|---|
| [client/main.c](../client/main.c) | 4750 行、151,186 字节，GBK/CP936 + 严格 ANSI C89；Win32 GUI 客户端，同一源码可编译出自动化 harness |
| [client/dsh98.rc](../client/dsh98.rc) | 图标（`..\assets\dsh98.ico`，32×32+16×16）+ `VS_VERSION_INFO`（id=1） |
| [client/dsh98.exe](../client/dsh98.exe) | 77,312 字节，32 位 i386 PE32，GUI 子系统，导入 `WSOCK32 / USER32 / GDI32 / ADVAPI32 / KERNEL32` |
| [build.bat](../build.bat) | 新增/修正 `client`（输出 **`client\dsh98.exe`**）与 `clienttest`（输出 `build\dsh98_clienttest.exe`）目标 |
| [tests/test_phase3.py](../tests/test_phase3.py) | Phase 3 Step 3.2 验收：静态检查 + pycparser AST + PE/资源 + 已知向量 + 真实窗口冒烟 + 端到端协议 |
| [dsh98_plugin/plugin_gui.py](../dsh98_plugin/plugin_gui.py) | 799 行，Tkinter 纯视图管理伴侣，含无交互 selftest 契约 |
| [tests/test_phase4.py](../tests/test_phase4.py) | Phase 4 验收：纯视图静态约束 + 实时状态跟随 + 真实窗口 + MCP 独立性 |
| 本文件 | Phase 3 & 4 验收报告 |

未改动：`dsh98_plugin/core/*`、`dsh98_plugin/mcp_server.py`、`assets/`、`tests/verify_win98.*`、`docs/legacy_mcp/dsh98_mcp_bundle/`、本机 DSH profile（未安装 MCP bundle）。

---

## 2. Phase 3 Step 3.2 实现摘要

### 2.1 结构

单文件 `client/main.c`，分为：常量/类型 → 缓冲区与字符串 → JSON 读写 → CRC32/SHA-256 → 平台与路径安全 → Winsock 1.1 HTTP/1.0 → 协议与会话 → 任务执行器 → 共享状态/配置 → Win32 GUI → 入口（GUI `WinMain` / harness `main`）。

### 2.2 协议实现（只使用已冻结端点）

| 端点 | 客户端行为 |
|---|---|
| UDP `8081` `DISCOVER_DSH98_HOST` | 广播 `255.255.255.255` → 1.5 s 超时后回退 `127.0.0.1`；解析 `DSH98_HOST\|ip:port` |
| `POST /pair` | 6 位配对码 + `name/os/proto=1/caps`；保存 64 hex `device_token` |
| `POST /register` | 每次连接上报 OS/PROTO/CAPS，工作线程串行执行 |
| `POST /heartbeat` | 15 s 周期；401 视为撤销并清空 token |
| `POST /poll` | 10 条/次；`QUEUED→DELIVERED` 由 daemon 推进 |
| `POST /ack` | ACK 后才上报 `RUNNING`，严格遵守服务端状态机 |
| `POST /result` | `RUNNING/COMPLETED/FAILED/CANCELLED`；`CANCEL_REQUESTED` 任务直接回报 `CANCELLED` |
| `POST /chat` | 同步自然语言（GUI 对话输入与 `chat` 任务两条路径） |
| `GET /dl/<file>` | 校验 `X-Content-SHA256` / `X-Content-CRC32` 与任务声明，写入 `inbox\` |

任务类型：`sys.info`、`diag.snapshot`、`fs.list`、`fs.read`、`file.download`、`chat`；未知类型显式 `FAILED`，不挂起、不崩溃。

### 2.3 GUI

纯 Win32 控件（无第三方运行时）：主机/端口、自动发现、配对码、配对并连接、重新连接、断开、状态栏、任务列表、运行日志、对话输入与发送。网络 I/O 全部在 `CreateThread(..., &dwThreadId)` 工作线程，UI 线程每 350 ms 拉取共享环形缓冲，绝无阻塞主线程。

### 2.4 本地文件布局

`dsh98.exe` 同目录：`dsh98_client.ini`（host/port/udp_port/name/os/device_id/token）、`share\`（`fs.list`/`fs.read` 暂存区）、`inbox\`（`file.download` 沙箱，临时 `.part` + `MoveFileA` 落盘）。

### 2.5 能力集（冻结）

客户端声明 6 项：`sys.info, fs.list, fs.read, file.download, chat, diag.snapshot`。

**不声明 `fs.push`**：冻结的 HTTP 面没有 client→host 上传通道，`/ipc/share` 仅 loopback；声明了也无法完成。host 侧对该设备排队 `fs.push` 会被 `validate_operation` 以 `OP_NOT_CAPABLE` 拒绝（已测试）。文件推送的正式路径仍是 `retro_push_file → /ipc/share → file.download → /dl`。

### 2.6 数据精度修补（2026-12-09，验收后补丁）

在实机联调前对 `client/main.c` 与 `tests/verify_win98.c` 做了三处精度修补，并新增 22 项断言锁定：

1. **内存单位**：`GlobalMemoryStatus` 的 `dwTotalPhys` / `dwAvailPhys` 是**字节**。现统一按字节保存（`memory_total_bytes` / `memory_avail_bytes`），仅在展示/上报时 ÷1048576 得到 `memory_total_mb` / `memory_avail_mb`；彻底去掉误标为 KB 的旧字段。
2. **真实 Build 号**：`WIN_98_9X` 下 `OSVERSIONINFOA.dwBuildNumber` 的高字携带主版本，只有 `LOWORD(dwBuildNumber)` 是真实 build（Win98 SE = 2222）；客户端与验证程序均改为 `LOWORD` 提取。
3. **突破 2GB 磁盘封顶**：`GetDiskFreeSpaceA` 在 Win98 FAT32 >2GB 分区会被封顶在 2047.7 MB。现动态 `GetProcAddress` 加载 `GetDiskFreeSpaceExA`（64 位，经两个 `DWORD` 半部 + `double` 换算，保持 C89 无 `long long`），不可用时回退 `GetDiskFreeSpaceA`；`sys.info` 与 `diag.snapshot` 均输出真实 `disk_free_mb` / `disk_total_mb`。

验证：`sys.info` 的 `disk_total_mb` 与本机 64 位 OS 视图（**1,953,496 MB**）一致，证明未被 2GB 封顶；`python tests/test_phase3.py` → **167 项检查 0 失败**（新增 22 项精度/构建断言与 8 项界面回填断言）。

### 2.7 UI 缺陷修补（2026-12-09，实机发现）

实机反馈：启动后 UDP 自动发现成功（日志显示 `发现主机 192.0.2.10:8765`），但顶部「服务器」编辑框仍是默认 `127.0.0.1`，直接点「配对并连接」会连错地址。

修复：`client/main.c` 在共享状态新增 **`endpoint_seq`**；worker 线程发现成功后写入 host/port 并递增该序号；UI 线程在 350 ms 定时刷新（`gui_refresh`）中检测到序号变化后，把 host 与 port 回填到「服务器/端口」编辑框。这样点击按钮时 `gui_apply_host_port()` 读到的就是发现到的地址。

回归：`tests/test_phase3.py` 新增真实窗口用例——写入占位配置（host=`203.0.113.1`）、启动 `client\dsh98.exe`、点击「自动发现」、断言「端口」更新为 daemon 端口、「服务器」更新为 `192.0.2.10` 并以有效 IPv4 覆盖占位值，再填入配对码点击「配对并连接」，断言 daemon 出现 `WIN98-GUI` 设备且窗口干净退出。

---

## 3. Win98/XP 实机铁律落实与证据

| 铁律 | 实现 | 验收证据 |
|---|---|---|
| 禁止 `SetConsoleOutputCP/SetConsoleCP` | 纯 GUI 子系统，源码不出现这两个符号 | 源码字符串检查 + AST 标识符检查 + PE 导入表逐项检查 |
| `CreateThread` 必须传 `&dwThreadId` | `CreateThread(NULL, 0, client_worker, NULL, 0, &thread_id)` | pycparser AST：`CreateThread` 第 6 实参必须为 `UnaryOp '&'` |
| `%COMSPEC%` 临时文件重定向 + 15000 ms 回收 | `diag.snapshot` 执行 `ver`：`GetTempFileNameA` → `"<COMSPEC>" /c ver > <temp>` → `WaitForSingleObject(...,15000)` → 读文件 → `DeleteFileA` | 源码检查 + 运行期 `command_output_present=1`、`ver` 非空 |
| Winsock 1.1 + `wsock32.lib` | `WSAStartup(MAKEWORD(1,1))`，仅 `winsock.h`，无 `ws2_32` | AST 精确校验 `MAKEWORD(1,1)`；PE 导入 `WSOCK32.DLL` 且无 `WS2_32.DLL` |
| 严格 ANSI C89 | 无 `//`、`long long`、`inline`、`stdint/stdbool`、`snprintf`、for 内声明 | pycparser 双变体解析 + **AST 级“块内声明必须全部先于语句”** 检查 |
| GBK(CP936) 源文件 | 全中文界面/日志/错误文本 | 严格 GBK 解码 + 无 BOM + 二进制内含 GBK 界面字符串 |
| 目标宏 | `-D_WIN32_WINDOWS=0x0410` | build.bat 编译命令 + PE 为 32 位 PE32 |
| 状态机 | ACK→RUNNING→终态；取消任务走 `CANCELLED` | 端到端任务终态逐项断言 |

测试过程中由“已知向量”用例发现并修复了一个真实缺陷：**SHA-256 旋转方向写成了左旋（应为右旋）**，导致 `file.download` 的 SHA-256 校验必然失败。修复后用 4 组已知向量（空串、`abc`、`123456789`、0x00–0xFF）与 Python `hashlib` 逐字节对照锁定，CRC32 与 `zlib` 对照。

---

## 4. Phase 3 验收结果（167 项，0 失败）

| 分组 | 项数 | 关键断言 |
|---|---|---|
| 源码：GBK/C89/Win98 规则 | 43 | 严格 GBK、无 BOM、无 `//`、无 C99 构造、无控制台代码页 API、无 `CreatePipe`、COMSPEC 重定向、`&dwThreadId`、`MAKEWORD(1,1)`、AST 级声明顺序、`LOWORD` build、内存字节/MB、动态 `GetDiskFreeSpaceExA`、`verify_win98.c` 同步修正 |
| 构建 | 8 | `build.bat client` → `client\dsh98.exe`，0/0；`clienttest` 0/0；`verify` 0/0 |
| PE / 资源 | 14 | 32 位 PE32、GUI 子系统、`WSOCK32.DLL`、无 `WS2_32`、未导入控制台代码页 API、内含 GBK 中文标签、RT_ICON/RT_GROUP_ICON/RT_VERSION id=1 |
| SHA-256 / CRC32 已知向量 | 13 | 4 组向量与 `hashlib`/`zlib` 完全一致 |
| GUI 运行时冒烟 | 3 | 真实窗口创建、控件集合实例化、`WM_CLOSE` 后退出码 0（工作线程正常回收） |
| 端到端协议 | 70 | 配对/注册/心跳/chat；`sys.info`、`diag.snapshot`、`fs.list`(根与子目录)、`fs.read`(GBK 文本不失真)、`chat` 任务、`file.download`（`/dl` 头校验 + inbox 落盘 + 字节一致）、幂等去重、`fs.push` 被 host 拒绝、能力集/代际/OS 字符串、`/ping` GBK JSON、UDP 发现回填编辑框后由真实「配对并连接」点击完成配对、内存字节→MB、磁盘 64 位容量（与 OS 视图一致）、版本 build ∈ [0,65536) |
| 持久化 token / 离线队列 / 取消 | 8 | 配置文件落盘、无配对码重启复用 token、离线 `CANCEL_REQUESTED` 被客户端回报 `CANCELLED` |
| UDP 自动发现 | 5 | 真实 `DISCOVER_DSH98_HOST` 应答、端口正确、目标可用、干净退出 |
| 撤销处理 | 3 | 撤销后 `/register` 返回 401，客户端报错退出，配置保留供人工重配 |

运行方式：`python tests/test_phase3.py`（约 44 s，使用临时数据目录与随机端口，`--chat-backend echo`，结束自动清理 daemon/客户端/临时文件）。

**生产 GUI 从不被自动化阻塞启动**：测试只做“开窗 → 检查 → `WM_CLOSE`”的有界冒烟；协议层用同一 `main.c` 的 console harness 验证。

---

## 5. Phase 4 实现摘要

`dsh98_plugin/plugin_gui.py`：Tkinter + ttk 纯视图。

- **无独立状态源**：设备、任务、配对窗口每次都经 `DaemonManager.ipc_request`（`IPC_SECRET`，仅 127.0.0.1）现取现渲染；不读 `security.json / tasks.json / daemon.json / ipc.secret / audit.log`，不缓存设备/任务状态。
- **管理视图**：设备树（ID/名称/系统/代际/协议/能力/心跳/在线状态 + 撤销）、任务树（状态过滤、投递次数、错误、详情 JSON、取消）、配对码（生成/倒计时/有效期）、文件下发（设备下拉、文件选择、远端名、覆盖开关、SHA-256/CRC32 预览、`/ipc/share` + `file.download` 入队）。
- **关闭窗口只销毁 Tk**：不调用 `manager.stop`，不触碰 MCP；后台 daemon 与 MCP 完全独立。
- **可自动化契约**：`--selftest --action status|pair-code|push-and-snapshot` 以 `withdraw()` 隐藏窗口、输出 JSON 快照后退出（所有 GUI 调用均带超时），供 `tests/test_phase4.py` 驱动。

---

## 6. Phase 4 验收结果（75 项，0 失败）

| 分组 | 项数 | 关键断言 |
|---|---|---|
| 纯视图静态约束 | 33 | 模块可编译、文档声明纯视图、无状态文件读取、无 `manager.stop`、无自带网络栈、所有数据经 `ipc_request`、`tk.Tk()` 不在模块级、控件与中文标签齐全、daemon/MCP 不依赖 Tk 且不反向引用视图 |
| 实时状态跟随与动作 | 30 | 空态=daemon 真值；生成的配对码与 daemon `pairing/status` 一致；真实配对设备出现在视图且名称/代际/能力与 `/ipc/devices` 相同；文件下发产生 `file.download` 任务（`payload.path=inbox\…`）、取消任务、`/dl` 字节一致且 SHA-256 头正确；撤销后视图读到 `revoked_at`（无本地缓存） |
| 真实窗口 | 8 | Tk 窗口创建并可见、打开期间 daemon 正常、`WM_CLOSE` 后进程退出码 0、daemon 同 pid 存活、IPC 仍鉴权可用 |
| MCP 独立性 | 4 | GUI 关闭后 MCP stdio 适配器仍可 `initialize` 并 `tools/list` 出三个工具 |

运行方式：`python tests/test_phase4.py`（约 5 s，临时数据目录 + 随机端口，结束自动清理）。

---

## 7. 回归验证

| 命令 | 结果 |
|---|---|
| `python tests/test_phase1.py` | 112 checks, 0 failed |
| `python tests/test_phase2.py` | 51 checks, 0 failed |
| `cmd /c build.bat verify` | OK（`build/verify_win98.exe`） |
| `cmd /c build.bat selftest` | OK（32 位 NT console + NT GUI 探针） |
| `cmd /c build.bat client` / `clienttest` | OK，0 warnings / 0 errors |

---

## 8. 已知限制（不阻塞 MVP，留待 Phase 5 / v2）

1. **Win98 非 ASCII 下载文件名**：`/dl` 路径由 daemon 以 UTF-8 百分号编码生成；Win98 SE 无 UTF-8 代码页（除非装 unicows）。客户端会尝试 GBK→UTF-8 转换，失败时返回明确失败（不写半截文件）。Win98 建议使用 ASCII 文件名；XP 支持中文名。
2. **`fs.push`**：冻结的 HTTP 面没有 client→host 上传通道，客户端不声明该能力；文件推送走 `file.download`（已验收）。
3. **客户端 token 存储**：Win98 无 DPAPI，`dsh98_client.ini` 为明文 token（daemon 端只存 SHA-256）。文件位于客户端程序目录，建议限制该目录权限。
4. **防火墙**：Win98 访问台式机仍需放行 TCP 8765 / UDP 8081（此前未自动添加规则）。
5. **真实模型**：Phase 5 需要 `DEEPSEEK_API_KEY` 且不得写入仓库；Phase 3/4 测试均使用 `--chat-backend echo`，不消耗凭据。
6. **本机 DSH profile 未修改**、MCP bundle 未安装（按冻结约束）。

---

## 9. 复现命令

```powershell
# 构建
cmd /c build.bat client        # -> client\dsh98.exe (GUI, 0 warnings)
cmd /c build.bat clienttest    # -> build\dsh98_clienttest.exe (自动化 harness)

# 验收
python tests/test_phase3.py    # 373 checks (v1.2.1)
python tests/test_phase4.py    # 161 checks (v1.2.0)

# 回归
python tests/test_phase1.py
python tests/test_phase2.py
cmd /c build.bat verify
cmd /c build.bat selftest
```

GUI 手工验证（可选）：把 `client\dsh98.exe` 与 `assets\dsh98.ico` 无关地复制到 Win98/XP 虚拟机，先在台式机 GUI「生成配对码」，客户端输入配对码 → 配对并连接；任务列表与日志会显示心跳与下发任务。
