# DSH-98 Bridge（原生 DSH 插件）

把 Win98/XP 复古设备接入当前 DSH 桌面端：不再依赖独立 headless 进程与
`DEEPSEEK_API_KEY`，而是作为 DSH 原生插件运行。

## 能力

- **原生工具**（`ctx.tools.register`，与 DSH 内置工具同级）：
  - `retro_status`：设备列表、代际/CAPS、在线状态、任务计数；
  - `retro_exec`：向设备派发一个能力操作（`sys.info`、`diag.snapshot`、`fs.list`、
    `fs.read`、`fs.push`、`file.download`、`chat`），阻塞到终态，超时自动取消；
  - `retro_push_file`：本地文件（≤2 MiB）→ daemon `share/` → 设备 `inbox\`，
    校验 SHA-256/CRC32 后落盘。
- **守护进程自启**：插件加载时通过 `python -m dsh98_plugin.core.daemon_manager start`
  保证单例 daemon 运行，工具调用前也会再次确认。
- **管理入口**：在 DSH 对话中输入 `/dsh98` 打开 Tkinter 管理界面；
  `/dsh98 status` 查看状态，`/dsh98 code` 生成六位配对码。
- **对话桥**：插件在 `127.0.0.1` 随机端口启动带令牌的 `/chat` 桥，并把描述符写入
  daemon 数据目录的 `dsh_bridge.json`；daemon 的 `POST /chat` 优先使用该桥，
  由 `ctx.llm.stream()` 调用本机 DSH 当前账号与模型选择，因此无需外部 Key。
  daemon 会把当前 `device_id` 与客户端附带的 `device_snapshot` 一并传给桥；桥注入
  “已配对的 Win98/XP 设备”系统提示，并通过 `ctx.llm.stream({ tools })` 挂载
  `retro_status` / `retro_exec` / `retro_push_file`，最多进行 4 轮工具调用后给出
  中文答复。设备在等聊天回复时无法 `/poll`，所以系统信息直接用快照回答；同设备
  `retro_exec` 会被快速拒绝，文件推送则 queue-only（回复后设备再下载）。桥内另有
  一个私有的 `retro_download_to_device`：从公开 http(s) 地址下载到台式机临时目录
  （≤2 MiB），再推到设备 `inbox\`，临时目录随即清理；它不会出现在 DSH 的全局
  工具列表中，也不会执行或安装下载物。

## 使用

1. 安装插件并启用后，直接在对话中让 Agent 调用 `retro_status` / `retro_exec` /
   `retro_push_file`。
2. Win98/XP 客户端输入 `/dsh98 code` 生成的配对码完成首次配对。
3. `/dsh98 gui` 打开管理视图（设备、任务、配对码、文件下发）。

## 限制

- 内网文本严格 GBK；模型输出中的 Emoji/生僻字会以替换字符处理，不会崩溃。
- `file.download` 只写入客户端 `inbox\`，单文件上限 2 MiB（MVP 冻结范围）。
- 桥内 `retro_download_to_device` 仅接受公开的 http(s) URL：回环、私网、链路本地
  地址与带凭据的 URL 会被拒绝；空文件与超过 2 MiB 的响应也会失败，临时文件在
  推送结束后删除。
- 聊天期间设备阻塞等待回复：文件推送返回 `queued=true`，设备在本条回复后下载；
  只有 `verified=true` 才表示已送达。
- Win98 客户端“运行日志”为只读多行 EDIT，按窗口宽度自动折行并保留最近 100 条；
  回复中的换行会统一归一化为 CRLF（段落/空行完整保留），按 GBK 双字节与
  `\r\n` 边界分段写入，`EM_SETLIMITTEXT` 解除 32 KB 默认上限；批量追加时
  暂停重绘，56,000 字符后压缩为最近日志。
- 聊天输入上限 **32768 字节**；回复超过 **3,000 字节**时，完整 GBK+CRLF 文本
  写入 `inbox\chat_YYYYMMDD_HHMMSS.txt`，主日志只显示前 3,000 字节预览与
  文件名提示。底部 **查看全文** 按钮打开只读阅读窗口，按 16 KB/页（GBK 与
  CRLF 对齐）翻页，并提供 上一页 / 下一页 / 打开文件；无论回复多长，EDIT
  每次最多渲染 16 KB，避免 Win9x 64 KB 控件上限导致卡死。
- 聊天输入框与窗口尺寸跟随桌面工作区，640×480 分辨率下仍保证底部输入行与
  “发送/查看全文”按钮完整可见。
- Win98 无 UTF-8 代码页时，非 ASCII 文件名会被拒绝；建议使用 ASCII 文件名。
- 需要本机 Python（默认 `python`）与 `<repo>` 仓库；可用环境变量
  `DSH98_PYTHON`、`DSH98_REPO_ROOT`、`DSH98_DATA_DIR` 覆盖。
- daemon 与 MCP 仍是独立进程；关闭本插件的管理窗口不会停止它们，卸载插件也不会
  删除已配对设备数据。
