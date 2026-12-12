# Release Readiness Report - dsh98-bridge v1.3.0

Date: 2026-12-12
Repository: `<repo>`
Package: `dsh98-bridge` (SPDX: `MIT`)

This report covers the **v1.3.0** release: single-binary runtime OS adaptation
(Win98 fallback tier vs Win2K/XP enhanced tier), streaming 8 KB writes with
256 KB ranged downloads up to 25 MiB, two new read-only troubleshooting
capabilities (`proc.list`, `diag.logs`), tool-memory in the session store and
three new native tools. It also records the independent audit that rejected the
first v1.3.0 build and the re-acceptance of the fixed build on real Windows 98 SE
and Windows XP virtual machines.

## 0. v1.3.0 delta (2026-12-12)

| Change | Detail |
|---|---|
| Runtime OS adaptation | `detect_runtime_os()` probes `GetVersion()`: 9x (bit31 set) or NT major < 5 stays on `win9x`; NT 5.0/5.1/5.2 selects `nt5`. One binary, no separate builds. `os_tier` and the runtime mode are reported by the startup log, `/pair`, `/register`, `sys.info` and `diag.snapshot`. |
| Adaptive limits | Reply preview/spill 3,000 -> 16,000 bytes, log EDIT limit 64 KB -> 1 MB, task history 100 -> 200 rows. Win98 keeps the frozen 3,000 / 64 KB / 100 values. |
| Streaming transfer | `file.download` no longer allocates `Content-Length` bytes: fixed 8,192-byte `recv()` loop, incremental CRC32/SHA-256, `inbox\*.part` + `MoveFileA`; large files are pulled in 256 KB `offset`/`len` ranges and every chunk is verified against `X-Chunk-CRC32`, `X-Content-Size` and the whole-file digest. |
| Tiered ceilings | nt5 devices may receive 25 MiB (26,214,400 B) with 180 s transfer/poll budgets; win9x or an unreported tier is strictly 2 MiB. Folder pushes are zipped (`ZIP_DEFLATED`) by `/ipc/zipdir`. |
| Read-only troubleshooting | `proc.list` (ToolHelp32 + main window title, <= 4 KB) and `diag.logs` (NT5 Application/System event log + `ipconfig /all`; Win9x `BOOTLOG.TXT`/`FAULTLOG.TXT` + local IP, <= 6 KB). Event-log APIs are resolved through `GetModuleHandleA` + `GetProcAddress`, never statically imported. |
| Tool memory | `SessionStore` keeps a <= 300-character summary per tool call, injects `[工具记录]` into history and the system prompt requires a file summary after push/download tools. |
| Native tools | `retro_processes`, `retro_diagnose`, `retro_session_context`; `plugin_gui.py` gained a "copy diagnostic prompt" button (IPC-only, pure view). |

### 0.1 Audit round: REJECT then fix (2026-12-12)

An independent reviewer audited the first v1.3.0 build and rejected it. Three
blocking defects were found and fixed:

| ID | Defect | Fix |
|---|---|---|
| B1 | `dl_stream_request()` used a 4,096-byte header buffer against an 8,192-byte `recv()` buffer, so any first segment carrying header **and** body was misread as "下载响应头过大" and aborted. Real Win98 failed every transfer of three or more chunks (300 KB passed, 700 KB / 1.8 MiB failed). | `headers[DSH98_DOWNLOAD_BUF]`, header block parsed only up to `\r\n\r\n`, and the coalesced body bytes are consumed through one shared `dl_consume_body()` helper. Regression now performs a real 900 KiB (4-chunk) end-to-end download. |
| B2 | `run_comspec_command()` passed creation flags `0` (only `SW_HIDE`), and `diag.logs` also ran `ipconfig` on the win9x branch. On real Win98 the call created a `WINOA386.MOD` DOS box (observed 1 -> 2 during the call). | `creation_flags = runtime_is_nt5() ? CREATE_NO_WINDOW : 0`; the win9x branch never invokes COMSPEC/ipconfig and reports only the `gethostbyname()` address plus BOOTLOG/FAULTLOG. |
| B3 | The event-log read loop had no hard cap: only per-record counters bound it, so a long log could pin the worker thread. | 64 `ReadEventLogA` calls and 8,000 ms wall-clock cap (outer and inner loop), plus `bounded_strlen()` bounded by `record->Length` / `StringOffset`. |

Medium items fixed in the same round: progress percentage overflow above
20.48 MiB (now KB-based and clamped), `/ipc/tasks` tier bypass by omitting
`payload.size` (the staged file size is now authoritative), three-way consistent
`os_tier` defaulting (`plugin_gui.py` matched to daemon/`index.js`),
`proc.list` basename + signed PID + finalised `bytes`/`truncated`, tiered
`downloadBuffer` timeout, `/ipc/zipdir` per-device limit, and
`/ipc/share/delete` cleanup on over-limit/failed enqueues.

