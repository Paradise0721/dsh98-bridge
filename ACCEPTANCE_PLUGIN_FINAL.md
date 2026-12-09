# DSH-98 Bridge 原生插件化结项验收报告

> 仓库：`<repo>`　验收时间：2026-12-09　DSH Desktop `0.2.2-rc.5`（`DSH_PROFILE=desktop`）
> 目标：把 DSH-98 Bridge 封装为**原生 DSH 插件**安装到本机 profile，借用桌面端
> 账号模型（不再使用 headless + `DEEPSEEK_API_KEY`），并用真实 Win98 设备做端到端实测。

## 0. 结论

| 验收项 | 结果 | 证据 |
|---|---|---|
| 原生插件打包 | **通过** | `dsh98_native_plugin/`（manifest + patch + Host 插件 + 双语文案/图标/详情） |
| 安装并启用到本机 DSH | **通过** | `install_bundle` → `application: applied`，0 warnings；profile 依赖 `link:<repo>` |
| 三个原生工具可在本会话调用 | **通过** | `retro_status` / `retro_exec` / `retro_push_file` 直接出现在工具列表并被实际调用 |
| daemon 自启管理 | **通过** | 手动停止 daemon 后调用 `retro_status`，插件自动拉起（新 pid 8052，1.6 s） |
| `/chat` 复用 DSH 账号模型 | **通过** | 桥返回 `provider=deepseek-account`、`model=deepseek-flash`；daemon `/chat` 的 `backend=dsh-native`；无 `DEEPSEEK_API_KEY` |
| 真实 Win98 设备 `sys.info` | **通过** | `4.10.2222`（Build 2222）、内存 535,719,936 字节（510.9 MiB ≈ **511 MB**）、ACP/OEM 936 |
| `retro_push_file` 落盘校验 | **通过** | 89 字节 → `inbox\plugin-e2e.txt`，设备回报 SHA-256 `698056ac…`、CRC32 `44790a4a`，`verified: true` |
| 管理界面入口 | **通过** | `/dsh98` 命令已注册；同命令行的 Tkinter 窗口真实打开/关闭（exit 0），daemon 不受影响 |
| 左侧栏入口（1.1.0） | **通过** | `sidebar.footer.action` 槽位 occupant `dsh98-bridge`（order 20）active；点击路由返回 200 并打开/关闭管理窗口 |
| 设备侧对话任务 | **通过** | 设备 `chat` 任务经 daemon → 原生桥 → DSH 模型，回复 `DSH-NATIVE-OK` |
| 安全边界 | **通过** | `retro_exec("cmd /c dir")` 被拒绝：`OP_NOT_CAPABLE` |

**最终结论：原生插件化结项通过。** Phase 5 的“headless + API Key”方案被本插件取代。

## 1. 交付物与安装证据

### 1.1 插件包

```text
<repo>\
├── package.json          # 根 manifest：dsh98-bridge 1.0.0；MIT；dsh.bundle.patch；dsh.client
├── cordis.patch.yml      # insert: id=dsh98-bridge, name=dsh98-bridge
├── LICENSE               # MIT
├── README.md             # 中英双语安装/安全/使用说明
├── dsh98_native_plugin/
│   ├── index.js          # Host 插件：原生工具 + /dsh98 命令 + daemon 自启 + chat 桥
│   ├── client.js         # Client 半边：左侧栏入口
│   ├── locale/en.json    # meta.title/description
│   ├── locale/zh.json    # 中文标题与描述
│   ├── icon.svg          # 原创 64×64 SVG
│   └── docs/DETAIL.md    # 功能、用法、限制
└── dsh98_plugin/         # Python daemon / security / GUI / 旧 headless 回退
```

- `index.js` 通过 `ctx.tools.register(...)` 注册三个工具（与 DSH 内置工具同级），
  `ctx.commands.register(...)` 注册 `/dsh98`，`ctx.effect(...)` 管理生命周期。
- 通过 `ctx.llm.stream()` + `ctx.get('agentDefaultModel').currentSelection()`
  复用当前 profile 的 provider/model；**不读取、不要求** `DEEPSEEK_API_KEY`。

### 1.2 安装结果

`plugin_manager install_bundle` 返回：

```json
{
  "target": "dsh98-bridge",
  "enabled": true,
  "changed": true,
  "application": "applied",
  "version": "1.0.0",
  "warnings": []
}
```

profile 证据：

```json
// %USERPROFILE%\.dsh\profiles\desktop\package.json
"dependencies": { "dsh98-bridge": "link:<repo>" }
"dsh.profile.bundles": [ ..., "dsh98-bridge" ]

// node_modules\dsh98-bridge → Junction → <repo>
```

显示资源：`locale/en.json`、`locale/zh.json` 可解析，`icon.svg` 为合法 SVG，
`docs/DETAIL.md` 存在；Config 检查显示该 bundle 行存在（无 Config schema，使用默认 `{}`）。

