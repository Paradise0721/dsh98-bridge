# DSH-98 Bridge 跨会话开发交接文档（HANDOFF）

> 仓库根目录：`<repo>`  
> 新会话请先读本文件与 [AGENTS.md](../AGENTS.MD)，然后直接执行第 5 节 Next Action；无需重新通读全部源码。

## 0. 当前结论

- **2026-12-15 v1.4.0 对外发布准备完成（双真机展示截图 / README 精简 / release 发行包；未执行 git 提交）**：
  - **双真机展示测试**：VMware 中两台真机均运行最终 v1.4.0 客户端（`client/dsh98.exe`，162,304 B，SHA-256 `220649674604227ce131552bce6a1ede816eb56d5a79764c840a13da5edcf90c`；`diag.snapshot.exe_sha256` 一致），并开启客户端内置「隐藏敏感信息」。
    - **Windows XP SP3**（`dev-8255…`，`os_tier=nt5`）：在客户端点击「工具箱」→输入 `1`→发送，本地完成 204 字节驱动检查并交给模型；模型分析确认唯一异常为 `Serial` 设备 Code 24（`problem=24`），并给出串口/幽灵设备排查建议。`assets/xp-v140-toolbox.png`（1024×768，160,401 B，SHA-256 `5958ec49f390593889bb679d1033d611b04798e5e975140f19621c2be193c543`）已嵌入 README。
    - **Windows 98 SE 4.10.2222**（`dev-02a2…`，`os_tier=win9x`）：点击「工具箱」后完整显示 `[1]~[8]` 编号菜单、`[0]` 取消与「工具箱模式」状态（菜单本身不发起网络请求）。`assets/win98-v140-toolbox.png`（1024×768，267,198 B，SHA-256 `9ac618ac2688e0029f93142103d56254073517989f1c324f50c91d5144959a3d`）已嵌入 README。
  - **清理**：已删除两机上的临时 helper `vmui.exe`、`vmui.log`、`vmui_log.txt` 与 XP `inbox\shot_20261215_215345.bmp`；已删除宿主机 `build/v140-shots/` 临时目录与 `pulls\dev-8255…\shot_20261215_215345.bmp`；两端客户端已重新启动并保持连接（本次演示会话保留在各自 `inbox\session_*.txt` 与 daemon 会话库中供审计）。未执行任何 `git commit` / `git push`。
  - **README 精简**：`README.md` 由 527 行精简为 239 行，去除 v1.0–v1.3 旧版本流水账与冗长实现细节；保留中英双语、项目价值、v1.4.0 核心特性（零依赖单文件客户端自适应、双向大文件传输与 HTTP 206/`.part` 续传 + `outbox\` 主动上传、本地零消耗工具箱 1~8、双端脱敏）、工具箱速查表、架构、快速上手、安全边界、构建测试；以相对路径 `assets/...` 嵌入 2 张新增 v1.4.0 截图与 7 张既有有效截图（v1.3.0 三张 + v1.2.0 四张）。
  - **发行包（`release/`，git 忽略）**：
    - `dsh98-client-win98-xp-v1.4.0.zip`：96,411 B，SHA-256 `ad94435261191fbebe18dbb3e59508a8856da1045c51c45b427bb7f42ea588c3`；含 `dsh98.exe`（162,304 B，`2206…f90c`）、GBK/CRLF `使用说明_Win98_XP.txt`（6,459 B，已更新 v1.4.0 工具箱/断点续传/10 能力说明）与 `LICENSE`。
    - `dsh98-bridge-plugin-v1.4.0.zip`：2,465,495 B，SHA-256 `86c39b311e15eb9af6f43ab08777248ba538b6a2350603ca38aeafd43a92f200`；25 个条目：根 `package.json`/`cordis.patch.yml`/`README.md`/`LICENSE`、`dsh98_native_plugin/`（index.js、client.js、icon.svg、locale、docs/DETAIL.md）、`dsh98_plugin/`（plugin_gui.py + core 5 文件）、`assets/` 下 10 张 PNG 实机截图（含本次新增 2 张）；不含测试/构建/文档/嵌套兼容 manifest/`dsh98.exe`/临时配置。
    - `release/SHA256SUMS.txt` 已更新（两个 zip + client exe）；`package.json` 的 `files` 由 `assets/win98-vm.png` 改为 `assets/*.png`，使插件打包自动包含 README 引用的全部截图。
    - 打包校验：zip `testzip()` OK、打包 manifest 1.4.0、zip 内 README 与仓库一致、隐私扫描 0 命中（本机用户名、仓库路径、私网 IP、真实设备 ID、64 hex token、API key）。
  - **本次文档/文件清单（供 GitHub Desktop 核对）**：
    - 新增：`assets/xp-v140-toolbox.png`、`assets/win98-v140-toolbox.png`、`release/dsh98-client-win98-xp-v1.4.0.zip`（git 忽略）、`release/dsh98-bridge-plugin-v1.4.0.zip`（git 忽略）。
    - 修改：`README.md`、`docs/HANDOFF.md`、`docs/RELEASE_READINESS.md`（更新为 v1.4.0 发布就绪报告）、`package.json`（`files` 含全部截图）、`release/使用说明_Win98_XP.txt`、`release/SHA256SUMS.txt`。
    - 未提交：按要求未执行 `git commit` / `git push`，由仓库所有者在 GitHub Desktop 中审查后提交。

- **2026-12-15 v1.4.0 Milestone 2 Gate 1 & Gate 2 最终 PASS（独立验收放行）**：
  - **Gate 1 PASS**：审查确认 `pnp_problem_is_anomaly()` 仅按 `problem != 0UL` 判定异常，`toolbox_collect_drivers()` 不再以 `DN_STARTED` 作为健康条件；`tests/test_phase3.py` 新增 `--pnp-selftest`（7/7，覆盖 `status 0x1802000/0x41802000` + `Problem=0` 未置/已置 `DN_STARTED`、以及 Code 10/24/28）并把工具箱 `[1]` 回归收紧为“被报告设备不含 `problem=0`，且异常计数等于非零 Problem 设备数”。`client/main.c` 为 GBK CP936 无 BOM、无 C89 违规；`build.bat client`/`clienttest` 0 warnings/0 errors；`--mt-selftest hooks=1 heap=0`、`--path-selftest ok=1`；回归 **Phase 1/2/3/4 = 367/51/553/165，合计 1,136 项 0 失败**。最终构建 `client/dsh98.exe` SHA-256 = `220649674604227ce131552bce6a1ede816eb56d5a79764c840a13da5edcf90c`。
  - **Gate 2 PASS（双真机）**：XP 与 Win98 客户端均已覆盖为该 SHA-256 的最终构建并重启，`diag.snapshot.exe_sha256` 与本地一致；宿主 daemon `/health` 1.4.0。
    - **Windows XP SP3**：`[1]` 工具箱实测仅报告真实 `Serial` 设备，`problem=24/Code 24`，输出“异常 PnP 设备数量: 1”；上一轮误报的 EISA 中断控制器、System timer、DMA controller、System speaker、2×Motherboard resources、HPET 等 `Problem=0` 设备全部不再出现，报告内无 `Code 0`，模型明确确认“异常 PnP 设备数量从 8 变成 1，不再把 Code 0 正常设备计入异常”。客户端 PID 1520 存活，`sys.info` 返回 10 项能力，无退化。
    - **Windows 98 SE 4.10.2222**：`[1]` 输出“未发现异常 PnP 设备（Problem=0）”，仅保留真实 BOOTLOG 加载失败记录；setupapi/cfgmgr32 动态加载无崩溃；客户端 PID -2033781 存活，`sys.info` 返回 10 项能力；验收全过程 `WINOA386.MOD` 采样为 0。
  - **清理/结论**：验收产生的 helper 与临时文件已清理；未生成 `release/` 1.4.0 发行包；两端客户端保持最终构建运行。**Gate 1 PASS / Gate 2 PASS，准予放行。**

- **2026-12-15 v1.4.0 Milestone 2 Gate 2 残余 Major 修复（待独立复验）**：
  - **问题**：XP `[1]` 将 7 台 `Problem=0`/`Code 0` 但未置 `DN_STARTED` 的正常系统设备（EISA 中断控制器、System timer、DMA controller、System speaker、2×Motherboard resources、HPET）计入“异常 PnP 设备数量: 8”；原筛选把“未启动”当作异常条件，测试断言仅限制计数 `< 32`，未覆盖 Code 0 误报。
  - **修复**：新增 `pnp_problem_is_anomaly(status, problem)`，判定严格改为 `problem != 0UL`；`toolbox_collect_drivers()` 仅报告 Configuration Manager Problem 非零的设备，`DN_STARTED` 不再作为健康判定条件；无异常文案同步为“未发现异常 PnP 设备（Problem=0）”。`[client/main.c](D:/DSH98/client/main.c)` 中该逻辑位于约第 8028 行。保留 `DSH98_DN_STARTED=0x00000008UL` 常量定义供状态诊断使用，但不再代表异常。
  - **回归补强**：新增 `dsh98_clienttest --pnp-selftest`，对 XP 实际报告的 status `0x1802000` / `0x41802000` + problem 0、未置/已置 `DN_STARTED` 的 problem 0，以及 problem 10/24/28 共 7 组用例断言；`tests/test_phase3.py` 的静态门禁改为断言只按 `problem != 0` 报告、旧 `(status & DSH98_DN_STARTED) && problem == 0` 条件不得存在；真实工具箱 `[1]` 回归从“计数 < 32”收紧为“任何被报告设备都不得是 problem=0，且计数等于非零 problem 设备数”。
  - **构建/回归**：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**；`--mt-selftest` = `hooks=1 heap=0`；`--path-selftest` = `api=1 normalize=1 case=1 trailing=1 short_long=1 ok=1`；`--pnp-selftest` 7/7 通过。Phase 1/2/3/4 = **367/51/553/165**，合计 **1136 项，0 失败**。`client/main.c` 保持 GBK（CP936）无 BOM；未生成 `release/`，未启动 VMware，等待独立审查官复验 XP `[1]`。

- **2026-12-15 v1.4.0 Milestone 2 Gate 1 PASS / Gate 2 FAIL（独立验收）**：
  - **Gate 1 PASS**：逐项复核 XP GUI 下载栈修复（`dl_stream_request` 的 2×8 KB 缓冲、`client_download_file` 的 probe 缓冲、`client_worker` 的 32 KB 聊天缓冲均已堆分配并在全部成功/错误分支释放；上传使用 256 KB 堆块、截图使用堆位图/行缓冲，上传/截图单帧栈受控）、`DSH98_DN_STARTED=0x00000008UL`、`path_canonical_existing()` 动态 `GetLongPathNameA` + 大小写/尾随反斜杠去重、`[5]` 仅 `also_chat` 提示、`client/main.c` 为 GBK CP936 无 BOM 且 C89。`build.bat client`/`clienttest` 0 warnings/0 errors；`--mt-selftest` = `hooks=1 heap=0`；`--path-selftest` = `api=1 normalize=1 case=1 trailing=1 short_long=1 ok=1`；回归 **Phase 1/2/3/4 = 367/51/546/165，合计 1,129 项 0 失败**。
  - **Gate 2 环境**：宿主 `/health` 为 1.4.0；插件 `dsh98-bridge` 1.4.0 enabled（`index.js` 19:07，DSH bridge 20:18 更新加载）。XP 与 Win98 均已推送 SHA-256 `87aded7b0cfacb230bed85ce897cef626c8828f77fcafc4bc42e790903ce92eb` 的新 `dsh98.exe` 并重启，两端 `diag.snapshot.exe_sha256` 校验一致。
  - **XP 通过项**：34 B、22 MiB 普通下载、带 5 MiB `.part` 的 22 MiB 续传均 COMPLETED/`verified=true`，回读文件 SHA-256 与源一致、`.part` 已原子删除、客户端 PID 252 全程未变，日志出现“续传已确认，从 5242880 字节继续接收”；`[3]` TEMP 仅统计一次（33 MB，合计 34 MB，无短/长路径重复）；`[5]` 18 个 outbox 文件全部上传，日志“上传完成，共 18 个文件（失败 0 个），未调用大模型”，无“已上传但未附带到本次分析”提示，会话消息数不变（未触发 `/chat`）。
  - **Win98 通过项**：`[1]` 输出“未发现异常 PnP 设备（已启动且 Problem=0）”，动态 setupapi/cfgmgr32 无崩溃；34 B 小文件与带 300 KB `.part` 的 1 MiB 续传均 `verified=true`、回读 SHA-256 一致、`.part` 已删除；PID -2033781 不变，验收全程 `WINOA386.MOD` 进程数为 0（验收开始时清掉了一个上一会话遗留的 WINOA386.MOD）。
  - **Gate 2 FAIL（Major，`[1]` 驱动检查仍误报正常设备）**：XP `[1]` 仍输出“异常 PnP 设备数量: 8”，其中 7 台为 Problem=0/Code 0 的正常系统设备（EISA programmable interrupt controller、System timer、Direct memory access controller、System speaker、2×Motherboard resources、High precision event timer，status 0x1802000/0x41802000，均未置 `DN_STARTED`），仅 Serial 为真实 Code 24；模型再次指出“这个计数会把 Code 0 的正常设备也一起统计进去……按 problem 字段算，真实异常数量是 1 个”。根因：`toolbox_collect_drivers` 仍按 `(status & DSH98_DN_STARTED) != 0 && problem == 0` 跳过，Problem=0 但未置 `DN_STARTED` 的正常设备仍被计入异常；`tests/test_phase3.py` 仅断言 `pnp_match is None or int(...) < 32`，未覆盖该场景。建议将异常判定改为 `problem != 0`（或同时检查 `DN_HAS_PROBLEM`），并补强断言后再复验 XP `[1]`。
  - **结论：Gate 1 PASS，Gate 2 FAIL（REJECT）**，阻塞项仅为上述 XP `[1]` 残余误报；其余 Gate 2 项均通过。验收临时文件（两端 inbox/outbox 测试件、helper/probe/日志、宿主 share/pulls/build 临时件）已清理；未生成 `release/` 1.4.0 发行包；两端客户端保持最新构建运行。

- **2026-12-15 v1.4.0 Milestone 2 Gate 2 FAIL 修复完成（待独立审查复验）**：
  - **Blocker XP GUI `file.download` 进程退出**：根因是 Watcom 工作线程栈布局。XP 按 PE 头以 64 KB 初始栈提交创建线程，而 Watcom 对含大栈数组的函数不生成逐页探测；v1.4.0 M1 在 GUI 下载链新增 `probe_buf[8192]` 后，`client_worker`（原栈上 `chat_text[32768]`）→ `/poll` → `client_download_file` → `dl_stream_request`（原栈上 `headers[8192]` + `buffer[8192]`）越过线程栈初始提交/守卫页，在首块正文写入前即访问异常退出，因此三次复现都留下 0 字节或未增长的 `.part`。现已把 `dl_stream_request` 的 header/body 缓冲、`client_download_file` 的保留前缀扫描缓冲以及 `client_worker` 的 32 KB 聊天缓冲全部改为堆分配并校验失败路径，下载链不再携带大栈数组；`tests/test_phase3.py` 新增**真实 Win32 GUI 窗口**端到端回归：34 字节小文件下载、300,000 字节 `.part` 的 600,000 字节多分块续传、`.part` 原子改名以及进程存活断言。
  - **Major `DSH98_DN_STARTED`**：由错误的 `0x00000001UL`（`DN_ROOT_ENUMERATED`）修正为 `0x00000008UL`（`DN_STARTED`）；`[1]` 继续按“`(status & DSH98_DN_STARTED) != 0 && problem == 0` 跳过、其余报告”筛选异常 PnP 设备，不再把全部已启动且 Problem=0 的设备报为异常。新增源码常量/筛选断言及真实工具箱 `[1]` 提示词行为断言（不再出现 32 个伪异常）。
  - **Major `[3]` Temp 目录重复统计**：新增 `path_canonical_existing()`，通过 `GetModuleHandleA("kernel32.dll")` + `GetProcAddress("GetLongPathNameA")` 动态解析长路径 API（缺失时回退原路径），统一正斜杠/尾随反斜杠后配合 `str_ieq()` 做大小写不敏感去重；`toolbox_add_disk_path()` 以规范化路径查重、入表并扫描，同一物理目录不再同时按短路径与长路径累加。新增 `dsh98_clienttest --path-selftest`，覆盖大小写、尾随反斜杠以及本机 8.3 短路径到长路径归一化（本次实测 `short_long=1`）。
  - **Minor `[5]` 提示语**：`已上传但未附带到本次分析` 现在仅在 `also_chat`（即 `[6]`）时记录，`[5]` 纯上传不再输出分析相关提示；工具箱回归分别断言 `[5]` 不出现、`[6]` 出现。
  - **构建/回归**：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**；`build\dsh98_clienttest.exe --mt-selftest` 输出 `hooks=1 heap=0`，`--path-selftest` 输出 `api=1 normalize=1 case=1 trailing=1 short_long=1 ok=1`；`python tests/test_phase1.py` = **367**、`test_phase2.py` = **51**、`test_phase3.py` = **546**、`test_phase4.py` = **165**，合计 **1129 项，0 失败**。`client/main.c` 重新保存为 GBK（CP936）无 BOM；未生成 `release/`，未启动 VMware，等待独立审查官与双真机复验。

- **2026-12-15 v1.4.0 Milestone 2 Gate 1 独立复审 PASS / Gate 2 双真机验收 FAIL（独立审查）**：
  - **Gate 1 复审 PASS**：M1（GetDIBits 前恢复旧位图）、M2（UI 线程最小化/恢复 + 2,000 ms 事件超时）、M3（`[6]` 16 附件上限/28,000+32,000 GBK 截断）、M4（`[4]` 恢复 6,144 字节）与 BI_BITFIELDS/C89 五项均已核销，未发现新的 Blocker/Major；`client/main.c` 仍为 CP936 无 BOM，PE 无 setupapi/cfgmgr32/WS2_32 静态导入。
  - **构建/回归**：`build.bat client`/`clienttest` 0 warnings / 0 errors；`--mt-selftest` = `hooks=1 heap=0`；Phase 1/2/3/4 = 367/51/515/165 = 1098 项，0 失败。
  - **插件运行时提示**：实机验收开始时 DSH Host 仍运行 17:24 加载的旧 `index.js`（bridge descriptor `updated_at=17:24`），首次 `[6]/[8]` 看不到文本/图像附件；19:35 通过 `plugin_manager` 禁用/重新启用 `include:dsh98-bridge` 重载后，`[6]` 16 个文本附件与 `[8]` 图像均正常进入模型。后续修改 `index.js` 后必须重载插件再验收。
  - **Windows XP SP3（`os_tier=nt5`，10 项能力，`dev-8255aab703dbb5941159b1cb`）**：`[1]` 驱动检查、`[2]` 蓝屏筛查、`[3]` 空间清理、`[4]` 系统信息本地采集与模型分析均返回；`[5]` 18 个 outbox 文件仅上传、不调用 `/chat`；`[6]` 上传 18 个、仅附带前 16 个并在 prompt 注明 2 个未附带，模型成功读取 01–16 正文；`[7]` 最小化截图成功（24-bit，2,359,350 B）；`[8]` 模型收到 24-bit BMP 转换后的 PNG，并读出 Notepad 中的 `DSH98-VISUAL-1214`、`XP DESKTOP MARKER` 与桌面内容；`retro_screenshot` 主动任务 COMPLETED（1.8 s）。
  - **XP Blocker（Gate 2 FAIL）**：`file.download` 使 GUI 客户端进程退出。三次复现：① 22 MiB 文件 + 5 MiB `.part`（续传）；② 22 MiB 文件无 `.part`（普通下载）；③ 34 字节文件无 `.part`（全新启动的客户端）。三次均见 daemon 任务在 180 s 工具超时前保持 **RUNNING**，客户端进程消失；续传用例 `.part` 保持 5,242,880 字节未变，普通/34 B 用例 `.part` 为 0 字节。headless 1098 回归中的 file.download 用例未覆盖该 XP GUI 路径。**阻塞验收。**
  - **Windows 98 SE 4.10.2222（`os_tier=win9x`，10 项能力，`dev-02a2896a34fd58ffcf6625d4`）**：`[1]` setupapi/cfgmgr32 动态解析成功、无缺导出崩溃，BOOTLOG 过滤出 ndis2sup.vxd/字体 LoadFail 记录，模型正常分析；`[7]` 自动降为 16-bit，BMP 1,572,918 B（≤2 MiB）；`[8]` 模型准确读出 Notepad 中的 `DSH98-VISUAL-WIN98-1214`、`WIN98 DESKTOP MARKER` 与桌面；连续 10 轮 `[7]` 全部最小化→恢复→上传成功，客户端进程存活，`sys.info` 可用内存 389,070,848→388,677,632 字节（约 0.4 MB 波动），未观察到 WINOA386.MOD/黑框。
  - **Gate 2 缺陷**：
    1. **Blocker**：XP GUI `file.download` 任务崩溃/退出（见上，3 次复现）。
    2. **Major**：`client/main.c` 的 `DSH98_DN_STARTED` 定义为 `0x00000001UL`，实际应为 `0x00000008UL`，导致 `[1]` 把已启动且 problem=0 的设备全部报为异常：XP、Win98 均输出“异常 PnP 设备数量: 32”；模型两次回复均指出这是误报。BOOTLOG 失败项本身有效。
    3. **Major**：`[3]` 将同一用户 Temp 目录按 `C:\DOCUME~1\...` 短路径与 `C:\Documents and Settings\...` 长路径各统计一次；XP 输出“已扫描冗余目录合计: 67 MB”，实际约 33 MB（模型已指出重复计数）。
    4. **Minor**：`[5]` 在超过 16 个文件时仍打印“已上传但未附带到本次分析（超过 16 个附件上限）”，但 `[5]` 并未分析；建议只在 `[6]` 提示。
  - **结论：Gate 2 FAIL**。未生成 `release/`；已清理本次测试的 outbox、pulls、share、截图、helper 与临时脚本（测试会话保留供审计）；XP 客户端已用 v1.4.0 重新启动，Win98 客户端保持运行。Gate 1 PASS 不等于可发布，需修复上述 Gate 2 缺陷后重新构建、重载插件并复验。

- **2026-12-15 v1.4.0 Milestone 2 Gate 1 打回修复（4 Major + 1 建议）**：
  - **M1 GetDIBits 位图契约**：`screen_save_bmp()` 在 `BitBlt` 后、`GetDIBits` 前恢复旧位图（`SelectObject(memory_dc, old_bitmap); old_bitmap = NULL;`），保证 `hbm` 不再被选入任何 DC；清理路径保持 `DeleteDC` / `DeleteObject` 顺序。
  - **M2 UI 线程归属**：worker 不再直接调用 `ShowWindow` / `SetForegroundWindow`；新增 `DSH98_WM_UI_ACTION` 消息，worker 用 `PostMessageA` 请求 UI 线程最小化/恢复并等待事件确认（2,000 ms 超时保护），UI 线程在 `client_window_proc` 中执行窗口操作。
  - **M3 `[6]` 附件与 prompt 上限**：`[6]` 最多附带 16 个附件（`DSH98_TOOLBOX_MAX_ATTACHMENTS`），超出部分上传后明确提示未附带；prompt 在文件清单处按 GBK 安全截断到 28,000 字节、发送前再限制在 32,000 字节；`[5]` 仍上传全部文件。
  - **M4 `[4]` 6 KB 上限**：系统信息合并报告恢复使用 `DSH98_TOOLBOX_REPORT_MAX`（6,144 字节）截断，不再使用 14,000 字节。
  - **建议项 BI_BITFIELDS**：`index.js` 的 `bmpToPng()` 增加 16/32-bit BI_BITFIELDS masks 解码（同时保留 8/16/24/32-bit BI_RGB），并新增 16-bit BI_BITFIELDS 像素级断言。
  - **复验**：`build.bat client` / `clienttest` **0 warnings / 0 errors**；`--mt-selftest` = `hooks=1 heap=0`；回归 **Phase 1/2/3/4 = 367/51/515/165（合计 1098 项）0 失败**（新增静态门禁断言与 `[6]` 18 文件附件裁剪回归）。

- **2026-12-15 v1.4.0 Milestone 2（交互式本地工具箱 + 硬件/蓝屏/空间诊断 + 最小化截图与多模态分析）已完成**：
  - **客户端工具箱**：主窗口新增原生「工具箱」按钮（`IDC_TOOLBOX`，与新建对话/历史归档同一行，640×480 可见）。点击只设 `g_toolbox_armed=1`、打印编号菜单并更新状态栏，**不发起任何网络请求**；`1`~`8` 在后台工作线程执行对应管线后自动复位，`0` 取消，其他文本自动复位并按普通聊天发送。隐藏敏感信息对工具箱日志/宿主机路径同样脱敏。
  - **只读诊断模块**：`[1]` 驱动检查用 `LoadLibraryA`/`GetProcAddress` 动态解析 `setupapi.dll`/`cfgmgr32.dll`（无静态导入），枚举异常 PnP 设备（名称、`VEN_xxxx&DEV_xxxx`、Code 10/12/28 等），Win9x 额外过滤 `BOOTLOG.TXT` LoadFail/InitFail 行；`[2]` NT5 过滤 System 事件日志 Error/EventID 1001/1003 及数据字并读取最新 Minidump 元信息，Win9x 扫描 FAULTLOG/BOOTLOG；`[3]` 只读统计 TEMP/Windows Temp/IE/用户缓存/回收站/`$NtUninstall*`/根目录 ≥10 MB 文件，**不执行删除**；`[4]` 合并完整 `sys.info` 与 `diag.snapshot`。`[1]`~`[4]` 采集结果（≤6 KB，系统信息可合并）自动构造提示词发往 `/chat`。
  - **outbox 推送**：启动时自动创建同级 `outbox\`；`[5]/[6]` 递归扫描（支持子目录、最多 64 个文件），通过新增 `client_upload_direct` 逐文件走 `POST /upload?name=<safe>&offset=&total=` 256 KB 分块、增量 SHA-256/CRC32、`.part` 原子改名，并回校验宿主机摘要；win9x ≤2 MiB、nt5 ≤25 MiB。`[5]` 仅上传不调用模型；`[6]` 上传后把宿主机 `pulls/` 路径列表、文件清单与摘要作为 `attachments` 发给 `/chat`。
  - **最小化截图**：`[7]/[8]` 与 `screen.capture` 任务共用流程：`ShowWindow(SW_MINIMIZE)` → Sleep 300 ms → 纯 GDI（`GetDC(NULL)`/`CreateCompatibleDC`/`CreateCompatibleBitmap`/`BitBlt`/`GetDIBits`）抓屏 → 写标准 `inbox\shot_YYYYMMDD_HHMMSS.bmp` → `SW_RESTORE` → 分块上传。Win9x 24-bit 超过 1.8 MiB 自动降 16-bit，仍超 2 MiB 降 8-bit（含调色板，必要时整数降采样）。`[7]` 不调用模型；`[8]` 携带 `screenshot=true` 与图像附件触发 `/chat`。
  - **能力与原生工具**：客户端能力集 9→**10**，正式注册 `screen.capture`（Win98/XP 均可用）；`security.py` 能力表同步；`client_run_task` 执行 `screen.capture`；原生插件新增 `retro_screenshot`（`SCREENSHOT_TOOL`）并注册，聊天桥对当前设备调用按死锁规则拒绝。
  - **受控附件与多模态**：`/chat` 新增 `attachments`（≤16）与 `screenshot`。daemon 只接受解析后位于 `<data_dir>/pulls/<device_id>/` 的普通文件，校验 tier 大小与 SHA-256，越界/跨设备/目录/缺失返回 400，摘要不符 409，`screenshot=true` 无图像 400；随后把规范化记录传给桥。`index.js` 再次校验路径/SHA-256：文本附件内嵌有界文本；BMP 经 `bmpToPng()` 转 RGB PNG，再以规范 base64 经 `ctx.attachments.admitPromptContent`/`saveImages` 生成 `{type:'image', attachment}` 多模态块注入 `ctx.llm.stream()`。**注**：当前 DSH 内容块契约是 `image`+`attachment`，裸 `image_url` 不是有效内容块，因此按运行时实际 API 实现，确保模型真正收到图像。
  - **测试**：`tests/test_phase1.py` 新增 Milestone 2 段（daemon attachments 路径/摘要/目录/跨设备/超大/无图拒绝、Node 调用 `resolvePullAttachmentPath`/`bmpToPng`/`buildPullAttachmentContent` 验证 PNG 签名、canonical base64、image block 与 SHA 复核）；`tests/test_phase3.py` 新增真实 Win32 GUI 工具箱回归（点击无 `/chat`、`1`~`8` 本地分支、`5/7` 仅上传、`6/8` 先上传后 `/chat`、BMP 头/尺寸/非零像素、最小化/恢复、`0` 取消、非数字回退、脱敏路径）以及客户端 `screen.capture` 任务端到端，并增加源码/PE 动态导入静态断言。
  - **验收**：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**；`--mt-selftest` = `hooks=1 heap=0`；回归 **Phase 1/2/3/4 = 367/51/515/165（合计 1098 项）0 失败**。
  - **本阶段未生成 `release/` 发行包、未做 Win98/XP 实机复测**；等待独立审查与实机验收。

- **2026-12-15 v1.4.0 Milestone 1（断点续传 + 受控文件回传 + 精度修复）已完成**：
  - **版本同步**：根 `package.json`、`dsh98_native_plugin/package.json`、`DAEMON_VERSION`、
    `DSH98_CLIENT_VERSION`、`client/dsh98.rc`（1.4.0.0）统一为 **1.4.0**。
  - **断点续传**：客户端 `file.download` 发现 `inbox\<name>.part` 时按 8,192 字节流式读取
    已有字节并计算前缀 CRC32/SHA-256，首包请求携带 `/dl?...&resume_offset=<bytes>&resume_crc32=<hex>`
    并以 `OPEN_ALWAYS` + `SetFilePointer(FILE_END)` 语义追加（`fopen("ab")` 写入）；
    daemon 校验源文件前缀 CRC32，一致返回 HTTP **206** + `X-Resume-Accepted: 1` +
    `X-Resume-Offset`，不一致/偏移非法返回 **409 RESUME_CONFLICT**，客户端自动截断
    `.part` 从 0 重下。网络中断时保留 `.part` 供下次续传。
  - **受控文件回传**：客户端能力集 **8 → 9**，启用 `fs.pull`（仍不启用 `fs.push`，
    无自由任意路径上传）。daemon 新增设备鉴权路由
    `POST /upload?task_id=<id>&offset=<n>&total=<size>`（HTTP/1.0、显式 `Content-Length`，
    单块 ≤256 KB），流式写入
    `<data_dir>/pulls/<device_id>/<task_id>_<safe_name>.part`，整文件
    `X-Content-SHA256`/`X-Content-CRC32`（及任务可选声明摘要）校验通过后原子
    `os.replace` 到 `<task_id>_<safe_name>`；失败清理 `.part` 并返回 409/413。
    源路径仅允许设备 `share\` 或 `inbox\` 沙箱内文件，复用路径穿越/绝对路径/ADS/
    保留名校验；大小按设备 `os_tier` 限制（win9x ≤2 MiB、nt5 ≤25 MiB，超时 180 s）。
  - **客户端执行 `fs.pull`**：8,192 字节流式读取本地目标文件，按 256 KB 分批上传，
    顶部状态栏显示 `正在发送: name (x/y MB - n%)`；结果回传 path/size/sha256/crc32。
  - **原生插件**：`retro_pull_file(device_id, remote_path, local_dest=None, timeout=180)`
    已注册并加入聊天桥（当前聊天设备调用会提示死锁拒绝）；默认落盘
    `<data_dir>/pulls/`，`local_dest` 校验不得落入系统敏感目录后以临时文件 +
    `fsync` + rename 原子写入，返回本地路径、字节数与 SHA-256 `verified` 结果。
  - **精度与体验**：`bytes_to_mb` 改为无 32 位溢出的四舍五入
    （535,719,936 → **511 MB**，新增 harness `--mb-selftest` 对拍）；任务列表支持
    `LBN_DBLCLK` 弹窗查看完整任务详情（任务 ID、能力类型、完整文件名、字节数、
    SHA-256/CRC32、校验/错误，脱敏模式同样过滤）。
  - **新增测试**：`tests/test_phase1.py` 新增 v1.4.0 段（`/dl` 续传 206/409、`POST /upload`
    分块、SHA-256 校验、win9x 2 MiB / nt5 25 MiB 超限、`fs.pull` 路径穿越/沙箱拒绝）；
    `tests/test_phase3.py` 新增 `.part` 续传与损坏 `.part` 自动重下端到端、`fs.pull`
    端到端回传、`bytes_to_mb` 四舍五入自检、9 项能力与源码级断言。
  - **验收**：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**；
    `--mt-selftest` 输出 `hooks=1 heap=0`；`--mb-selftest` 输出
    `bytes=535719936 mb=511 expected=511 ok=1`；回归
    **Phase 1/2/3/4 = 329/51/447/165（合计 992 项）0 失败**。
  - **本阶段未生成 `release/` 发行包、未做 Win98/XP 实机复测**；等待独立审查与实机验收。

- **2026-12-15 v1.4.0 Milestone 1 独立审计 REJECT 修复（1 Blocker + 3 Major）**：
  - **Blocker `local_dest` 安全边界**：`dsh98_native_plugin/index.js` 新增
    `validateLocalDest()` 与 `canonicalizeLocalPath()`，用规范化大小写路径 +
    `fs.realpathSync`（逐级解析已存在祖先）比对并与 `DATA_DIR`、`REPO_ROOT`、
    DSH 安装/配置目录（`~/.dsh`、`DSH_HOME`、`%LOCALAPPDATA%` / `%APPDATA%`
    下 DSH 目录）、系统敏感目录为隔离黑名单；额外按 basename 拒绝
    `ipc.secret`、`security.json`、`dsh_bridge.json`，并在执行任务前 fail-fast
    校验。`tests/test_phase1.py` 新增 Node 行为测试覆盖 DATA_DIR、仓库/插件源码、
    大小写别名、junction 符号链接、三个敏感文件及普通安全路径放行。
  - **Major 任务列表双击不可达**：`client/main.c` 的任务 LISTBOX 创建样式补上
    `LBS_NOTIFY`（与归档列表一致）；`tests/test_phase3.py` 新增真实 Win32 窗口
    回归：校验 `GWL_STYLE & LBS_NOTIFY`，向已完成任务行发送真实
    `WM_LBUTTONDBLCLK`，断言 `任务详情` MessageBox 真实弹出并包含任务 ID、
    能力类型、完整文件名、字节数、SHA-256/CRC32，随后关闭并确认进程存活。
  - **Major 409 续传重启清理 UB**：`client_download_file` 重启分支在 `fclose`
    后显式 `out = NULL`，`fopen(part, "wb")` 失败跳转统一 `cleanup`，收尾与
    `cleanup` 均严格 `if (out != NULL)` 后才 `fflush`/`fclose`。同时：任务声明
    `sha256` 时若续传响应缺少 `X-Content-SHA256` 也拒绝追加并从 0 重下；
    客户端与宿主保留名列表补充 `CONIN$` / `CONOUT$`。
  - **Major 206 分块协议口径**：在 `AGENTS.MD` 与 `HANDOFF.md` 顶部明确记录
    `/dl` 的 256 KB 分块：请求带 `offset`/`len`（客户端 `len=262144`，末块取剩余）；
    成功响应（普通分块 `200`、续传确认后 `206`）满足
    `Content-Length = X-Chunk-Length = min(262144, total - offset)`，
    `X-Chunk-Offset` 等于请求偏移，`X-Chunk-CRC32` 为响应正文切片 CRC32；
    整文件 `X-Content-SHA256`/`X-Content-CRC32`/`X-Content-Size` 始终同时携带；
    仅当 `resume_offset`/`resume_crc32` 前缀匹配时返回 `206 Partial Content` +
    `X-Resume-Accepted: 1` + `X-Resume-Offset`，不匹配/偏移非法返回
    `409 RESUME_CONFLICT`；任务声明 `sha256` 时续传响应缺 `X-Content-SHA256`
    也视为不可确认并从 0 重下。
  - **复验**：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**；
    `--mt-selftest` = `hooks=1 heap=0`；回归
    **Phase 1/2/3/4 = 329/51/447/165（合计 992 项）0 失败**。

- **2026-12-15 v1.4.0 复审残余 Blocker 修复（UNC / 设备命名空间绕过）**：
  - `dsh98_native_plugin/index.js` 的 `validateLocalDest()` 在入口对**原始输入**与
    `path.resolve()` 结果同时做前置硬拦截：规范化斜杠后以 `\\` / `//` 开头的所有
    UNC 路径（`\\server\share`、`//server/share`）及设备命名空间
    （`\\?\`、`\\.\`、`//?/`、`//./`）一律拒绝；Windows 下还要求最终路径必须是
    本地标准盘符路径（`^[A-Za-z]:\`）。
  - `canonicalizeLocalPath()` 移除硬编码 64 层祖先回溯上限，改为按根路径终止条件
    逐级 `path.dirname` 循环，任意深度未创建子目录均可回溯到真实已存在祖先后再
    `fs.realpathSync` 解析 Junction/符号链接。
  - `tests/test_phase1.py` 新增行为断言：4 条指定 UNC/设备命名空间路径全部拒绝；
    显式覆盖 `DSH_HOME`、`~/.dsh`、`%LOCALAPPDATA%\DSH98` 与
    `%LOCALAPPDATA%\DeepSeek Harness`；Junction 测试若 `symlinkSync` 失败则回退
    `cmd /c mklink /J`，若仍创建失败则 `junctionCreated=false` 明确失败，禁止静默
    假通过（本次真实创建并验证拦截通过）。
  - **复验**：`node --check dsh98_native_plugin/index.js` 通过；
    **Phase 1/2/3/4 = 329/51/447/165（合计 992 项）0 失败**；C89 客户端未改动
    （前次 `build.bat client` / `clienttest` 0 warnings / 0 errors、`--mt-selftest`
    `hooks=1 heap=0` 结论保持）。

- Phase 0 已通过。
- Phase 1 已通过（112 项自动化检查）。
- Phase 2 已通过（51 项自动化检查）。
- Phase 3 **Step 3.1** 已通过，并在真实 **Windows 98 SE 4.10.2222** 虚拟机中实机验证 **0 失败**。
- Phase 3 **Step 3.2** 已通过：`client/main.c`（GBK/C89）+ `client/dsh98.rc` + `client/dsh98.exe` 完成，**214 项自动化检查 0 失败**（含真实 GUI 窗口创建/关闭冒烟、UDP 发现回填界面、协议端到端、数据精度、v1.0.1 长文本与 v1.1.0 落盘/分页断言）。
- Phase 4（Tkinter 纯视图）已通过：`dsh98_plugin/plugin_gui.py`，**75 项自动化检查 0 失败**（含真实 Tk 窗口、daemon/MCP 存活验证）。
- **原生插件化交付已完成并通过结项验收**：`dsh98_native_plugin/` 安装到本机 Desktop profile（`application: applied`），三个原生工具在本会话直接可用；真实 Win98 设备（`4.10.2222` / Build 2222 / 535,719,936 字节内存 / inbox SHA-256+CRC32）实测通过；`POST /chat` 走 DSH 桌面账号模型（`deepseek-account` / `deepseek-flash`），**不再需要 `DEEPSEEK_API_KEY`**。Phase 5 的 headless 方案已被原生桥取代。
- 完整验收细节：[ACCEPTANCE_PLUGIN_FINAL.md](ACCEPTANCE_PLUGIN_FINAL.md)、[ACCEPTANCE_PHASE3_4.md](ACCEPTANCE_PHASE3_4.md)。
- **2026-12-12 v1.3.0 单二进制自适应 / 25 MiB 传输 / 只读排障（Maker 交付 → 独立复审 PASS → 已发版）**：
  - `client/main.c`（GBK/C89）新增 `detect_runtime_os()`：`GetVersion()` 非 9x 且 NT
    主版本 `>=5` → `g_is_nt_2k_plus=1` / `os_tier="nt5"`，否则 `"win9x"`（Win98 SE/Me
    严格走原保底分支）。启动日志、`/pair`、`/register`、`sys.info`、`diag.snapshot`
    均上报 `os_tier` 与运行模式（`Win98/9x 保底模式` / `Win2K/XP 增强模式`）。
  - nt5 自适应：回复预览/落盘 3,000→16,000 字节；`EM_SETLIMITTEXT`
    `0xFFFF`→`0x100000`；任务历史列表 100→200。Win98 保持 3,000 / 64 KB / 100。
  - `file.download` 改为**流式接收**：固定 8,192 字节 `recv()` + 增量 CRC32/SHA-256
    直写 `inbox\*.part`，不再按 `Content-Length` 一次性 `malloc`；大文件按 256 KB
    `/dl?offset=...&len=262144`（或 `?task_id=...`）分块拉取，校验
    `X-Chunk-CRC32`/`X-Content-SIZE`/整文件摘要后 `MoveFileA` 原子改名；顶部状态栏
    实时显示 `正在接收: name (4.2/18.0 MB - 23%)`。任务终态后立即刷新
    `(待处理任务 X)`，不等待下一次 `/poll`。
  - `security.py`/`daemon.py`/`index.js`：设备显式 `os_tier=="nt5"` 时单文件上限
    25 MiB（26,214,400 字节）、下载/轮询超时 180 s；win9x 或未上报严格 2 MiB。
    `/dl` 支持 `offset`/`len`/`task_id` 并返回 `X-Chunk-CRC32` 等头（HTTP/1.0）；
    `/ipc/share` 按设备 tier 放宽；新增 `/ipc/zipdir`，文件夹推送由 daemon 用
    `zipfile(ZIP_DEFLATED)` 透明打包为 `.zip`；注入模型的设备上下文提示词动态
    携带实际 2 MiB / 25 MiB 上限。
  - 客户端能力集 **6 → 8**：新增只读 `proc.list`（ToolHelp32 + 主窗口标题，≤4 KB）
    与 `diag.logs`（NT5 事件日志/网络配置，Win9x `BOOTLOG.TXT`/`FAULTLOG.TXT` + 仅本机 IP（不调用 ipconfig），
    ≤6 KB）。事件日志 API 通过 `GetModuleHandleA`+`GetProcAddress` 动态解析，
    **不静态导入**，避免 Win98 `advapi32.dll` 缺导出导致单二进制无法加载；全程
    不弹控制台黑框、不执行自由 shell。
  - 原生工具新增 `retro_processes`、`retro_diagnose`、`retro_session_context`；
    `SessionStore` 保存每轮工具参数/结果摘要（单条 ≤300 字符），历史上下文附带
    `[工具记录]`，系统提示词强制文件工具后总结文件名/用途且禁止空回复；
    `plugin_gui.py` 新增「复制诊断提示词」按钮（纯视图，仅 IPC 数据）。
  - 版本统一 **1.3.0**（根/兼容 manifest、`DAEMON_VERSION`、客户端、
    `dsh98.rc` 1.3.0.0）。
  - 自检：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**；
    `--mt-selftest` 输出 `hooks=1 heap=0`；回归 **Phase 1/2/3/4 = 286/51/412/165
    （合计 914 项）0 失败**；测试套件含真实 900 KiB（4×256 KB 分块）下载断言，
    另以 3 MiB/13 分块手工验证逐字节一致（SHA-256 校验通过）。
  - **本阶段只实现代码与基础单测，未生成 `release/` 发行包**；等待独立审查官
    与虚拟机压测 Agent 做真机极端压测与 `git diff` 审计。
  - **结论（2026-12-12 复审后）**：首版被独立审计 **REJECT**（B1-B3 + M1-M7），
    修复后复审 **PASS**，Win98 SE + Windows XP SP3 双真机全项通过，
    `v1.3.0` 发行资产已生成，详见本文件第 0 节第 10 条与
    [RELEASE_READINESS.md](RELEASE_READINESS.md)。
- **2026-12-12 v1.3.0 审查打回修复（B1-B3 / M1-M7，已完成）**：
  - **B1**：`dl_stream_request` 修复首包 header+body 合包误判。`headers` 扩到
    `DSH98_DOWNLOAD_BUF`，找到 `\r\n\r\n` 后把头部缓冲内 body 段与本次 `recv()`
    剩余字节一并经 `dl_consume_body()` 写入 `.part` 并更新 CRC32/SHA-256；
    解析头部时临时截断边界，避免 body 被当成 header。`test_phase3.py` 新增真实
    网络 900 KiB（4×256 KB 分块）端到端下载断言。
  - **B2**：`run_comspec_command` 使用 `creation_flags = runtime_is_nt5() ?
    CREATE_NO_WINDOW : 0`（保留 `STARTF_USESHOWWINDOW + SW_HIDE`）；`diag.logs`
    的 win9x 分支彻底移除 `ipconfig`，仅 `gethostbyname` + `BOOTLOG.TXT`/
    `FAULTLOG.TXT`，避免 `WINOA386.MOD` DOS 窗口；`index.js` 描述同步。
  - **B3**：`diag_read_nt5_events` 增加 64 次 `ReadEventLogA` / 8,000 ms 双硬上限，
    内外层均检查；字符串读取以 `record->Length`/`StringOffset` 为边界。
  - **M1**：进度百分比改为 KB 先除后乘（`written_kb * 100 / total_kb`），22–25 MiB
    不再溢出。
  - **M2**：`/ipc/tasks` 的 `file.download` 以 `share\` 实际字节数覆盖/补全
    `payload.size` 后再按 tier 校验。
  - **M3**：GUI 未上报 `os_tier` 时默认 win9x（不再用 generation=winxp 推断）。
  - **M4/M5**：`proc.list` 对 Win9x 完整路径取 basename、GBK 双字节安全截断、
    PID 用 `%ld`；`truncated`/`bytes` 在闭合 JSON 前定稿（`diag.logs` 同步）。
  - **M6/M7**：`downloadBuffer` 超时按 tier（30 s / 180 s）；`/ipc/zipdir` 按
    `device_id` 限制；新增 `/ipc/share/delete` 并在超限/入队失败时清理 `.zip`；
    事件日志字符串越界读已加边界。
  - 重编译 0 warnings / 0 errors，`--mt-selftest` 仍 `hooks=1 heap=0`；
    回归 **Phase 1/2/3/4 = 286/51/412/165（合计 914 项）0 失败**。
- **2026-12-09 实机体验修复（已构建/已验证）**：
  - `client/main.c` 的“运行日志”从 LISTBOX 改为只读多行 EDIT，样式严格为
    `WS_CHILD | WS_VISIBLE | WS_BORDER | WS_VSCROLL | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL`
    （无 `ES_AUTOHSCROLL`/`WS_HSCROLL`），长段落按窗口宽度折行；
    `EM_SETLIMITTEXT(0xFFFF)` 解除 32 KB 默认上限。`build.bat client` 仍为
    **0 warnings / 0 errors**，`client/dsh98.exe` 已重新生成。
  - `/chat` 原生桥升级为**工具调用**：daemon 把当前 `device_id` 传给桥；桥注入
    “已配对 Win98/XP 设备”系统提示，并通过 `ctx.llm.stream({ tools })` 挂载
    `retro_status` / `retro_exec` / `retro_push_file`，另加桥内私有
    `retro_download_to_device`（公开 http(s) → 台式机临时目录 ≤2 MiB →
    `retro_push_file` → 设备 `inbox\`），最多 4 轮工具循环。
  - **聊天死锁修复（2026-12-09）**：Win98 客户端 `/chat` 是同步阻塞的，模型调用
    `retro_exec(sys.info)` 时设备正等回复、无法 `/poll`，任务最终超时取消（daemon
    日志可见 `CANCELLED`），所以“查看系统信息”一直没结果。现在：
    - 客户端 `/chat` 负载附带 `device_snapshot`（`sys.info` 即时快照）；
    - daemon 转发快照，桥直接用快照回答系统信息；
    - 设备等待回复期间，同设备 `retro_exec` 直接拒绝（用快照/`retro_status` 回答）；
    - 同设备 `retro_push_file` / `retro_download_to_device` 改为 **queue-only**，
      返回 `queued=true`，任务在回复后由设备执行。
    - 实测：带快照回答 3.6 s；旧客户端无快照 3.7 s 降级回复；同设备排队推送
      3.9 s 返回 `queued`，随后任务 `COMPLETED`。
  - 回归：Phase 1/2/3/4 = **112/51/167/75，0 失败**；另用离线桥测试验证
    工具循环与 SSRF 拦截，用真实 Win32 窗口验证日志控件折行与 daemon→桥
    `device_id` 透传。
  - **侧边栏入口修复（2026-12-09）**：冷启动时 Host 插件可能早于 `webServer`
    服务激活，旧代码 `ctx.get('webServer')` 返回空后永久跳过路由注册，导致
    点击左侧栏 DSH-98 时 `/dsh98/open-gui` 落到 SPA fallback（GET 404 /
    POST 405）。现改为 `ctx.inject(['webServer'], ...)` 等待服务再注册
    `/dsh98/open-gui` 与 `/dsh98/status`；已通过 `plugin_manager` 重载插件验证
    两个路由均返回 200，管理窗口可打开，真实模型经桥调用 `retro_status` 成功。
  - **管理窗口可见性修复（2026-12-09）**：`plugin_gui.py` 新增按 data-dir 的
    单实例互斥；重复点击只聚焦/还原已打开窗口，不再堆叠多个进程。新窗口
    `deiconify + lift + focus_force`，并短暂置顶 350 ms，避免开在 Electron
    主窗口后面。已验证：首次打开窗口为前台；再次点击进程数不增加，最小化窗口
    会被恢复并聚焦。
  - **v1.0.0 发行整理（2026-12-09）**：根 `package.json` + `cordis.patch.yml` +
    MIT `LICENSE` + `.gitignore` + 中英双语 `README.md` + `RELEASE_READINESS.md`；
    `release/dsh98-client-win98-xp-v1.0.0.zip` 与
    `release/dsh98-bridge-plugin-v1.0.0.zip` 已生成并校验；隐私扫描无本机用户
    路径、私网 IP、设备 ID 或密钥。Phase 1/2/3/4 全绿（112/51/167/75）。
    本机当前会话为兼容 Junction（DSH 缓存旧 packageDir），重启 DSH 后按
    README 安装仓库根目录即可切换到根 manifest。
  - **v1.0.1 客户端显示修复（2026-12-10）**：`client/main.c` 新增
    `state_log_text(prefix, text)` 长文本日志路径，`DSH：` 回复与 `我：` 发言
    不再经过 1024/512 字节定长缓冲，而是按 GBK 双字节边界（0x81–0xFE 前导字节
    回退）切成 ≤480 字节的段写入日志环形区；段之间不插入换行，界面仍是连续
    段落。聊天输入上限由 1024 提升到 4096 字节（EDIT 限制 + 读取缓冲）；
    `WM_GETMINMAXINFO` 与初始窗口尺寸改为读取 `SPI_GETWORKAREA`，640×480 等
    低分辨率下自动收紧最小尺寸、压缩任务/日志区，保证底部输入行可见。
    版本号升至 **1.0.1**（根/兼容 manifest、`DAEMON_VERSION`、客户端常量）。
    `tests/test_phase3.py` 新增超长 GBK 回复（>1500 字节）完整显示与输入
    1200 字节不截断的真实窗口断言。回归：Phase 1/2/3/4 = **112/51/186/75，
    0 失败**；`build.bat client` 与 `clienttest` 均 0 warnings / 0 errors。
  - **v1.1.0 无上限长文本 + 分页阅读（2026-12-10）**：桥接模型 `maxTokens`
    1200→4096，系统提示增加纯文本终端排版引导；daemon `MAX_CHAT_CHARS`
    4000→32768、`chat_timeout` 90→110s；客户端聊天输入 4096→32768 字节。
    回复保留换行并统一归一化为 CRLF（孤立 `\n`/`\r` 均转 `\r\n`），
    `gbk_chunk_length()` 同时保护 GBK 双字节与 `\r\n` 对；>3,000 字节回复
    按 8 KB 分块写入 `inbox\chat_YYYYMMDD_HHMMSS.txt`（`.part`+`MoveFileA`），
    主日志仅显示 3,000 字节预览与文件名提示，批量追加用 `WM_SETREDRAW`
    包裹；新增“查看全文”按钮与 1.6 万字节/页的只读阅读窗口（上一页/下一页/
    打开文件）。版本升 **1.1.0**（manifest/`DAEMON_VERSION`/客户端/rc
    1.1.0.0）。Phase 3 新增 28 项断言（段落 CRLF、落盘完整性、分页边界），
    回归 **112/51/214/75，0 失败**。
    **部署**：把 v1.1.0 的 `dsh98.exe` 覆盖到设备（保留 `dsh98_client.ini` 与
    `inbox\`）；重启 daemon 使 `MAX_CHAT_CHARS=32768` / `chat_timeout=110s` 生效；
    重载插件或重启 DSH 使 `maxTokens=4096` 与纯文本排版提示生效。
  - **v1.2.0 多轮会话 + 对话工作区（2026-12-11）**：
    - daemon 成为唯一会话状态源：`<data_dir>/sessions/index.json`（设备 →
      活跃会话 + 会话元数据）与 `<session_id>.json`（user/assistant 纯文本 +
      工具名摘要），原子写入；`session_id` 严格匹配
      `^sess-[A-Za-z0-9_-]{4,48}$`，所有设备/IPC 路由先校验格式与归属。
    - `POST /chat` 首次自动建会话（标题取首句前 24 字符），后续读取最近
      **10 轮 / 20 条 / ≤16,000 字符** 的 `history` 传给原生桥；仅最新请求
      携带 `device_snapshot`，历史轮次不含快照。回复后原子写入本轮 user +
      assistant + 工具摘要，响应新增 `session_id`/`title`/`turn_count`。
    - 设备侧新增 GBK HTTP：`POST /chat/new`、`GET /chat/sessions`、
      `POST /chat/sessions/<id>/activate`、`GET /chat/sessions/<id>`
      （完整拼装文本，GBK + CRLF，按 GBK 双字节/CRLF 安全分段）。
    - Loopback IPC 新增 UTF-8：`GET/POST /ipc/sessions`、
      `GET/PATCH/DELETE /ipc/sessions/<id>`；`/ipc/status` 增加会话计数。
    - `dsh98_native_plugin/index.js`：桥接受 `history` 并映射为历史消息，
      返回 `tools` 摘要；`/dsh98 new [device_id]` 与
      `/dsh98 sessions [device_id]` 可用；桥请求上限提升到 256 KB。
    - `plugin_gui.py`：顶层双标签「设备与任务」+「对话工作区」；工作区有设备
      筛选、新建对话、刷新、会话列表（`[活跃]`/标题/轮数/更新时间）、
      设为活跃/重命名/删除归档、只读多轮阅读（用户/模型/时间戳/工具记录）、
      「导出为 Markdown」（`filedialog.asksaveasfilename`）；所有数据仅经
      `DaemonManager.ipc_request` 的 `/ipc/sessions*` 与 `/ipc/devices`，
      不读 `sessions/` 文件、不调用 `manager.stop`。`--selftest` 新增
      `sessions` / `sessions-new` 动作。
    - `client/main.c`（GBK/C89）：底部新增「新建对话」(1020) 与
      「历史归档」(1021) 两行布局，640×480 下输入行完整可见；新建对话在
      工作线程 `POST /chat/new`，清空日志/内存缓冲、重置
      `inbox\session_<id>.txt` 并打印 `--- 已开启新对话 (<id>) ---`；
      历史归档为原生 Win32 模态 LISTBOX 对话框（查看归档/切换继续/关闭），
      查看归档把 GBK 文本经 `.part`+`MoveFileA` 落盘为
      `inbox\archive_<id>.txt` 并复用 16 KB 分页阅读器；每条回复（含
      `/poll` 的 chat 任务）追加到 `inbox\session_<id>.txt`，「查看全文」
      优先打开整场会话记录；`session_id` 持久化到 `dsh98_client.ini`。
    - **「隐藏敏感信息」演示/脱敏模式（2026-12-11）**：
      - `plugin_gui.py` 顶部工具栏新增全局复选框；统一 `redact()` 对
        非豁免 IPv4（仅保留 `127.0.0.1`/`0.0.0.0`/`255.255.255.255`）、
        `dev-*`、已知设备名、6 位配对码、已知凭据或敏感键名后的 64 hex、
        `C:\Users\<name>\` 路径脱敏，覆盖设备/任务表、状态与错误、配对码、
        任务详情、工作区下拉/会话标题/只读对话与导出的 `.md`；`--selftest`
        支持 `--hide-sensitive` 与 `--markdown-out`。普通 `sha256=` 校验值
        不脱敏，函数满足幂等性。
      - `client/main.c` 新增 `IDC_HIDE`(1022)「隐藏敏感信息」复选框与
        `hide_sensitive=0|1` 持久化；开启时服务器框显示 `[IP已隐藏]` 且
        只读、配对码 `ES_PASSWORD` 掩码、状态/日志/任务列表/归档列表全部
        脱敏，`redact_sensitive_text()` 按当前 host/device_id/device_name、
        非豁免 IPv4、已知/敏感键后 64 hex、6 位码、用户路径过滤；分页阅读器
        维护 raw `data` 与脱敏 `display` 双缓冲，切换时立即重建，磁盘原文不变。
      - **边界收口**：会话 history 按完整 `(user, assistant)` 问答对滑动裁切，
        始终以 user 开头且角色严格交替；`read_json` 对非法 UTF-8/JSON 安全
        降级，损坏的 active 会话在下次 `/chat` 自动重建，删除 active 会话后
        同样自动新建且不联动删除客户端 `inbox\archive_*.txt`；会话标题先折叠
        连续空白再截取前 24 字符；`SessionStore` 的读写/索引切换统一由
        `threading.RLock` 保护（并发回归覆盖）。
    - 版本统一升 **1.2.0**（根/兼容 manifest、`DAEMON_VERSION`、客户端常量、
      rc 1.2.0.0）。回归：Phase 1/2/3/4 = **241/51/317/161，0 失败**；
      `build.bat client` / `clienttest` 均 0 warnings / 0 errors。
    - **部署**：用新 `dsh98.exe` 覆盖设备（保留 ini 与 `inbox\`）；重启
      daemon 使会话引擎生效；重载插件或重启 DSH 使 `index.js` 的 history/
      `/dsh98 new|sessions` 生效。
  - **v1.2.1 客户端崩溃修复（2026-12-11，0xc0000005 / 0x0040df55）**：
    - **实机现场**：Windows XP SP3 中文版 2 GB 内存，v1.2.0 `dsh98.exe`
      在「隐藏敏感信息」开启、连续两个 `file.download` 全部完成
      （`DELIVERED`/`完成`、状态栏 `待处理任务 0`）后最小化窗口，数分钟后
      以 `0xc0000005` @ `0x00400000+0x0000df55` 崩溃。
    - **反查**：用 Open Watcom `wlink op map=build\dsh98.map` 重新链接当前
      源码（未改动前的 `client/main.c`），map 显示 `__MemFree` 起始
      `0x0040df20`、`__nmemneed_` 起始 `0x0040e060`，所以
      `0x0040df55 = __MemFree + 0x35`。反汇编该地址（与发行 exe 逐字节一致）
      为 `mov [edx+8],eax`：正向合并空闲块后摘链
      `next->prev = prev`，`edx` 已被垃圾值覆盖。即 **CRT 近堆的空闲链表
      元数据被破坏**，`free()` 走到坏链上写入越界。
    - **根因**：客户端用 `CreateThread` 起网络工作线程，但 **从未启用
      Watcom 多线程运行库初始化**。`clib3r.lib` 的 `mainwnt.c` 把
      `__AccessNHeap` / `__ReleaseNHeap`（以及 stdio/TDList 锁）初始化为
      `__NullAccHeapRtn_`（裸 `ret`），只有 `imthread.obj` 的 XI 启动记录
      （`__NTThreadInit_` → `__InitMultipleThread_`）才会换成真正的
      临界区函数。发行 v1.2.0 exe 中这两个指针同为 `0x0040db00`（`c3` = ret），
      因此 UI 线程（v1.2.0 每 350 ms 一次的脱敏缓冲区分配、脱敏模式整段日志
      重建）与工作线程（每次 `/poll` 的 JSON/HTTP 缓冲）并发 `malloc/free`
      时无锁竞争，空闲链表偶发损坏；下一次 `free()` 就崩在 `__MemFree`。
      v1.0.0–v1.1.0 的 UI 线程基本不分配堆，所以该竞态此前几乎不暴露。
    - **修复（`client/main.c`，GBK/C89）**：
      - 新增 `extern unsigned char _imthread;` 与
        `static const void *volatile g_crt_mt_startup;`，在 `state_init()`
        里写 `g_crt_mt_startup = (const void *)&_imthread;`。取该符号地址会
        强制链接器从 `clib3r.lib` 拉入 `imthread.obj`，其 XI 启动记录由
        `__WinMain` 的 `__InitRtns()` 调用，从而在创建任何线程之前安装
        堆/stdio/TDList 信号量。**不需要也不能用 `-bm` 单独达成**：本机
        Open Watcom v2 的 `-bm` 不会自动引用 `__imthread`（已实测 map 无
        `__InitMultipleThread_`），必须显式引用。
      - `WM_SIZE` 对 `SIZE_MINIMIZED` 直接返回（主窗口与分页阅读器各一处），
        不再把 0×0 客户区代入布局计算（`gui_layout`/`viewer_layout` 的
        `width/height` 门限保留为第二道防线）。
      - 客户端版本升 **1.2.1**（`DSH98_CLIENT_VERSION`、`dsh98.rc`
        1.2.1.0）；**发版时已把 daemon 与插件一并统一为 1.2.1**（根/兼容
        manifest、`DAEMON_VERSION`），四端版本号完全一致。
    - **回归**：`build\dsh98_clienttest.exe --mt-selftest` 输出
      `TESTMT hooks=1 heap=0 threads=4 rounds=6000 errors=0`（`hooks=1`
      表示 `__AccessNHeap != __ReleaseNHeap`，真锁已装；`heap=0` 为
      `_HEAPOK`）。`tests/test_phase3.py` 新增：MT 自检断言、源码级断言
      （`_imthread` 引用、`SIZE_MINIMIZED` 两处、`&thread_id`），以及真实
      GUI 场景回归——隐藏敏感信息开启 + 两个 `file.download`（96 KiB /
      160 KiB，SHA-256/CRC32 校验）+ 6 轮 `ShowWindow(SW_MINIMIZE)` /
      `WM_SIZE(SIZE_MINIMIZED)` 与还原 + 每轮多次 `WM_TIMER` 刷新与后台
      `/poll`，最后断言进程存活、脱敏仍生效、任务列表仍有两行
      `file.download … 完成`、状态栏仍为 `待处理任务 0`，并在还原后继续
      完成一次 `/chat`。**真实 Windows XP SP3 实机**已按同一场景完成长时间
      并发下载与最小化后台静默运行验证（0 崩溃）。
    - **v1.2.1 正式发版（2026-12-11）**：
      - 构建：`build.bat client` / `clienttest` 均 **0 warnings / 0 errors**，
        `client\dsh98.exe` 110,080 字节（PE 资源 1.2.1.0），
        `TESTMT hooks=1 heap=0`。
      - 发行资产（`release/`，被 `.gitignore` 忽略，需手动上传）：
        - `dsh98-client-win98-xp-v1.2.1.zip`（65,527 字节，SHA-256
          `dc2eb791…244588ea`）：`dsh98.exe` + GBK/CRLF
          `使用说明_Win98_XP.txt`（3,004 字节，已更新 v1.2.1 修复说明）+
          `LICENSE`；
        - `dsh98-bridge-plugin-v1.2.1.zip`（1,534,462 字节，SHA-256
          `f5066768…76779f5d`）：根 manifest/patch/README/LICENSE、5 张 Win98
          演示截图、Host/Client JS、locales、icon、detail、Python
          daemon/GUI 源码；严格排除二进制、构建目录、测试桩与嵌套兼容
          manifest；
        - `release/SHA256SUMS.txt`：两个 zip 与 `client/dsh98.exe`
          （`1e129b4f…d1e2c8ad`）的 SHA-256。
      - 已删除被替换的 `v1.2.0` 崩溃版本 zip，避免误传；旧 v1.0.x/v1.1.0
        资产仅作历史保留。
      - 隐私预扫描：无本机路径、无私网 IP（测试桩改用 `203.0.113.x` 文档
        地址）、无 Token/API Key、无真实设备 ID；清理了 `clib3r.lst`、
        `__pycache__` 与临时脚本。
      - 回归：Phase 1/2/3/4 = **241/51/373/161，0 失败**（共 826 项）。
      - 详见 [RELEASE_READINESS.md](RELEASE_READINESS.md)。

---

## 1. 已完成阶段与验证状态

### Phase 0：环境与资产

- Open Watcom v2 便携环境已解压到 `tools/watcom`；`build.bat` 仅使用局部环境变量，不修改全局环境。
- `build.bat` 已支持：
  - 默认/selftest：控制台 + GUI 探针编译；
  - `verify`：编译 `build/verify_win98.exe`；
  - 未来 `client`：编译 `client/main.c`。
- 本机 DSH 非交互方式已探明并封装到 `dsh98_plugin/core/dsh_adapter.py`。
- `assets/dsh98.ico` 已生成：32×32 + 16×16 双帧，Win98 未压缩 DIB（BITMAPINFOHEADER + XOR + AND mask，32bpp BI_RGB）。
- Phase 0 结论：通过。

### Phase 1：daemon / security / manager

- `daemon_manager.py`：单例、自动拉起、`GET /health`、本地 127.0.0.1 `IPC_SECRET`、优雅关闭。
- `security.py`：
  - 6 位一次性配对码，600 秒有效；
  - 每 IP 每分钟最多 5 次失败尝试；
  - 32 字节（256-bit）device_token；
  - 服务端只持久化 SHA-256(token)，不存明文；
  - 撤销、重配、审计日志无明文 token；
  - Win98/WinXP 分代际结构化能力表；
  - 路径穿越 / 敏感目录 / 保留名 / ADS 拦截。
- `daemon.py`：
  - 多设备注册表、完整任务状态机、断网补传与幂等去重；
  - HTTP/1.0 网关，`Content-Length` + `Connection: close`，禁用 chunked；
  - Win98 客户端文本统一 GBK（`.encode("gbk", errors="replace")`）；
  - UDP 0.0.0.0:8081 自动发现；
  - `/dl` 文件下发，SHA-256/CRC32 校验。
- 测试：`python tests/test_phase1.py` → **112 项检查，0 失败**。
- Phase 1 结论：通过。

### Phase 2：MCP stdio 适配器

- `dsh98_plugin/mcp_server.py`：无状态 JSON-RPC 2.0 MCP stdio 适配器；日志仅 stderr，stdout 仅 JSON-RPC。
- 三个工具：
  - `retro_status`
  - `retro_exec`
  - `retro_push_file`
- 工具与设备/任务操作全部通过 `DaemonManager` 的 loopback IPC（`IPC_SECRET`），不直接读取状态文件、不维护设备状态。
- 已生成：
  - `docs/legacy_mcp/dsh_mcp_config.json`（标准 `mcpServers` 示例）；
  - `docs/legacy_mcp/dsh98_mcp_bundle/package.json` 与 `cordis.patch.yml`（DSH 原生配置型 bundle，`@deepseek-ai/dsh-mcp-client`，stdio）。
- 测试：`python tests/test_phase2.py` → **51 项检查，0 失败**。
- Phase 2 结论：通过。
- 本机 DSH profile **未修改**，bundle **未安装**。

### Phase 3 Step 3.1：Win98 实机兼容性前置验证

- `tests/verify_win98.c` 已按 **ANSI C89 + GBK** 编写，编译 **0 warnings / 0 errors**。
- `build/verify_win98.exe` 已生成：32 位 PE，`machine=0x014c`，`subsystem=3`（Console），链接 `wsock32.lib`、`user32.lib`、`kernel32.lib`。
- 目标宏：`_WIN32_WINDOWS=0x0410`。
- 验证内容：
  1. `GetACP()` / `GetOEMCP()` 936 与中文显示；
  2. `GetVersion()`/`GetVersionExA`、`GlobalMemoryStatus`、`GetDiskFreeSpaceA`、`FindFirstFileA`；
  3. `COMSPEC`、`CreateProcessA` 临时文件重定向执行 `ver`、15000 ms 回收、Winoldap 检查；
  4. Winsock 1.1、UDP 广播 8081、HTTP/1.0 GET /ping。
- `tests/verify_win98.c` 已按实机发现修正：
  - 不调用 `SetConsoleOutputCP` / `SetConsoleCP`；
  - `CreateThread` 使用有效 `&dwThreadId`；
  - COMSPEC 改用临时文件重定向；
  - 无匿名管道读取路径；
  - C89 / GBK，`0 warnings / 0 errors`。
- **真实 Windows 98 SE 4.10.2222 实机验证：0 失败。**
- Step 3.1 结论：通过。
- Step 3.2 已开始并完成，见下节。

### Phase 3 Step 3.2：Win98/XP 通用 C89 + GBK 客户端

- `client/main.c`：4750 行 / 151,186 字节，**GBK(CP936)、无 BOM、严格 ANSI C89**；`wcc386 -w4 -ox -bt=nt -D_WIN32_WINDOWS=0x0410` 编译 **0 warnings / 0 errors**。
- `client/dsh98.rc`：引用 `..\assets\dsh98.ico`，并含 `VS_VERSION_INFO`（id=1）。
- `client/dsh98.exe`：77,312 字节，32 位 PE32（machine 0x014c），**GUI 子系统（subsystem=2）**，导入 `WSOCK32 / USER32 / GDI32 / ADVAPI32 / KERNEL32`，无 `WS2_32`；RT_ICON / RT_GROUP_ICON / RT_VERSION id=1 齐全。
- `build.bat` 新增/修正：
  - `client` → **`client\dsh98.exe`**（原输出 `build\dsh98.exe` 已改）；
  - `clienttest` → `build\dsh98_clienttest.exe`，由**同一份 `main.c`** 加 `-DDSH98_HEADLESS_TEST` 编译的控制台 harness，供自动化验证协议层。
- 功能：
  - UDP `DISCOVER_DSH98_HOST` 自动发现（广播 + `127.0.0.1` 回退，解析 `DSH98_HOST|ip:port`）；
  - `POST /pair` 首次配对并持久化 64 hex `device_token` 到 `dsh98_client.ini`；
  - `POST /register`、`/heartbeat`、`/poll`、`/ack`、`/result` 完整状态机（ACK→RUNNING→终态；`CANCEL_REQUESTED`→`CANCELLED`）；
  - `POST /chat` 双向自然语言（GUI 输入 + `chat` 任务）；请求体为
    `{"text": "...", "device_snapshot": {sys.info 快照}}`，设备阻塞等待回复时
    桌面端可用快照直接回答系统信息；
  - `file.download` 下载 `/dl`，校验 daemon 头 `X-Content-SHA256`/`X-Content-CRC32` 与任务声明，写入同目录 `inbox\`（`.part` + `MoveFileA`）；
  - `sys.info`、`diag.snapshot`（含 `%COMSPEC% /c ver` 临时文件重定向 + 15000 ms 回收）、`fs.list`、`fs.read`、`chat`、`file.download`；
  - 纯 Win32 GUI（中文控件：主机/端口/自动发现/配对码/配对并连接/重新连接/断开/状态/任务/日志/对话），网络 I/O 全在工作线程。
- 能力集冻结为 **6 项**：`sys.info, fs.list, fs.read, file.download, chat, diag.snapshot`；**不声明 `fs.push`**（冻结 HTTP 面没有 client→host 上传通道），host 侧排队 `fs.push` 会被 `OP_NOT_CAPABLE` 拒绝（已测试）。
- 测试：`python tests/test_phase3.py` → **167 项检查，0 失败**（源码/GBK/C89/AST、构建 0 警告、PE 与资源、SHA-256/CRC32 已知向量、真实 GUI 窗口冒烟、配对/任务/chat/下载/去重/离线队列/取消/发现/撤销、UDP 发现回填编辑框并由真实“配对并连接”点击验证，以及内存字节/MB、LOWORD build、>2GB 磁盘容量等数据精度断言）。
- 期间发现并修复真实缺陷：**SHA-256 旋转方向误写为左旋**（应右旋），曾导致下载校验必失败；已用 4 组已知向量对照 `hashlib`/`zlib` 锁定。
- Step 3.2 结论：通过。

### Phase 4：Tkinter 纯视图管理伴侣

- `dsh98_plugin/plugin_gui.py`：799 行，Tkinter + ttk，**纯视图**。
- 设备列表、任务列表（状态过滤/详情/取消）、配对码（生成 + 有效期）、文件下发（设备选择/文件/远端名/覆盖/哈希预览/`/ipc/share` + `file.download`）、daemon 启动与刷新、自动刷新。
- 所有数据经 `DaemonManager.ipc_request`（`IPC_SECRET`，127.0.0.1）实时读取；不读任何状态文件、不缓存设备/任务状态、**不调用 `manager.stop`**；关闭窗口仅销毁 Tk。
- 自动化契约：`--selftest --action status|pair-code|push-and-snapshot` 隐藏窗口输出 JSON 后退出；正常模式可开真实窗口。
- 测试：`python tests/test_phase4.py` → **75 项检查，0 失败**（纯视图静态约束、实时状态跟随、真实窗口、daemon 同 pid 存活、关闭后 MCP 仍可 `initialize`/`tools/list`）。
- Phase 4 结论：通过。

### 原生插件化交付（最终形态，取代 Phase 5 headless 路线）

- 插件包：仓库根目录 `package.json` + `cordis.patch.yml`（根级 `dsh.bundle.patch`）；
  运行源码在 `dsh98_native_plugin/`（`index.js`、`client.js`、`locale/{en,zh}.json`、
  `icon.svg`、`docs/DETAIL.md`），Python 后端在 `dsh98_plugin/`。
- 安装形态：Desktop profile `package.json` 依赖 `dsh98-bridge: link:<repo>`；`node_modules/dsh98-bridge` 为 Junction；`application: applied`，0 warnings。
- Host 插件能力：
  - `ctx.tools.register` 三个原生工具：`retro_status`、`retro_exec`、`retro_push_file`；
  - `ctx.commands.register` 注册 `/dsh98`（`status` / `code` / `gui`）；
  - 加载时与每次工具调用前 `ensureDaemon()`，通过 `python -m dsh98_plugin.core.daemon_manager start` 自启单例 daemon；
  - `ctx.llm.stream()` + `ctx.get('agentDefaultModel').currentSelection()` 生成对话回复；
  - 在 `127.0.0.1` 随机端口启动带 Token 的 `/chat` 桥，写 `%LOCALAPPDATA%\DSH98\dsh_bridge.json`。
- daemon 侧：`chat_reply()` 优先读取 `dsh_bridge.json` 调桥并返回 `backend="dsh-native"`；`--chat-backend native` 可强制只走桥；无桥时才回退旧 `dsh_adapter`。
- 实测（真实 Win98 SE，设备 `dev-...` / `WIN98-VM` / 192.0.2.50）：
  - `sys.info`：`4.10.2222`、`memory_total_bytes=535719936`（510.9 MiB ≈ 511 MB）、ACP 936、磁盘 40944 MB；
  - `retro_push_file`：89 字节 → `inbox\plugin-e2e.txt`，SHA-256 `698056ac…`、CRC32 `44790a4a`，设备 `verified: true`；
  - `diag.snapshot`：`inbox_files=1`、`ver=Windows 98 [Version 4.10.2222]`；
  - `chat` 任务：`DSH-NATIVE-OK`（设备 → daemon → 原生桥 → DSH 账号模型）；
  - 手动停止 daemon 后调用 `retro_status` 自动拉起（新 pid 8052，1.6 s）；
  - `retro_exec("cmd /c dir")` 被拒绝 `OP_NOT_CAPABLE`。
- 原生工具输出字段 `memory_total_mb` 为向下取整（510）；字节字段精确，Windows 98 显示为 511 MB。
- 结项报告：[ACCEPTANCE_PLUGIN_FINAL.md](ACCEPTANCE_PLUGIN_FINAL.md)。原生插件化结论：通过。

---

## 2. Win98 实机底层铁律（后续 C89 代码必须继承）

1. **严禁调用 `SetConsoleOutputCP()` / `SetConsoleCP()`**
   - Win98 返回 `ERROR_CALL_NOT_IMPLEMENTED (120)`。
   - Win98 中文系统 `GetACP()` / `GetOEMCP()` 默认已是 936。
   - 正式客户端为纯 GUI，不需要设置控制台代码页；直接输出/使用 GBK 字节。

2. **`CreateThread()` 最后一个参数 `lpThreadId` 严禁传 `NULL`**
   - Win98 要求有效 `DWORD dwThreadId` 变量地址。
   - 必须：`CreateThread(..., 0, &dwThreadId)`。
   - 传 `NULL` 在 Win98 返回 `ERROR_INVALID_PARAMETER (87)`。

3. **执行 `%COMSPEC%` / `command.com` 命令时优先使用临时文件重定向**
   - 形式：`"<COMSPEC>" /c <command> > "<temp_file>"`。
   - 等待进程结束（15000 ms 超时回收）→ 读取临时文件 → `DeleteFileA` 删除。
   - 正式客户端不应依赖 `CreatePipe` 匿名管道读取 `command.com` 输出，避免 16 位 command.com / Winoldap 管道兼容问题。
   - 适用于 `ipconfig`、`ver` 等命令。

4. **Winsock 1.1**
   - `WSAStartup(MAKEWORD(1, 1), &wsaData)`。
   - 使用 `<winsock.h>`，链接 `wsock32.lib`。
   - 不使用 Winsock 2 专属 API。

5. **C89 / GBK**
   - 所有局部变量必须在 `{}` 块顶部声明。
   - 不使用 `//`、`stdint.h`、`stdbool.h`、`snprintf`、`long long`、`inline`。
   - `client/main.c` 保存为 **GBK (CP936)**。
   - 目标 `_WIN32_WINDOWS=0x0410`。

6. **`client/main.c` 是 GBK 单一源，编辑必须转换**
   - 不要用 PowerShell 5.1 的 `Set-Content`/`>>` 直接改（默认 ANSI/UTF-16 会破坏中文）。
   - 流程：`main.c(GBK) → UTF-8 临时文件 → 编辑 → 严格 GBK 回写`。
   - 参考命令（Python）：

     ```python
     raw = open("client/main.c", "rb").read()
     open("main_u8.c", "w", encoding="utf-8", newline="").write(raw.decode("gbk"))
     # ... 编辑 main_u8.c ...
     open("client/main.c", "wb").write(open("main_u8.c", encoding="utf-8").read().encode("gbk", "strict"))
     ```

7. **客户端能力集冻结为 10 项（v1.4.0 Milestone 2）**
   - `sys.info, fs.list, fs.read, file.download, chat, diag.snapshot, proc.list, diag.logs, fs.pull, screen.capture`。
   - **不声明 `fs.push`**：client→host 只有受控上传通道：`fs.pull`（`POST /upload?task_id=...`，仅设备 `share\`/`inbox\` 沙箱、单块 ≤256 KB、整文件摘要校验）和设备主动上传（`POST /upload?name=<safe name>...`，用于工具箱 outbox/截图与 `screen.capture` 任务、同样分块与摘要校验）；文件推送仍走 `retro_push_file → file.download → /dl`。
   - `proc.list` / `diag.logs` 为纯只读排障能力，输出分别限制在 4 KB / 6 KB；NT 事件日志 API 必须动态解析。
   - host 侧对未声明能力排队任务会返回 `OP_NOT_CAPABLE`（这是正确行为，不要放宽）。

---

## 3. 关键文件与接口契约

### 3.1 文件清单

```text
<repo>\
├── AGENTS.MD                          # 架构冻结与 Win98 铁律（含新增兼容规则）
├── README.md                          # 项目说明、安装、原生工具与验收摘要
├── LICENSE                            # MIT
├── package.json                       # 根 DSH bundle manifest（dsh.bundle.patch / dsh.client）
├── cordis.patch.yml                   # 根 patch：insert dsh98-bridge
├── build.bat                          # Open Watcom 局部构建入口
├── .gitignore / .gitattributes
├── docs/                              # 阶段性开发、验收与发版文档（归档）
│   ├── HANDOFF.md                     # 本文件（跨会话交接）
│   ├── ACCEPTANCE_PHASE3_4.md         # Phase 3 Step 3.2 & Phase 4 验收报告
│   ├── ACCEPTANCE_PLUGIN_FINAL.md     # 原生插件化结项验收报告
│   ├── RELEASE_READINESS.md           # 开源与插件市场发布就绪报告
│   └── legacy_mcp/                    # 历史 Phase 2 MCP 兼容残留（可选，不参与发行）
│       ├── dsh_mcp_config.json        # 标准 mcpServers 配置示例
│       └── dsh98_mcp_bundle/
│           ├── package.json           # DSH 配置型 bundle（历史 MCP 方案）
│           └── cordis.patch.yml       # @deepseek-ai/dsh-mcp-client stdio
├── tests/                             # 自动化测试与验证桩
│   ├── test_phase1.py                 # 367 项核心测试
│   ├── test_phase2.py                 # 51 项 MCP 测试
│   ├── test_phase3.py                 # 515 项客户端验收（GUI 冒烟、长文本/落盘/分页、脱敏、续传/回传、工具箱/截图）
│   ├── test_phase4.py                 # 165 项纯视图验收（含脱敏与 Markdown 导出）
│   ├── fake_win98_device.py           # Phase 2 测试用模拟设备
│   └── verify_win98.c                 # GBK/C89 Win98 验证程序（build.bat verify 编译到 build\）
├── assets/                            # 图标与实机演示截图
├── client/
│   ├── main.c                         # GBK/C89 Win98/XP GUI 客户端
│   ├── dsh98.rc                       # 图标 + VS_VERSION_INFO
│   └── dsh98.exe                      # 已编译 32 位 GUI 客户端（被 .gitignore 忽略）
├── build/                             # 临时构建产物（dsh98_clienttest.exe、verify_win98.exe 等）
├── dsh98_native_plugin/               # 原生 DSH 插件（最终交付形态）
│   ├── package.json                   # 本地 Junction 兼容入口；不进入发行 zip
│   ├── cordis.patch.yml               # 本地兼容入口；不进入发行 zip
│   ├── index.js                       # 原生工具 + /dsh98 命令 + daemon 自启 + chat 桥 + 侧边栏路由
│   ├── client.js                      # Client 半边：sidebar.footer.action 入口
│   ├── locale/{en,zh}.json            # 插件标题/描述/详情
│   ├── icon.svg                       # 原创图标
│   └── docs/DETAIL.md                 # 功能、用法、限制
├── dsh98_plugin/
│   ├── mcp_server.py                  # 无状态 MCP stdio 适配器（历史/可选）
│   ├── plugin_gui.py                  # Tkinter 纯视图管理伴侣（/dsh98 gui 调用）
│   └── core/
│       ├── daemon_manager.py          # 单例/拉起/health/IPC/stop
│       ├── daemon.py                  # 唯一状态核心 + HTTP/UDP + /dl + dsh-native 桥
│       ├── security.py                # 配对/Token/限流/能力表/路径
│       └── dsh_adapter.py             # 旧 headless 回退（正常路径不再需要）
└── tools/
    ├── make_icon.py                   # 未压缩 DIB 图标生成
    └── watcom/                        # Open Watcom v2 便携工具链
```

**原“尚不存在”清单已全部完成**：`client/main.c`、`client/dsh98.rc`、`client/dsh98.exe`、`dsh98_plugin/plugin_gui.py`。

### 3.2 HTTP 网关（默认 0.0.0.0:8765）

所有客户端文本响应为 **GBK**；IPC 响应为 UTF-8。HTTP/1.0，显式 `Content-Length` 和 `Connection: close`，无 chunked。

| 方法/路径 | 鉴权 | 说明 |
|---|---|---|
| `GET /health` | 无 | daemon 健康、pid、instance_id、端口、版本 |
| `GET /ping` | 无 | 轻量探测，GBK JSON |
| `GET /` | 无 | GBK HTML 状态页 |
| `GET /dl` | 无 | GBK HTML 下载列表；支持 `?task_id=&offset=&len=` 分块；v1.4.0 支持 `resume_offset`+`resume_crc32` 前缀校验（一致 206 + `X-Resume-Accepted`，冲突 409） |
| `GET /dl/<file>` | 无 | 文件下发；`X-Content-SHA256`/`CRC32`/`SIZE` + `X-Chunk-CRC32`（v1.3.0），续传成功附带 `X-Resume-Offset`（v1.4.0） |
| `POST /pair` | 配对码 | 6 位码换 token；每 IP 5 次/分钟失败限流 |
| `POST /register` | Device Token | 更新 OS/PROTO/CAPS |
| `POST /heartbeat` | Device Token | 心跳 + 任务计数 |
| `POST /poll` | Device Token | 拉取任务；QUEUED→DELIVERED，未 ACK 可重发 |
| `POST /ack` | Device Token | DELIVERED→ACKED |
| `POST /result` | Device Token | RUNNING/COMPLETED/FAILED/CANCELLED 上报 |
| `POST /upload` | Device Token | v1.4.0 受控回传：`?task_id=&offset=&total=` 或设备主动 `?name=<safe>&offset=&total=`，单块 ≤256 KB、显式 `Content-Length`；终块校验 `X-Content-SHA256`/`X-Content-CRC32` 后原子落盘 `pulls/<device_id>/`（M2 支持 outbox/截图） |
| `POST /chat` | Device Token | 同步自然语言对话（后端 `dsh`/`echo`）；M2 可选 `attachments`（仅 `pulls/<device_id>/` 内普通文件）与 `screenshot` 多模态上下文 |
| `POST /shutdown` | loopback + IPC Secret | 优雅停止 |

设备鉴权头：

```http
Authorization: Bearer <64 hex token>
```

或：

```http
X-Device-Token: <64 hex token>
```

配对响应核心字段：

```json
{
  "ok": true,
  "device": { "device_id": "...", "name": "...", "generation": "win98", "proto": 1, "caps": [] },
  "device_token": "<64 hex>",
  "token_bytes": 32,
  "server_caps": []
}
```

### 3.3 本地 IPC（仅 127.0.0.1 + `X-IPC-Secret`）

| 方法/路径 | 说明 |
|---|---|
| `GET /ipc/status` | pid/instance/端口/设备数/任务计数/配对状态 |
| `POST /ipc/pairing/new` | 生成 6 位一次性配对码 |
| `GET /ipc/pairing/status` | 配对码是否仍有效 |
| `GET /ipc/devices` | 设备列表（不含 token_hash） |
| `POST /ipc/devices/<id>/revoke` | 撤销设备并取消其活动任务 |
| `POST /ipc/share?name=<file>&overwrite=0/1` | 原始 octet-stream 暂存文件到 daemon share；最大 2 MiB |
| `POST /ipc/tasks` | 入队任务：device_id、kind、payload、task_id?、idempotency_key?、ttl? |
| `GET /ipc/tasks` | 任务列表，可按 device_id/status 过滤 |
| `GET /ipc/tasks/<id>` | 查询单个任务 |
| `POST /ipc/tasks/<id>/cancel` | 取消任务，进入 CANCEL_REQUESTED |
| `POST /shutdown` | 优雅关闭 daemon |

`DaemonManager` 对外 API：

- `ensure_running()` / `status()` / `stop()`
- `ipc_secret()`
- `ipc_request(method, path, payload=..., raw_body=..., content_type=..., port=...)`
- CLI：`python -m dsh98_plugin.core.daemon_manager status|start|stop`

### 3.4 任务状态机

```text
QUEUED
  -> DELIVERED
      -> ACKED
          -> RUNNING
              -> COMPLETED
              -> FAILED
活动任务 -> CANCEL_REQUESTED -> CANCELLED
任意非终态 -> EXPIRED（TTL）
```

- 终态：`COMPLETED` / `FAILED` / `CANCELLED` / `EXPIRED`。
- DELIVERED 后未 ACK，超过 `--redeliver-after`（默认 5s）重发同一 `task_id`。
- `task_id` 与 `(device_id, idempotency_key)` 双重去重。
- `/result` 重复上报终态幂等；非法跳转返回 409。
- 取消通过 `POST /ipc/tasks/<id>/cancel`。
- 任务字段包括：`task_id`、`device_id`、`kind`、`payload`、`status`、`created_at`、`expires_at`、`delivery_count`、`result`、`error`。

### 3.5 能力表（PROTO=1）

Win98 与 WinXP 共有：

```text
sys.info
fs.list
fs.read
fs.push            # host 能力表可见；v1.3.0 客户端仍不声明
file.download
fs.pull            # v1.4.0 新增（share\/inbox\ 沙箱受控回传）
chat
diag.snapshot
proc.list          # v1.3.0 新增（ToolHelp32，只读）
diag.logs          # v1.3.0 新增（事件日志 / BOOTLOG，只读）
screen.capture     # v1.4.0 M2 新增（最小化 + GDI BMP + 上传 pulls；Win98/XP 共用）
```

仅 WinXP：

```text
process.list
```

- v1.4.0 Milestone 2 客户端实际声明 10 项（不含 `fs.push`/`process.list`）。
- `fs.push` 的 MVP 上限是 1 MiB。
- `file.download` 强制目标路径为 `inbox/<name>`。
- 文件推送默认上限 2 MiB；设备显式上报 `os_tier=="nt5"` 时放宽到 25 MiB，超时 180 s。
- 不允许自由拼接 Shell；只接受能力表操作名。

### 3.6 安全契约

- 配对码：6 位、600 秒、一次性。
- 失败限流：每 IP 每分钟 5 次，超限 429 + Retry-After。
- device_token：32 字节随机，64 hex 传输。
- 持久化：仅 SHA-256(token)；`security.json` 无明文。
- 撤销/重配：`/ipc/devices/<id>/revoke` + 新配对码。
- 审计：`audit.log` 无明文 token/配对码。
- 路径：拒绝 `..`、绝对路径、盘符、UNC、ADS、保留设备名、敏感目录。
- 文件上传/下载：`/ipc/share` + `/dl`，SHA-256/CRC32 校验。

### 3.7 MCP stdio（`dsh98_plugin/mcp_server.py`）

- UTF-8、换行分隔 JSON-RPC 2.0。
- 生命周期：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`、`shutdown`、`exit`。
- stdout 仅 JSON-RPC；日志仅 stderr。
- `tools/call` 返回：

```json
{
  "content": [{"type": "text", "text": "<结构化 JSON>"}],
  "isError": false
}
```

工具：

| 工具 | 参数 | 说明 |
|---|---|---|
| `retro_status` | 无 | 设备列表、generation、CAPS、online/heartbeat |
| `retro_exec` | `device_id, operation, args=None, timeout=15` | 审核操作、阻塞至终态、超时自动 cancel |
| `retro_push_file` | `device_id, local_path, remote_name, overwrite=False` | 2 MiB、SHA-256/CRC32、inbox 沙盒 |

`retro_push_file` 流程：

1. 本地文件校验、计算 SHA-256/CRC32；
2. `POST /ipc/share` 暂存到 daemon share；
3. 创建 `file.download` 任务；
4. payload 强制 `path = "inbox\\<name>"`；
5. 客户端 `/dl` 下载并写入 inbox。

DSH 侧工具名通常为：

```text
mcp__dsh98__retro_status
mcp__dsh98__retro_exec
mcp__dsh98__retro_push_file
```

### 3.8 MCP 挂载

- 通用配置：[docs/legacy_mcp/dsh_mcp_config.json](legacy_mcp/dsh_mcp_config.json)
  - `mcpServers.dsh98-bridge.command`：本机 Python 绝对路径；
  - `args`：`dsh98_plugin/mcp_server.py --data-dir %LOCALAPPDATA%\DSH98`；
  - `cwd` / `PYTHONPATH`：`<repo>`；
  - `PYTHONIOENCODING=utf-8`。
- DSH 原生配置型 bundle：[docs/legacy_mcp/dsh98_mcp_bundle/cordis.patch.yml](legacy_mcp/dsh98_mcp_bundle/cordis.patch.yml)
  - `@deepseek-ai/dsh-mcp-client`
  - `serverName: dsh98`
  - `transport: stdio`
  - `command` / `args` / `cwd` / `env`
  - `failOnStartupError: true`
- **尚未安装到本机 DSH profile**；未修改 profile。

### 3.9 客户端实现契约（`client/`）

- 构建：
  - `build.bat client` → `client/dsh98.exe`（`nt_win` GUI，链接 `wsock32.lib,user32.lib,gdi32.lib,kernel32.lib,advapi32.lib,comctl32.lib,shell32.lib`）；
  - `build.bat clienttest` → `build/dsh98_clienttest.exe`（`nt` console，`-DDSH98_HEADLESS_TEST`，同一 `main.c`）。
- 文件与目录（均相对 `dsh98.exe` 所在目录）：
  - `dsh98_client.ini`：`host/port/udp_port/device_name/os_name/device_id/token`（token 明文，Win98 无 DPAPI；daemon 只存 SHA-256）；
  - `share\`：`fs.list` / `fs.read` 的暂存区；
  - `inbox\`：`file.download` 唯一写入位置（先写 `.part` 再 `MoveFileA`）；M2 截图也写入 `inbox\shot_*.bmp`；
  - `outbox\`：M2 客户端启动时自动创建，工具箱 `[5]/[6]` 递归上传其中的文件/文件夹。
- 能力集（PROTO=1）：`sys.info, fs.list, fs.read, file.download, chat, diag.snapshot, proc.list, diag.logs, fs.pull, screen.capture`（v1.4.0 M2 共 10 项，不含 `fs.push`）。
- v1.3.0 运行时自适应：`detect_runtime_os()` 用 `GetVersion()` 判定 `win9x`/`nt5`；
  nt5 下回复预览 16,000 字节、`EM_SETLIMITTEXT` 1 MB、任务历史 200 条，Win98 保持
  3,000 / 64 KB / 100。`os_tier` 随 `/pair`、`/register`、`sys.info` 上报。
- v1.3.0 下载：8,192 字节 `recv()` 流式写 `.part`，增量 CRC32/SHA-256；按 256 KB
  `/dl?offset=&len=` 分块，校验 `X-Chunk-CRC32`/整文件摘要后 `MoveFileA`；状态栏
  显示进度；任务终态后立即刷新待处理计数。
- **多线程运行库（v1.2.1 起强制）**：v1.2.1 全仓版本统一（客户端 1.2.1 / rc
  1.2.1.0，daemon 与插件同为 1.2.1）。
  `CreateThread` 工作线程必须配 Watcom 多线程 CRT 初始化：`client/main.c` 通过
  `extern unsigned char _imthread;` + `state_init()` 中的
  `g_crt_mt_startup = (const void *)&_imthread;` 强制链接 `clib3r.lib` 的
  `imthread.obj`（XI 启动记录），`__WinMain` 的 `__InitRtns()` 会执行
  `__NTThreadInit_` → `__InitMultipleThread_`，安装 `__AccessNHeap` /
  `__ReleaseNHeap` 等信号量。缺失时这些钩子是裸 `ret`，UI 线程与工作线程
  并发 `malloc/free` 会破坏近堆并崩在 `__MemFree`（实测 0x0040df55）。
  `build\dsh98_clienttest.exe --mt-selftest` 输出 `TESTMT hooks=1 heap=0 …`，
  是回归门禁；`-bm` 单独使用**不会**链接该记录（已实测），必须显式引用。
- 布局防护：`WM_SIZE` 收到 `SIZE_MINIMIZED` 直接返回（主窗口 + 分页阅读器），
  不把 0×0 客户区代入 `gui_layout` / `viewer_layout`。
- 任务执行顺序：`/poll` → `/ack` → `/result RUNNING` → 执行 → `/result COMPLETED|FAILED`；`CANCEL_REQUESTED` 直接回报 `CANCELLED`。
- v1.4.0 M2 客户端工具箱：`IDC_TOOLBOX` 按钮只置 `g_toolbox_armed` 并打印菜单（不发网络）；`1`~`8` 由 worker 的 `toolbox_dispatch` 执行，`0` 取消、其他文本回退聊天；`[1]`~`[4]` 本地只读采集后 `/chat`，`[5]`/`[7]` 纯上传，`[6]`/`[8]` 上传后 `/chat`；`screen.capture` 任务由 `task_screen_capture` 执行并上报宿主机 pulls 路径、尺寸、位深与 SHA-256。相关输出均经既有日志/状态脱敏链路。
- Harness CLI（仅 `dsh98_clienttest.exe`）：
  - `--host H --port P [--udp-port U] [--pair-code C] [--duration SEC] [--name N] [--os O] [--chat TEXT] [--discover]`
  - `--hash-selftest`：输出 SHA-256 / CRC32 已知向量，供 Python 与 `hashlib`/`zlib` 对拍；
  - `--mt-selftest`：校验 CRT 堆锁已启用（`hooks=1`）并做 4 线程 malloc/free 压测后 `_heapchk()`（`heap=0`）；
  - stdout 只输出 `TESTxxx ...` 行，便于自动化解析。
- 非 ASCII 文件名：`/dl` 用 UTF-8 百分号编码；Win98 无 UTF-8 代码页时 GBK→UTF-8 转换失败会返回失败任务（不写半截），Win98 建议 ASCII 文件名。
- 自动发现回填：worker 解析到 `DSH98_HOST|ip:port` 后写共享状态并递增 `endpoint_seq`；UI 定时器（350 ms）看到新序号后把 host/port 同步到「服务器/端口」编辑框，保证随后点击「配对并连接」使用发现到的地址，而不是默认 127.0.0.1。`tests/test_phase3.py` 通过真实窗口点击「自动发现」→ 校验编辑框 → 点击「配对并连接」→ 校验 daemon 设备注册来锁定该行为。
- 计量单位（2026-12-09 精度修补）：
  - 内存：`GlobalMemoryStatus` 的 `dwTotalPhys` / `dwAvailPhys` 是**字节**；结果同时上报 `memory_total_bytes` / `memory_avail_bytes` 与 `memory_total_mb` / `memory_avail_mb`（÷1048576），不再出现 KB 字段。
  - 磁盘：动态加载 `GetDiskFreeSpaceExA`（64 位）计算 `disk_free_mb` / `disk_total_mb`，无该导出（部分 Win95/98）时回退 `GetDiskFreeSpaceA`；用于突破 9x FAT32 的 2047.7 MB 封顶。
  - 版本：`WIN_98_9X` 的 build 取 `LOWORD(dwBuildNumber)`（真实值如 2222），不再使用被高字污染的原始值。
  - `tests/verify_win98.c` 同步修正（内存字节+MB、`LOWORD` build、Ex 磁盘 API），`build.bat verify` 仍为 0 warnings / 0 errors。

### 3.10 纯视图契约（`dsh98_plugin/plugin_gui.py`）

- 只经 `DaemonManager` 与其 `ipc_request` 读写；禁止读 `security.json`/`tasks.json`/`daemon.json`/`ipc.secret`/`audit.log`，禁止维护设备/任务状态，禁止 `manager.stop`。
- 关闭窗口只 `destroy()` Tk；daemon 与 MCP 不受影响（已验收：同 pid 存活、MCP 仍可 `initialize`/`tools/list`）。
- CLI：
  - 正常：`python dsh98_plugin/plugin_gui.py [--data-dir DIR] [--auto-start]`；
  - 自动化：`--selftest --action status|pair-code|push-and-snapshot`（隐藏窗口、输出 JSON、退出），`--snapshot-out FILE` 可落盘。
- 管理动作与 MCP 同源：生成配对码、撤销设备、取消任务、文件下发（`/ipc/share` + `file.download`）。

### 3.11 原生 DSH 插件契约（`dsh98_native_plugin/`，最终交付形态）

- 安装位置：仓库根目录 `<repo>`（根 `package.json` 为唯一 manifest）；Desktop profile 以
  `link:` 依赖仓库根并生成 `node_modules/dsh98-bridge` Junction；`cordis.patch.yml`
  插入行 `id: dsh98-bridge`。
- 版本：`1.4.0`（当前开发版；根 `package.json` 的 `license` 为 MIT）。
- 环境变量（均可选）：
  - `DSH98_REPO_ROOT`：仓库根（默认取插件目录父级）；
  - `DSH98_PYTHON`：Python 可执行文件（默认 `python`）；
  - `DSH98_DATA_DIR`：daemon 数据目录（默认 `%LOCALAPPDATA%\DSH98`）。
- 原生工具（`ctx.tools.register`）：`retro_status`、`retro_exec`、`retro_push_file`，
  v1.3.0 新增 `retro_processes`、`retro_diagnose`、`retro_session_context`，
   v1.4.0 新增 `retro_pull_file`（`share\`/`inbox\` 沙箱回传到 `<data_dir>/pulls/`，
   可安全原子写 `local_dest`，返回本地路径、字节数与 SHA-256 `verified`），
   Milestone 2 新增 `retro_screenshot`（触发设备 `screen.capture`，返回宿主机 pulls 中
   BMP 的路径、尺寸、位深、字节数与 SHA-256）；
  参数与 MCP 版本一致，但**不经过 MCP client**，直接走 daemon loopback IPC。
- v1.3.0 推送策略：设备显式 `os_tier=="nt5"` → 25 MiB / 180 s；win9x 或未上报 →
  2 MiB。文件夹源由 daemon `/ipc/zipdir` 以 `zipfile(ZIP_DEFLATED)` 打包后推送。
  聊天桥返回 `tool_details`（≤300 字符/条），daemon 持久化并在下一轮历史注入
  `[工具记录]`。
- 命令：`/dsh98`（`status` / `code` / `gui`）；`gui` 与 `status` 行为见 README。
- 左侧栏入口（Client 半边）：
  - `dsh.client`（`platform: web`、`immediately: true`、`inject: ["@deepseek-ai/dsh-client-ui-sidebar"]`）；
  - `client.js` 在 `sidebar.footer.action` 注册 `id: dsh98-bridge`、`order: 20`；
    owner prop `wide` 为 true 时显示图标 + “DSH-98”，收起为 56px 图标栏时只显示图标；
  - 点击调用 Host 路由 `POST /dsh98/open-gui`（仅 loopback），由 Host 启动
    `dsh98_plugin/plugin_gui.py`；辅助路由 `GET /dsh98/status` 返回 daemon/设备摘要；
  - 路由返回 JSON，不暴露 device token 或 IPC secret。
- 重装/升级：修改 `package.json`（尤其 `dsh.client`）后需要
  `remove_bundle` + `install_bundle` 让 Client 清单重新扫描；浏览器侧如未立即出现
  入口，刷新页面一次。修改 `index.js` 后需要重启 DSH 以加载新模块代际。
- daemon 自启：插件加载时与每次工具调用前 `ensureDaemon()`，调用
  `python -m dsh98_plugin.core.daemon_manager start --data-dir <DATA_DIR>`。
- chat 桥：
  - 插件在 `127.0.0.1` 随机端口监听 `POST /chat`，校验 `X-Bridge-Token`；
  - 描述符 `%LOCALAPPDATA%\DSH98\dsh_bridge.json`（0600）：
    `{version,url,token,pid,updated_at,backend:"dsh-native"}`；
  - daemon `chat_reply()` 会把当前设备 `device_id` 与客户端附带的
    `device_snapshot` 放进桥请求负载；M2 还会附带经 daemon 校验的
    `attachments`（仅 `pulls/<device_id>/`）与 `screenshot` 布尔标记；
  - 桥注入“已配对 Win98/XP 设备”系统提示，并用
    `ctx.llm.stream({provider,model,messages,system,tools})` 完成最多 4 轮工具循环；
    provider/model 取自 `ctx.get('agentDefaultModel').currentSelection()`；
  - M2 多模态：桥用 `resolvePullAttachmentPath` 二次校验附件路径/SHA-256；
    文本附件以有界文本块注入，BMP 经 `bmpToPng` 转 RGB PNG，以规范 base64 经
    `ctx.attachments.admitPromptContent`/`saveImages` 生成 `{type:'image',attachment}`
    图像块注入 `ctx.llm.stream()`（DSH 当前不接受裸 `image_url` 内容块）；
  - 设备等待聊天回复期间无法 `/poll`：同设备 `retro_exec` 直接返回错误
    （让模型用快照/`retro_status` 回答）；`retro_push_file` 与
    `retro_download_to_device` 对当前设备 **queue-only**，返回 `queued=true`，
    任务在本条回复后由设备执行；
  - 暴露给模型的工具：三个注册工具 + 桥内私有 `retro_download_to_device`
    （公开 http(s) 下载到临时目录，≤2 MiB，随后 `retro_push_file` 推入
    `inbox\`；回环/私网/链路本地/凭据 URL 与空文件被拒绝，不执行下载物）；
  - daemon `chat_reply()` 优先用桥（返回 `backend="dsh-native"`），无桥才回退旧 headless；
    `--chat-backend native` 强制只走桥。
- 重装/升级：修改插件文件后移除并重新添加目录（或重跑 `plugin_manager install_bundle`）；
  修改 `index.js` 后重启 DSH，或用 `plugin_manager set_plugin` 禁用/启用
  `include:dsh98-bridge` 热重载（本次已验证）。
---

## 4. 已知环境前提

### DSH

- DSH 版本：`0.2.2-rc.5`。
- 启动器：
  `%LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd`
- `DSH_HOME`：`%USERPROFILE%\.dsh`
- 非交互调用已验证：

```bat
dsh --profile headless --json --permission-mode read-only --approval-policy never -
```

任务通过 stdin 传入；NDJSON 事件中取 `final.text`。

- 模型配置：
  - desktop patch（**当前生效**）：`deepseek-account` / `deepseek-flash` / reasoningEffort high；
  - headless（仅旧回退）：`deepseek-official` / `deepseek-flash`。
- **原生插件路径不需要 `DEEPSEEK_API_KEY`**：`POST /chat` 经 `dsh_bridge.json` 调用
  `ctx.llm.stream()`，复用 Desktop 已登录账号；`--chat-backend native` 强制只走桥。
- 旧 headless 路线仍需 `DEEPSEEK_API_KEY`（缺失报 `MISSING_CREDENTIAL`），仅在没有桥时回退，
  且不得写入仓库。
- `dsh_adapter.py` 保留 discovery / model config / ask 映射作兼容回退；原生工具与桥不依赖它。
- 本机 Desktop profile 已安装并启用 `dsh98-bridge` 插件；profile 依赖为
  `link:<repo>`。

### 运行时

- 默认 daemon 数据目录：`%LOCALAPPDATA%\DSH98`（可被 `DSH98_DATA_DIR` 覆盖）。
- 当前本机 Python（MCP 配置使用）：
  `python`
- 仓库路径：`<repo>`。
- 文件：
  `daemon.json`、`ipc.secret`、`security.json`、`tasks.json`、`audit.log`、`daemon.log`、`share/`。
- 默认端口：HTTP `8765`、UDP `8081`。
- 当前最后已知 daemon：由插件自启，端口 8765/8081；不要假定 PID 不变，使用
  `DaemonManager.status()` / `ensure_running()` 或原生 `retro_status`。
- 原生插件数据：同一目录下新增 `dsh_bridge.json`（DSH 插件的 chat 桥描述符，0600）。
- 防火墙：此前因无管理员权限未自动添加规则；若新环境 Win98 无法访问，需管理员放行 TCP 8765 / UDP 8081（`LocalSubnet` 即可）。

### 构建

- Open Watcom v2：`tools/watcom`（`binnt64` 优先，`binnt` 回退）。
- `build.bat verify` 生成 `build/verify_win98.exe`（已存在）。
- `build.bat selftest` 可用。
- `build.bat client` → **`client\dsh98.exe`**（GUI，`nt_win`，已就绪）。
- `build.bat clienttest` → `build\dsh98_clienttest.exe`（console harness，`-DDSH98_HEADLESS_TEST`）。
- 编译参数：`-bt=nt -w4 -ox -D_WIN32_WINDOWS=0x0410`；链接 `wsock32.lib,user32.lib,gdi32.lib,kernel32.lib,advapi32.lib,comctl32.lib,shell32.lib`。
- 源码：`client/main.c` 与 `tests/verify_win98.c` 均为 **GBK 编码、无 BOM**、C89，`0 warnings / 0 errors`。
- 注意：PowerShell 5.1 直接用 `Set-Content`/`>` 改 `main.c` 会破坏 GBK，见第 2 节第 6 条。

### 测试

```powershell
python tests/test_phase1.py    # 367 checks, 0 failed
python tests/test_phase2.py    #  51 checks, 0 failed
python tests/test_phase3.py    # 515 checks, 0 failed
python tests/test_phase4.py    # 165 checks, 0 failed
cmd /c build.bat verify        # build/verify_win98.exe
cmd /c build.bat selftest      # toolchain probe
```

### 原生插件验证

```powershell
# 安装（本机已执行；重装时在 DSH 设置→插件 移除并重新添加仓库根目录）
plugin_manager install_bundle target=<repo>

# 当前会话直接调用（无需 MCP 配置）
retro_status
retro_exec(device_id="dev-...", operation="sys.info", timeout=45)
retro_push_file(device_id="dev-...", local_path="<repo>\build\plugin-e2e.txt", remote_name="plugin-e2e.txt")

# 管理入口（DSH 对话输入）
/dsh98 status
/dsh98 code
/dsh98 gui
```

- 插件桥文件：`%LOCALAPPDATA%\DSH98\dsh_bridge.json`；DSH 重启后会重写。
- 插件行/配置可用 `cordis_inspect_query` 的 `Config.listConfigs(name="dsh98-bridge")` 与
  `Tool.listTools` 确认；安装结果以 `application: applied` 为准。

- 所有测试使用临时数据目录和随机端口；Phase 2/3/4 使用 `--chat-backend echo`，不消耗真实模型凭据。
- 测试结束自动清理 daemon / 客户端进程 / 临时目录；GUI 一律带超时（Phase 3 用真实窗口 + `WM_CLOSE`，Phase 4 用 selftest + 真实窗口）。
- Phase 3 的协议层验证使用 `build\dsh98_clienttest.exe`（同一 `main.c`），生产 GUI 只做有界冒烟，不会阻塞 CLI。

---

## 5. Next Action

### 已完成

1. **Phase 3 Step 3.2**：`client/main.c`（GBK/C89）+ `client/dsh98.rc` + `client/dsh98.exe`，`build.bat client` / `clienttest` 就绪；**167 项验收 0 失败**。
2. **Phase 4**：`dsh98_plugin/plugin_gui.py` 纯视图；**75 项验收 0 失败**。
3. **原生插件化（最终形态）**：根 `package.json` + `cordis.patch.yml` 为市场 manifest，源码在 `dsh98_native_plugin/`；本机 Desktop profile 当前以兼容 Junction 挂载，重启后按 README 安装仓库根目录；
   - 三个原生工具在本会话直接可用；
   - daemon 自启验证通过（停止后由插件拉起，pythonw 无控制台）；
   - 真实 Win98 设备端到端：Build 2222、内存 535,719,936 字节（≈511 MB）、inbox SHA-256/CRC32 校验通过；
   - `/chat` 复用 Desktop 账号（`deepseek-account` / `deepseek-flash`），不再需要 `DEEPSEEK_API_KEY`。
4. 验收记录：[ACCEPTANCE_PLUGIN_FINAL.md](ACCEPTANCE_PLUGIN_FINAL.md)、[ACCEPTANCE_PHASE3_4.md](ACCEPTANCE_PHASE3_4.md)。
5. **2026-12-09 实机体验修复**：
   - 客户端“运行日志”改为自动折行的只读多行 EDIT（无 `ES_AUTOHSCROLL`，解除 32 KB 上限），`client/dsh98.exe` 已重编译；
   - `/chat` 桥挂载工具调用并把 `device_id` 传给模型，新增桥内下载→`inbox\` 私有工具；
   - **部署动作**：新版 `index.js` 已通过 `plugin_manager` 重载插件生效（无需再重启 DSH；下次冷启动会通过 `ctx.inject(['webServer'])` 等待路由服务）；新版客户端已推送到设备 `C:\DSH98\inbox\dsh98-new.exe`（84,992 字节，SHA-256 `dac572a6…bb29f722`），关闭旧客户端后覆盖 `C:\DSH98\DSH98.EXE` 并重启即可；daemon 当前 pid 50416，已加载新版 `daemon.py`。
6. **v1.2.0 多轮会话与对话工作区（2026-12-11）**：
   - daemon 会话引擎 + 设备 GBK HTTP + loopback IPC 会话管理；
   - `index.js` history / tools 摘要 / `/dsh98 new|sessions`；
   - Tkinter「对话工作区」（纯视图，IPC-only）；
   - 客户端「新建对话」「历史归档」与 `inbox\session_*` / `archive_*`；
   - 双端「隐藏敏感信息」演示模式（Tkinter 全界面/导出 + 客户端控件/日志/分页/归档，磁盘原文保留）；
   - 发版前边界收口：精准 IPv4/token 脱敏与幂等、history 成对裁切、损坏/删除会话自愈、标题空白折叠；
   - 回归 **Phase 1/2/3/4 = 241/51/317/161，0 失败**，两个客户端构建 0 warnings / 0 errors。
   - 详见第 0 节 v1.2.0 条目。
7. **v1.2.1 客户端 0x0040df55 崩溃修复 + 正式发版（2026-12-11）**：
   - 反查：map 定位 `0x0040df55` = `__MemFree + 0x35`（`__MemFree` @ `0x0040df20`），
     故障指令 `mov [edx+8],eax` 是近堆空闲块摘链写，属堆元数据被破坏；
   - 根因：`CreateThread` 工作线程 + 未启用 Watcom 多线程 CRT 初始化，
     `__AccessNHeap`/`__ReleaseNHeap` 仍是裸 `ret`，UI 线程（v1.2.0 每秒脱敏
     分配）与工作线程（`/poll`）并发 `malloc/free` 破坏空闲链表；
   - 修复：显式引用 `_imthread` 强制链接 `imthread.obj` 启动记录（安装堆锁），
     `WM_SIZE` 忽略 `SIZE_MINIMIZED`；
   - **版本全仓统一 1.2.1**：根/兼容 manifest、`DAEMON_VERSION`、
     `DSH98_CLIENT_VERSION`、`dsh98.rc` 1.2.1.0；README 下载文件名同步；
   - 回归：`--mt-selftest`（`hooks=1 heap=0`）+ `test_phase3.py` 真实 GUI
     「隐藏敏感信息 + 两个 file.download + 6 轮最小化/还原 + 连续 `/poll`」
     场景；回归 **Phase 1/2/3/4 = 241/51/373/161，0 失败**，两个客户端构建
     0 warnings / 0 errors；真实 Windows XP SP3 长时间并发下载 + 最小化后台
     运行验证 0 崩溃；
   - **发行资产**（`release/`，Git 忽略，手动上传 GitHub Release）：
     `dsh98-client-win98-xp-v1.2.1.zip`（65,527 B，SHA-256 `dc2eb791…`）、
     `dsh98-bridge-plugin-v1.2.1.zip`（1,534,462 B，SHA-256 `f5066768…`）、
     `SHA256SUMS.txt`（含 `client/dsh98.exe` 110,080 B，`1e129b4f…`）；
   - 部署：替换设备 `dsh98.exe`（保留 ini 与 `inbox\`）；发版后的 daemon/插件
     也是 1.2.1，重启 daemon 一次即可让 `/health` 显示 1.2.1。

8. **v1.3.0 单二进制自适应 + 25 MiB 传输 + 只读排障（2026-12-12，Maker 交付）**：
   - 客户端：`detect_runtime_os()`、nt5 阈值放宽、`proc.list`/`diag.logs`、
     8 KB 流式下载 + 256 KB 分块 + 进度栏 + 任务计数即时刷新。
   - 宿主：`security.py` 能力表/tier、`daemon.py` `/dl` 分块与 `/ipc/zipdir`、
     `index.js` 动态 2/25 MiB 提示与 3 个新原生工具、`plugin_gui.py`
     「复制诊断提示词」。
   - 版本统一 **1.3.0**；`tests/test_phase1.py` 新增 25 MiB 分级、`/dl` 分块、
     工具记忆与接线断言，`tests/test_phase3.py` 新增 `detect_runtime_os`、
     流式下载、8 项能力与 `proc.list`/`diag.logs` 端到端断言。
   - **未生成 `release/` 发行包**；等待独立审查官与虚拟机压测 Agent 验收。

9. **v1.3.0 审查打回修复（2026-12-12，B1-B3 / M1-M7）**：
   - 客户端：头体合包拆分、`CREATE_NO_WINDOW`、win9x 移除 `ipconfig`、事件日志
     64 次 / 8 s 上限、进度百分比防溢出、`proc.list` basename/GBK/PID 规范化、
     事件日志边界读。
   - 宿主：`file.download` 以 share 实际大小二次校验、GUI 未上报 tier 默认 win9x、
     `downloadBuffer` tier 超时、`/ipc/zipdir` 按设备限制、`/ipc/share/delete`
     清理暂存文件。
   - 新增真实 900 KiB（4 分块）下载回归；重编译 0 warnings / 0 errors；
     回归 **Phase 1/2/3/4 = 286/51/412/165（914 项）0 失败**。
   - **仍未生成 `release/` 发行包**，等待复审与 Win98 虚拟机复测。

10. **v1.3.0 独立复审 + 双真机验收：PASS，正式发版（2026-12-12）**：
    - 源码复核：B1（`headers[DSH98_DOWNLOAD_BUF]` + `dl_consume_body` 头体拆分）、
      B2（`runtime_is_nt5() ? CREATE_NO_WINDOW : 0`；win9x 分支彻底移除 `ipconfig`）、
      B3（64 次 / 8,000 ms 双上限 + `bounded_strlen`）、M1（KB 先除后乘 + <=100 夹取）、
      M2（`/ipc/tasks` 以 share 实际大小二次校验）、M3（GUI/daemon/index.js 三端
      默认 win9x）、M4/M5（basename + 有符号 PID + `bytes`/`truncated` 定稿）、
      M6/M7（tier 超时、`/ipc/zipdir` 按设备限制、`/ipc/share/delete` 清理）全部核销。
    - 构建与回归：`build.bat client` / `clienttest` **0 warnings / 0 errors**
      （`client/dsh98.exe` = 127,488 B）；`--mt-selftest` = `hooks=1 heap=0`；
      Phase 1/2/3/4 = **286/51/412/165 = 914 项，0 失败**。
    - **Win98 SE 4.10.2222 真机**：`os_tier=win9x`、8 项能力；700 KB（3 分块）与
      1.8 MiB（8 分块）下载均 `verified=true` 且 SHA-256 一致；2.5 MiB 被正确拦截；
      `diag.logs` 6 次调用 0.43-0.49 s，期间 10 次进程采样 + 10 帧屏幕抓图
      **`WINOA386.MOD` / `COMMAND.COM` 峰值均为 0（无任何 DOS 黑框）**；
      195.7 s 混合压测 **80/80 完成、0 失败、0 崩溃**，含 20 轮最小化/还原。
    - **Windows XP SP3 真机**：`os_tier=nt5`（日志 EDIT 1048576 B、预览 16000 B）；
      **22 MiB 推送 2.0-2.14 s 完成**（约 88 个 256 KB 分块），回传文件
      23,068,672 B 逐字节一致、SHA-256/CRC32 全等；进度栏实测
      `(21.2/22.0 MB - 96%)` 无符号溢出；`diag.logs` 0.93-1.00 s，含真实
      `ipconfig /all` 与 11 条事件日志记录，136 帧抓图黑区占比与基线相同（无黑框）；
      `proc.list` 25 进程（basename + 正 PID）。
    - **发行资产已生成**：`release/dsh98-client-win98-xp-v1.3.0.zip`
      （74,734 B，SHA-256 `280a53b4…792709`）、
      `release/dsh98-bridge-plugin-v1.3.0.zip`
      （1,543,061 B，SHA-256 `0844d522…b30e9a`）、`release/SHA256SUMS.txt`
      （含 `client/dsh98.exe` = 127,488 B / `cb216377…ec2665`）。
      zip 完整性、条目清单、打包 manifest 版本与隐私扫描（0 命中）均已核验。
    - 详见 [RELEASE_READINESS.md](RELEASE_READINESS.md)。

11. **v1.3.0 双系统实机演示截图（2026-12-12）**：
    - 用 VMware Workstation **带 GUI** 拉起 Win98 SE 与 Windows XP SP3（虚拟显卡
      帧缓冲实时刷新），两台虚拟机均运行同一枚 127,488 字节的 v1.3.0 客户端，并开启
      客户端内置「隐藏敏感信息」模式（IP / 设备 ID / 配对码在界面内遮蔽）。
    - 新增三张实机截图（`vmrun captureScreen` 直出，未后期打码）：
      - `assets/xp-v130-progress.png`：XP `os_tier=nt5` 增强模式下推送 22 MiB，顶部
        状态栏 `正在接收: v130-demo-22MiB.bin (17.0/22.0 MB - 77%)`；
      - `assets/win98-v130-diag.png`：Win98 `os_tier=win9x` 保底模式，任务记录含
        `diag.logs` / `proc.list` + 两轮问答，主日志列出 8 项能力与内存/磁盘健康摘要；
      - `assets/host-v130-companion.png`：脱敏的 Tkinter 管理视图，双设备在线
        （win98/winxp）+「复制诊断提示词」按钮。
    - `README.md` 中英双语新增 **v1.3.0 实机演示** 图文对照章节（v1.2.0 章节保留）。
    - 说明：本次只更新仓库文档与 `assets/`，**未改动任何 C89/Python/JS 源码，也未重建
      `release/` 发行 zip**；因此 zip 内的 README 暂不包含这三张新图（下次打包时一并纳入）。

12. **v1.4.0 Milestone 2（2026-12-15，本地工具箱 + 诊断 + 最小化截图 + 多模态）**：
    - 客户端新增「工具箱」按钮与 `toolbox_armed` 状态机（点击不联网、菜单本地打印、`1`~`8`/`0`/文本回退）；新增只读驱动/蓝屏/磁盘/系统信息采集、`outbox\` 递归上传、最小化全屏 GDI BMP 截图（Win9x 位深降级）与 `screen.capture` 能力（共 10 项）。
    - 宿主新增 `POST /upload?name=...` 设备主动上传、`/chat` 受控 `attachments`（仅 `pulls/<device_id>/` 内普通文件、≤16、tier 大小与 SHA-256 校验）与 `screenshot` 标记；原生桥新增 `retro_screenshot`，二次校验附件并对 BMP 做 PNG 转码、base64 入 `ctx.attachments` 生成多模态 image block。
    - 构建：`build.bat client`/`clienttest` **0 warnings / 0 errors**，`--mt-selftest` = `hooks=1 heap=0`；回归 **Phase 1/2/3/4 = 367/51/515/165（1098 项），0 失败**；Gate 1 打回 4 项 Major + BI_BITFIELDS 建议项均已修复并复验。
    - **部署/重载提示**：客户端替换 `dsh98.exe` 后需保留 `dsh98_client.ini`、`inbox\`、`outbox\`；重启 daemon 使 `/upload?name=` 与 `/chat` 附件校验生效；修改 `index.js` 后重启 DSH（或热重载插件）使 `retro_screenshot` 与多模态附件生效。
    - **未生成 `release/` 发行包、未做 Win98/XP 实机复测**；下一步为独立审查 + 真机验收（Win98 SE/XP 的驱动/蓝屏/磁盘采集、最小化截图 BMP、2 MiB 降位深与多模态识别）。

### 后续可选（不阻塞交付）

- 远程桌面画面流与多设备批量编排仍按 v2 规划，不在 v1.4.0 范围内；不要擅自扩充。
- v1.4.0 已交付 `.part` 断点续传、`outbox\` 主动上传与 `fs.pull` 受控回传；不再作为后续候选。

### 维护提醒

- 修改 `dsh98_native_plugin/index.js` 后需重启 DSH 以加载新模块代际；仅改 Python/客户端不必重启插件。
- 插件安装使用 `link:` 目录，仓库文件即生效；卸载插件不会删除 daemon 数据与已配对设备。
- 不创建独立状态源；设备/任务状态只经 daemon。
- 不放宽 `fs.push`：客户端能力集为 10 项（v1.4.0 M2 含 `proc.list` / `diag.logs` / `fs.pull` / `screen.capture`），host 拒绝未声明能力是预期行为。
- 不把 `DEEPSEEK_API_KEY` 写进仓库或测试脚本；原生路径不再需要它。