## 1. Repository normalization

| Item | Status |
|---|---|
| Root `package.json` | `name=dsh98-bridge`, `version=1.3.0`, `license=MIT`, `repository`, `dsh.bundle.patch=./cordis.patch.yml`, `dsh.client` |
| Root `cordis.patch.yml` | Inserts `id: dsh98-bridge` |
| Root `LICENSE` | MIT, matches the `package.json` SPDX |
| Root `.gitignore` | Ignores `*.exe`/`*.obj`/`*.res`/`*.pdb`/`*.pyc`, `build/`, `dist/`, `release/`, `tools/watcom/`, runtime state and caches |
| Duplicate manifests | `dsh98_native_plugin/package.json` / `cordis.patch.yml` remain only as a local Junction compatibility entry and are **excluded** from the release plugin zip |
| Documentation archive | `docs/` holds `HANDOFF.md`, the Phase 3/4 and plugin acceptance reports and this report; none is part of a release zip |

## 2. Acceptance gates

| Gate | Result |
|---|---|
| `cmd /c build.bat client` | **0 warnings / 0 errors**; `client/dsh98.exe` = 127,488 bytes, PE32 GUI (`subsystem=2`, `machine=0x014c`) |
| `cmd /c build.bat clienttest` | 0 warnings / 0 errors |
| PE imports | no static `OpenEventLogA`/`ReadEventLogA`/`CloseEventLog`; no `WS2_32`; `GetProcAddress` present |
| `dsh98_clienttest.exe --mt-selftest` | `hooks=1 heap=0 threads=4 rounds=6000 errors=0` |
| `--hash-selftest` | SHA-256 / CRC32 known vectors match `hashlib` / `zlib` |
| Source encoding | `client/main.c` strict GBK, no BOM, no `//`, no C99 types, 0 GBK trailing-`0x5C` hazards |
| `python tests/test_phase1.py` | **286 checks, 0 failed** |
| `python tests/test_phase2.py` | **51 checks, 0 failed** |
| `python tests/test_phase3.py` | **412 checks, 0 failed** (includes the real 900 KiB multi-chunk download) |
| `python tests/test_phase4.py` | **165 checks, 0 failed** |
| Total | **914 checks, 0 failed** |

## 3. Real-machine acceptance (v1.3.0)

Both devices ran the same 127,488-byte `client/dsh98.exe` build under test.

### Windows 98 SE 4.10.2222 (512 MB RAM, 40,944 MB disk, ACP 936)

| Check | Result |
|---|---|
| Tier detection | `os_tier=win9x`, `Win98/9x 保底模式`, 8 capabilities |
| Download 700 KB (3 chunks) | `COMPLETED`, `verified=true`, SHA-256 matches |
| Download 1.8 MiB (8 chunks) | `COMPLETED`, `verified=true`, SHA-256 matches |
| 2.5 MiB push | correctly rejected (`maximum is 2097152 bytes`) |
| `/ipc/tasks` tier bypass | rejected without `size` and with an understated `size` (`SIZE_INVALID`) |
| `diag.logs` | 6 calls, 0.43-0.49 s each, 1,613 bytes, 9 BOOTLOG LoadFail entries, network field = local IP only (no ipconfig) |
| Console-window proof | 10 process samples + 10 screen captures during the calls: peak `WINOA386.MOD` = **0**, peak `COMMAND.COM` = **0**; frame shows a clean desktop |
| Mixed stress | 195.7 s, **80 cycles, 80 COMPLETED, 0 failures**; 14 `file.download` tasks all `verified=true`; `proc.list`/`diag.logs`/`sys.info`/`chat` interleaved |
| Minimise/restore | 20 cycles via an in-guest `ShowWindow` helper; client alive in all 26 samples, 0 crashes |
| `proc.list` shape | basenames (`KERNEL32.DLL`, `VMWARESERVICE.EXE`), signed PIDs (`-1051085`), 857 bytes |

### Windows XP Professional SP3 (5.1.2600, 2 GB RAM, ACP 936)

| Check | Result |
|---|---|
| Tier detection | `os_tier=nt5`, `Win2K/XP 增强模式`, log EDIT limit 1048576 bytes, reply preview 16000 bytes, 8 capabilities |
| 22 MiB push | `COMPLETED` in 2.0-2.14 s (~88 x 256 KB chunks), `size=23,068,672`, `verified=true` |
| Byte identity | delivered file copied back: 23,068,672 bytes, SHA-256 `548f57b0...7a59c4` and CRC32 `5c3f7aa5` both match the source |
| Progress percentage | captured `正在接收: probe-22MiB.bin (21.2/22.0 MB - 96%)` - past the old 20.48 MiB overflow point, no wrap; task end immediately restores `(待处理任务 0)` |
| `diag.logs` | 4 calls, 0.93-1.00 s each, 3,142 bytes; `network` contains real `ipconfig /all` output; 11 Application/System Error/Warning records with source, event id, timestamp and summary |
| Console-window proof | 136 screen grabs during the calls: max dark-area ratio **0.0037**, identical to the idle baseline - no console window ever appeared |
| `proc.list` | 25 processes, basenames, positive PIDs, 1,272 bytes |