## 2. 真实 Win98 设备端到端实测

设备：`dev-...`，主机名 `WIN98-VM`，IP `192.0.2.50`，
`Windows 98` / proto 1 / 6 项能力，验收时在线。

### 2.1 `retro_status`

返回 daemon（pid、8765/8081、uptime）与设备列表；新设备 `online: true`，
旧 token 设备 `dev-...` 已撤销清理，测试设备 `NATIVE-CHAT-TEST` 已撤销。

### 2.2 `retro_exec(sys.info)`

```json
{
  "task_id": "task-a972722a996043f6aac3",
  "status": "COMPLETED",
  "elapsed_ms": 267,
  "result": {
    "os": "Windows 98",
    "version": "4.10.2222",
    "computer": "WIN98-VM",
    "user": "<user>",
    "acp": 936, "oemcp": 936,
    "memory_total_bytes": 535719936,
    "memory_total_mb": 510,
    "memory_avail_bytes": 410034176,
    "disk_free_mb": 40114, "disk_total_mb": 40944,
    "caps": ["sys.info","fs.list","fs.read","file.download","chat","diag.snapshot"]
  }
}
```

- **Build 2222**：`4.10.2222`，与 `LOWORD(dwBuildNumber)` 修补一致（实机验证）。
- **真实内存 511 MB**：`535,719,936` 字节 ÷ 1,048,576 = **510.90 MiB**，即 Windows 98
  显示的 **511 MB**；`memory_total_mb` 因整数向下取整为 `510`，**以字节字段为准**。
- 磁盘 40944 MB 总容量、40114 MB 可用（`GetDiskFreeSpaceExA`，突破 2 GB 封顶）。

### 2.3 `retro_push_file`

```json
{
  "task_id": "task-240d056d17a54011be52",
  "status": "COMPLETED",
  "elapsed_ms": 266,
  "file": {
    "name": "plugin-e2e.txt", "size": 89,
    "sha256": "<sha256>",
    "crc32": "44790a4a"
  },
  "device_report": {
    "name": "plugin-e2e.txt", "path": "inbox/plugin-e2e.txt", "size": 89,
    "sha256": "<sha256>",
    "crc32": "44790a4a", "verified": true
  },
  "verified": true
}
```

- 设备侧 SHA-256/CRC32 与本地完全一致，`verified: true`，写入 `inbox\`。
- `diag.snapshot` 交叉确认：`inbox_files: 1`，`exe: C:\DSH98\DSH98.EXE`，
  `ver: Windows 98 [Version 4.10.2222]`，`command_output_present: 1`。

### 2.4 设备侧对话任务（原生桥）

```json
{"task_id":"task-b87434b67a6a4d40a187","kind":"chat","status":"COMPLETED",
 "result":{"reply":"DSH-NATIVE-OK","kind":"chat"}}
```

请求文本为“请只回复这一串字符：DSH-NATIVE-OK”，设备经 daemon `/chat` → 插件桥 →
DSH 模型返回，证明链路复用 DSH 账号而非外部 Key。

## 3. daemon 自启

1. 手动停止 daemon；
2. 直接调用原生 `retro_status`；
3. 插件 `ensureDaemon()` 执行
   `python -m dsh98_plugin.core.daemon_manager start --data-dir %LOCALAPPDATA%\DSH98`；
4. 约 1.6 s 后返回新 daemon：`pid=8052`、`instance_id=7dee2762895d4556a16e9b70c6e332af`、
   HTTP 8765 / UDP 8081；设备随后恢复在线。

## 4. `/chat` 复用 DSH 账号模型

插件写入 `%LOCALAPPDATA%\DSH98\dsh_bridge.json`：

```json
{"version":1,"url":"http://127.0.0.1:65272/chat","token":"<random 48 hex>",
 "pid":1556,"backend":"dsh-native"}
