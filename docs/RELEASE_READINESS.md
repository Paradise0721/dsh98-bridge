# Release Readiness Report - dsh98-bridge v1.4.0

Date: 2026-12-15
Repository: `<repo>`
Package: `dsh98-bridge` (SPDX: `MIT`)

This report covers the **v1.4.0** release: resumable transfers over HTTP 206,
controlled device→host uploads (`fs.pull` and `outbox\`), the local zero-cost
toolbox (1–8), minimised GDI screenshots with multimodal image analysis,
two-end sensitive-information redaction, and a 10-capability client. The final
build passed the two real-machine gates on Windows XP SP3 and Windows 98 SE
4.10.2222. The release assets, README and screenshots were rebuilt for this
version; no source code was changed for the packaging pass.

## 0. v1.4.0 delta (2026-12-15)

| Area | Detail |
|---|---|
| Runtime client | The same `dsh98.exe` (162,304 bytes, C89 / GBK / Win32 GUI / Winsock 1.1) probes `GetVersion()` at startup: Win9x (including Win98 SE / Me) stays on the fallback tier; NT 5.x (Windows 2000 / XP) selects the enhanced tier (`os_tier=nt5`). |
| Resumable host→device transfer | `file.download` discovers `inbox\*.part`, streams the existing prefix at 8,192 bytes, and sends `resume_offset` + `resume_crc32`. The daemon returns HTTP 206 + `X-Resume-Accepted: 1` on a prefix match, or 409 on a conflict; the client truncates and restarts from zero. Chunks remain 256 KiB, with per-chunk CRC32 and whole-file SHA-256/CRC32 checks. |
| Device→host upload | `outbox\` files are uploaded with 256 KiB `POST /upload` chunks and atomic rename. `fs.pull` reads one controlled file from `share\` or `inbox\`. Limits: 25 MiB on nt5, strictly 2 MiB on win9x. |
| Local toolbox | The client adds a native **Toolbox** button. Clicking it only arms the local menu; `1`–`8` run local pipelines and `0` cancels. `1` driver check, `2` blue-screen screening, `3` disk-cleanup advice and `4` system info are read-only local collections; `5`/`7` upload only; `6`/`8` upload and then call the model; `7`/`8` minimise the client, capture the full screen with GDI, and restore it. No file is deleted. |
| Screenshot + multimodal | `screen.capture` is now a declared capability (10 total) and `retro_screenshot` is a native tool. BMP screenshots (8/16/24/32-bit BI_RGB, 16/32-bit BI_BITFIELDS) are converted to true-colour RGB PNG on the host and injected as DSH multimodal content. Win9x downgrades 24-bit captures over 1.8 MiB to 16-bit, then 8-bit if needed, to stay under 2 MiB. |
| Attachments | `/chat` accepts at most 16 attachments, only regular files under `<data_dir>/pulls/<device_id>/`, checked by resolved path, device tier and SHA-256. `screenshot=true` without an image is rejected. |
| Redaction | Both the client and the Tkinter management view have **Hide sensitive info**. It masks host IPs, pairing codes, device ids/names, tokens and host user paths in logs, the 16 KB reader, archives and exported Markdown. On-disk data and background traffic stay real. |
| Native tools | `retro_status`, `retro_exec`, `retro_push_file`, `retro_processes`, `retro_diagnose`, `retro_session_context`, `retro_pull_file`, `retro_screenshot`. |
| Capabilities | 10: `sys.info`, `fs.list`, `fs.read`, `file.download`, `chat`, `diag.snapshot`, `proc.list`, `diag.logs`, `fs.pull`, `screen.capture`. `fs.push` is still absent. |

### 0.1 Audit history (final state)

The v1.4.0 work went through Milestone 1 (resume, `fs.pull`, local-path
isolation, `/dl` 206 semantics), Milestone 2 (toolbox, screenshots, multimodal
attachments) and two real-machine gates. The final Gate 2 re-acceptance after
the `Problem != 0` PnP filtering fix passed on both Windows XP SP3 and Windows
98 SE; no blocker or major item remained open at release preparation time.

## 1. Repository normalization

| Item | Status |
|---|---|
| Root `package.json` | `name=dsh98-bridge`, `version=1.4.0`, `license=MIT`, `dsh.bundle.patch=./cordis.patch.yml`, `dsh.client`; `files` now includes `assets/*.png` so plugin packages carry every README screenshot |
| Root `cordis.patch.yml` | Inserts `id: dsh98-bridge` |
| Root `LICENSE` | MIT, matches the `package.json` SPDX |
| Root `.gitignore` | Ignores `*.exe`/`*.obj`/`*.res`/`*.pdb`/`*.pyc`, `build/`, `dist/`, `release/`, `tools/watcom/`, runtime state and caches |
| Duplicate manifests | `dsh98_native_plugin/package.json` / `cordis.patch.yml` remain only as a local Junction compatibility entry and are **excluded** from the release plugin zip |
| Documentation archive | `docs/` holds `HANDOFF.md`, the Phase 3/4 and plugin acceptance reports and this report; none is part of a release zip |

## 2. Acceptance gates

| Gate | Result |
|---|---|
| `cmd /c build.bat client` | **0 warnings / 0 errors**; `client/dsh98.exe` = 162,304 bytes, PE32 GUI (`subsystem=2`, `machine=0x014c`) |
| `cmd /c build.bat clienttest` | 0 warnings / 0 errors |
| Self-tests | `--mt-selftest` = `hooks=1 heap=0`; `--path-selftest` = `ok=1`; `--pnp-selftest` = 7/7 |
| Source encoding | `client/main.c` strict GBK CP936, no BOM, ANSI C89 |
| `python tests/test_phase1.py` | **367 checks, 0 failed** |
| `python tests/test_phase2.py` | **51 checks, 0 failed** |
| `python tests/test_phase3.py` | **553 checks, 0 failed** |
| `python tests/test_phase4.py` | **165 checks, 0 failed** |
| Total | **1,136 checks, 0 failed** |

Final client executable: `client/dsh98.exe`, 162,304 bytes, SHA-256
`220649674604227ce131552bce6a1ede816eb56d5a79764c840a13da5edcf90c`.

## 3. Real-machine acceptance (v1.4.0)

Both devices ran the same final 162,304-byte client. Web/VMware tools were used
only to drive and capture the real machines; the devices were not modified by
the release packaging pass. The M2 Gate 2 pass validated the `[2]`–`[8]` flows,
resume and multimodal analysis on both machines; the final Gate 2 re-acceptance
after the PnP-filter fix re-verified `[1]`, the 10 capabilities and client
survival on both. The tables below summarize the complete v1.4.0 acceptance
record.

### Windows XP SP3 (5.1.2600, 2 GB RAM, ACP 936, `os_tier=nt5`)

| Check | Result |
|---|---|
| Capabilities / client | 10 capabilities; `dsh98.exe` SHA-256 matches the final build; process alive |
| Toolbox `[1]` | Only the real Serial device reported (Code 24, `problem=24`, status `0x1803401`); the seven normal `Problem=0` PnP entries are no longer reported |
| Toolbox `[2]`–`[4]` | Event-log / Minidump screening, disk-usage scan and system-info collection all return; model analyses were produced |
| Toolbox `[5]` / `[6]` | `[5]` uploaded 18 outbox files without calling `/chat`; `[6]` uploaded 18, attached the first 16 and explicitly noted the remaining 2 |
| Screenshot `[7]` / `[8]` | 24-bit BMP, 2,359,350 bytes; the model received the converted PNG and read Notepad markers and desktop content; `retro_screenshot` completed in 1.8 s |
| Resume | 34-byte file, 22 MiB normal transfer and 22 MiB with a 5 MiB `.part` all `verified=true`; `.part` removed; SHA-256 matches |
| Showcase (this pass) | Toolbox `[1]` local 204-byte collection followed by the model's Code 24 analysis; screenshot `assets/xp-v140-toolbox.png` |

### Windows 98 SE 4.10.2222 (512 MB RAM, 40,944 MB disk, ACP 936, `os_tier=win9x`)

| Check | Result |
|---|---|
| Capabilities / client | 10 capabilities; `dsh98.exe` SHA-256 matches the final build; process alive |
| Toolbox `[1]` | No abnormal PnP devices (`Problem=0`); only real `BOOTLOG.TXT` load-failure records; `setupapi.dll` / `cfgmgr32.dll` loaded dynamically without crashes |
| Screenshot `[7]` / `[8]` | Automatic 16-bit BMP, 1,572,918 bytes (≤2 MiB); the model read Notepad markers and desktop content; 10 repeated `[7]` cycles kept the client alive with about 0.4 MB memory fluctuation |
| Resume | 34-byte file and 1 MiB with a 300 KB `.part` both `verified=true`; SHA-256 matches; `.part` removed |
| Console-window proof | `WINOA386.MOD` peak 0 across process samples and screen captures |
| Showcase (this pass) | Toolbox `1`–`8` menu and Toolbox-mode status; menu opening makes no network request; screenshot `assets/win98-v140-toolbox.png` |

Windows 2000 shares the `nt5` tier and was not separately included in the final
two-machine showcase; the released tier logic and limits are shared with XP.

## 4. Release assets

| File | Contents | Size | SHA-256 |
|---|---|---|---|
| `dsh98-client-win98-xp-v1.4.0.zip` | `dsh98.exe`, GBK/CRLF `使用说明_Win98_XP.txt` (6,459 bytes), `LICENSE` | 96,411 bytes | `ad94435261191fbebe18dbb3e59508a8856da1045c51c45b427bb7f42ea588c3` |
| `dsh98-bridge-plugin-v1.4.0.zip` | Root manifest/patch/README/LICENSE, native plugin JS/locales/icon/detail, Python daemon/GUI source, and all 10 PNG screenshots (25 entries) | 2,465,495 bytes | `86c39b311e15eb9af6f43ab08777248ba538b6a2350603ca38aeafd43a92f200` |
| `SHA256SUMS.txt` | Checksums of both zips and `client/dsh98.exe` | - | - |

Client executable: `client/dsh98.exe`, 162,304 bytes, SHA-256
`220649674604227ce131552bce6a1ede816eb56d5a79764c840a13da5edcf90c`.

Verification performed on the packaged artifacts: zip integrity `testzip()` =
OK; the plugin zip contains no `.exe`/`.obj`/`.res`/`.pyc`/`.part`/`.ini`/`.log`,
no `tests/`, `build/`, `tools/`, `docs/`, `release/`, `client/` or nested
compatibility manifest; the packaged `package.json` reports `1.4.0`; the
packaged README matches the repository README; every referenced v1.4.0/v1.3.0/v1.2.0
screenshot is present; and a privacy scan of every text entry (plus the client
usage text) found **0** hits for local user names, repository paths, private LAN
IPv4 addresses, real device ids, 64-hex tokens or API-key-like strings.

### 4.1 v1.4.0 demo screenshots (2026-12-15)

Both screenshots are `vmrun captureScreen` output at 1024×768 with the client's
**Hide sensitive info** mode on; no post-processing blur was applied.

| Asset | VM / scene | Size |
|---|---|---|
| `assets/xp-v140-toolbox.png` | Windows XP SP3, `os_tier=nt5`: Toolbox `[1]` local collection and the model's Code 24 analysis | 160,401 B |
| `assets/win98-v140-toolbox.png` | Windows 98 SE 4.10.2222, `os_tier=win9x`: Toolbox `1`–`8` menu and Toolbox-mode status | 267,198 B |

The simplified bilingual `README.md` embeds both new screenshots and the seven
existing valid screenshots (v1.3.0 and v1.2.0) with relative `assets/...` paths.
The release plugin zip now includes the screenshots as well, unlike the v1.3.0
zip, which predated its screenshot update.

## 5. Publish steps

```bash
git add -A
git commit -m "docs: prepare v1.4.0 release docs, screenshots and assets"
git tag -a v1.4.0 -m "dsh98-bridge v1.4.0"
git push origin v1.4.0
```

Then, on GitHub:

1. choose tag `v1.4.0`, title `dsh98-bridge v1.4.0`;
2. upload `release/dsh98-client-win98-xp-v1.4.0.zip` and
   `release/dsh98-bridge-plugin-v1.4.0.zip`;
3. include `release/SHA256SUMS.txt` contents in the release notes.

`release/` is git-ignored, so the assets are uploaded manually. These git steps
were **not** executed by the release-preparation pass; the repository owner
reviews and commits them in GitHub Desktop.

## 6. Checklist

- [x] root `package.json` with `dsh.bundle.patch` and `dsh.client` (version 1.4.0)
- [x] `client/main.c` strict GBK/C89, 0 warnings
- [x] 1,136 automated checks green (367/51/553/165)
- [x] real Windows 98 SE acceptance (10 capabilities, stable screenshot loops)
- [x] real Windows XP SP3 acceptance (10 capabilities, resume and multimodal flows)
- [x] README simplified to v1.4.0 and new + existing screenshots embedded
- [x] release assets built, checksummed and privacy-scanned
- [x] release tag/assets prepared (`v1.4.0`)
- [x] no git commit or push performed by the release-preparation pass

## 7. Known limits

- The client declares exactly 10 capabilities and never `fs.push`; the host
  rejects undeclared capabilities with `OP_NOT_CAPABLE` by design.
- `diag.logs` is bounded (64 reads / 8 s / 6 KB) and may return a partial view
  of a very large event log to keep the polling loop responsive.
- Win98 builds have no DPAPI, so `dsh98_client.ini` stores the device token in
  plain text inside the client folder; the daemon stores only its SHA-256.
- Multimodal image injection supports BMP 8/16/24/32-bit BI_RGB and 16/32-bit
  BI_BITFIELDS decoded to true-colour RGB PNG; compressed BMP variants are not
  supported.
- The local toolbox is diagnostic and read-only. It never deletes files, and a
  Win9x screenshot may be downsampled to fit the 2 MiB device limit.