## 4. Release assets

| File | Contents | Size | SHA-256 |
|---|---|---|---|
| `dsh98-client-win98-xp-v1.3.0.zip` | `dsh98.exe`, GBK/CRLF `使用说明_Win98_XP.txt`, `LICENSE` | 74,734 bytes | `280a53b4f2e16bf555f3cbcf0282b4f23d3db7caab4c7e01926389ab21792709` |
| `dsh98-bridge-plugin-v1.3.0.zip` | root manifest/patch/README/LICENSE, five Windows 98 demo screenshots, Host/Client JS, locales, icon, detail page, Python daemon/GUI source (20 entries) | 1,543,061 bytes | `0844d5226575a8a040fe112ea8eea9929d7b9809875bb85ab34b016af4b30e9a` |
| `SHA256SUMS.txt` | checksums of both zips and the client exe | 279 bytes | - |

Client executable: `client/dsh98.exe`, 127,488 bytes, SHA-256
`cb2163777e7b350df0cd9d4d148a19c61379a414aa97281b5be0658a71ec2665`.

Verification performed on the packaged artifacts: zip integrity `testzip()` =
OK, entry lists exactly as above (no `.exe`/`.obj`/`.res`/`.pyc`, no `build/`,
no `tests/`, no nested compatibility manifest), packaged `package.json` reports
`1.3.0`, and a privacy scan of every text entry found **0** hits for local user
names, repository paths, private LAN IPv4 addresses, real device ids, 64-hex
tokens or API keys.

### 4.1 v1.3.0 demo screenshots (2026-12-12)

Three new real-machine screenshots were captured with `vmrun captureScreen` on
GUI-started virtual machines running the same 127,488-byte client with the
client's **Hide sensitive info** mode enabled (no post-processing blur):

| Asset | VM / scene | Size |
|---|---|---|
| `assets/xp-v130-progress.png` | Windows XP SP3, `os_tier=nt5`: status bar `正在接收: v130-demo-22MiB.bin (17.0/22.0 MB - 77%)` during a 22 MiB ranged transfer | 148,270 B |
| `assets/win98-v130-diag.png` | Windows 98 SE, `os_tier=win9x`: `diag.logs` + `proc.list` + two chat turns; run log lists the 8 capabilities and a memory/disk health summary | 133,259 B |
| `assets/host-v130-companion.png` | Host Tkinter companion (redacted): both devices online (win98/winxp) and the **Copy diagnostic prompt** button | 212,845 B |

They are referenced by the bilingual **v1.3.0 live demo** section of `README.md`.
The screenshots are repository-only: the two release zips were **not rebuilt**
(their checksums above stay authoritative), so the plugin zip's bundled README
does not yet embed these three images. Include them the next time the plugin zip
is repackaged.

## 5. Publish steps

```bash
git add -A
git commit -m "feat: v1.3.0 runtime OS adaptation, 25 MiB transfers & read-only diagnostics"
git tag -a v1.3.0 -m "dsh98-bridge v1.3.0"
git push origin v1.3.0
```

Then, on GitHub:

1. choose tag `v1.3.0`, title `dsh98-bridge v1.3.0`;
2. upload `release/dsh98-client-win98-xp-v1.3.0.zip` and
   `release/dsh98-bridge-plugin-v1.3.0.zip`;
3. paste the release notes (see `docs/HANDOFF.md` section 0.3) and mention
   `SHA256SUMS.txt`.

`release/` is git-ignored, so the assets are uploaded manually.

## 6. Checklist

- [x] root `package.json` with `dsh.bundle.patch` and `dsh.client` (version 1.3.0)
- [x] `client/main.c` strict GBK/C89, 0 warnings
- [x] 914 automated checks green (286/51/412/165)
- [x] real Win98 SE acceptance (0 crashes, 80/80 stress cycles)
- [x] real Windows XP acceptance (22 MiB byte-identical, 0 console windows)
- [x] release assets built, checksummed and privacy-scanned
- [x] release tag/assets prepared (`v1.3.0`)

## 7. Known limits

- The client still declares exactly 8 capabilities and never `fs.push`; the host
  rejects undeclared capabilities with `OP_NOT_CAPABLE` by design.
- Cross-restart resume is out of scope for v1; a failed transfer restarts from
  `offset 0` within the same task.
- `diag.logs` is bounded (64 reads / 8 s / 6 KB) and may therefore return a
  partial view of a very large event log; this is intentional to keep the device
  polling loop responsive.
- Win98 builds have no DPAPI, so `dsh98_client.ini` stores the device token in
  plain text inside the client folder; the daemon stores only its SHA-256.