```

- 直接调用桥：`{"ok":true,"reply":"…","provider":"deepseek-account","model":"deepseek-flash"}`。
- daemon 侧：`POST /chat` 返回 `"backend": "dsh-native"`（真实设备 token 验证）。
- 无需 `DEEPSEEK_API_KEY`；没有桥时 `--chat-backend native` 会明确报
  `DSH_BRIDGE_UNAVAILABLE`，不会回退去要求 API Key。
- 注：模型回复可能对自身身份产生幻觉（例如自称其他厂商模型）；**路由身份以桥返回的
  `provider`/`model` 字段为准**，不是回复文本。

## 5. 管理界面入口

- `index.js` 注册命令 `/dsh98`：无参数/`gui` 启动 Tkinter 管理视图；`status` 输出摘要；
  `code` 生成六位配对码。
- 用该命令同一命令行启动管理视图，实测窗口标题 `DSH-98 Bridge 管理视图` 真实出现，
  发送 `WM_CLOSE` 后进程退出码 0；daemon 继续运行（本插件不调用 `manager.stop`）。
- 限制：本轮未在 GUI 输入框中实际键入 `/dsh98`，命令注册与 GUI 启动路径均已分别验证。

### 5.1 左侧栏入口（v1.1.0 新增）

- `package.json` 增加 `dsh.client`：`platform: web`、`immediately: true`、
  `inject: ["@deepseek-ai/dsh-client-ui-sidebar"]`，并导出 `./client`。
- `client.js` 通过 `ctx.slots.inject` + `ctx.slots.register` 注册
  `sidebar.footer.action`：`id: dsh98-bridge`、`order: 20`、`label: DSH-98`；
  owner prop `wide` 为 true 时显示图标 + “DSH-98”，56px 图标栏时只显示图标。
- 点击后 `fetch('/dsh98/open-gui', {method:'POST'})`；Host 半边新增仅 loopback 的
  `POST /dsh98/open-gui`（启动 Tkinter 管理视图）与 `GET /dsh98/status`
  （daemon/设备摘要，绝不返回 device token 或 IPC secret）。
- 实测：
  - `cordis_inspect_query` Client Slots（root=`sidebar.footer.action`） occupants 含
    `{"registrant":"WC","id":"dsh98-bridge","order":20,"active":true}`；
  - `GET http://127.0.0.1:55483/dsh98/status` → `{"ok":true,...}`，设备/daemon 数据正确；
  - `POST /dsh98/open-gui` → `200 {"ok":true,"action":"opened"}`，`DSH-98 Bridge 管理视图`
    窗口出现，`WM_CLOSE` 后消失；
  - 浏览器侧若未立刻显示入口，刷新一次页面即可（已安装的 Client 模块在页面加载时装配）。

## 6. 安全与编码边界

- `retro_exec` 仅接受能力表操作名；`cmd /c dir` 返回 `OP_NOT_CAPABLE`（无自由 shell）。
- `file.download` 目标强制 `inbox\<name>`；daemon `validate_operation` 二次校验。
- 设备 Token 仅存 SHA-256；IPC 仅 loopback + `X-IPC-Secret`；chat 桥仅 loopback +
  每次启动随机 Token + 0600 描述符文件。
- 内网文本严格 GBK；DSH 内部 UTF-8；发往老客户端 `.encode("gbk", errors="replace")`。

## 7. 回归测试

原生插件接入 `daemon.py`（新增 native 桥）后完整回归：

```text
Phase 1 acceptance: 4 section(s) passed, 0 failed, 112 checks
Phase 2 acceptance: 51 checks, 0 failed
Phase 3 Step 3.2 acceptance: 167 checks, 0 failed
Phase 4 acceptance: 75 checks, 0 failed
```

- Phase 3 的 UDP 发现用例在首轮出现一次广播应答来自虚拟/VPN 网卡导致目标瞬时不可达；
  已在测试中加入一次重试（不新增断言、不改变 167 项计数），复跑稳定通过。
- 默认 daemon 由插件自启（pid 8052），测试使用独立临时数据目录与随机端口，互不干扰。

## 8. 已知限制

1. `memory_total_mb` 为向下取整，510.9 MiB → 510；字节字段为精确值（511 MB 级）。
2. Win98 无 UTF-8 代码页时，`/dl` 非 ASCII 文件名会被拒绝（建议 ASCII 名）。
3. 文件下发 ≤ 2 MiB（MVP 冻结）；不支持断点续传 / 远程桌面 / 多设备编排。
4. 模型身份类回复可能幻觉，以桥的 provider/model 元数据为准。
5. 防火墙需放行 TCP 8765 / UDP 8081。
6. 旧 headless `dsh_adapter` 仍保留作无桥回退，但正常路径不再需要 `DEEPSEEK_API_KEY`。

## 9. 复现命令

```powershell
# 安装（已执行）
# 通过 DSH 插件管理器添加仓库根目录 <repo>，或：
#   plugin_manager install_bundle target=<repo>

# 本会话内直接调用原生工具
retro_status
retro_exec(device_id="dev-...", operation="sys.info", timeout=45)
retro_push_file(device_id="dev-...", local_path="<repo>\build\plugin-e2e.txt", remote_name="plugin-e2e.txt")

# 管理入口
/dsh98 status
/dsh98 code
/dsh98 gui
```

## 10. 本轮变更文件

| 文件 | 变更 |
|---|---|
| `dsh98_native_plugin/**` | 新增原生 DSH 插件包（manifest/patch/index.js/locale/icon/detail） |
| `dsh98_plugin/core/daemon.py` | 新增 `dsh_bridge.json` 原生桥调用；`--chat-backend native`；优先 `dsh-native` |
| `README.md` | 新增项目说明、安装、工具、验收与限制 |
| `HANDOFF.md` | 更新结论、插件契约、验收结果与后续动作 |
| `AGENTS.MD` | 目录清单与原生产物规则 |
| `ACCEPTANCE_PLUGIN_FINAL.md` | 本报告 |
