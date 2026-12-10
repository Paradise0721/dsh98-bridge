# Release Readiness Report - dsh98-bridge v1.1.0

Date: 2026-12-10  
Repository: `<repo>`  
Package: `dsh98-bridge` (SPDX: `MIT`)

This report covers the v1.1.0 long-text upgrade (CRLF fidelity, spill-to-file,
16 KB pager), the refreshed release artifacts, and the earlier v1.0.1/v1.0.0
history.

## 0. v1.1.0 delta (2026-12-10)

| Change | Detail |
|---|---|
| Model output budget | The chat bridge raises `maxTokens` from 1200 to 4096 (per turn) and extends the overall turn budget to 100 s; the system prompt now asks for plain-text terminal formatting (blank-line paragraphs, numbered or dash lists, no Markdown tables/backticks). |
| Chat request size | daemon `MAX_CHAT_CHARS` 4,000 → 32,768 characters; `chat_timeout` 90 → 110 s; client chat input 4,096 → 32,768 bytes (EDIT limit 32,767), so a long paste is sent whole. |
| Newline fidelity | Replies are normalised to CRLF before display/save; lone `\r` and lone `\n` both become `\r\n`, blank lines and tabs survive. `gbk_chunk_length()` now refuses to cut between `\r` and `\n` as well as inside a GBK pair. |
| Spill to file | A reply above 3,000 GBK bytes is written in 8 KB chunks to `inbox\chat_YYYYMMDD_HHMMSS.txt` (GBK + CRLF, `.part` → `MoveFileA`), and the run log receives only a 3,000-byte preview plus the file name and byte count. |
| Anti-stall logging | Batch log appends are wrapped in `WM_SETREDRAW(FALSE/TRUE)`; the main EDIT never receives a multi-megabyte reply. |
| Full-text reader | A **查看全文** button opens a read-only Win32 window that pages the newest `inbox\chat_*.txt` at 16 KB per page (GBK + CRLF aligned), with 上一页 / 下一页 / 打开文件. Even a 100,000-character reply renders at most 16 KB per page. |
| Versions | Root/compat manifests, `DAEMON_VERSION`, client constant and resource version moved to `1.1.0` / `1.1.0.0`. |
| Acceptance | Phase 1–4 = **112/51/214/75, 0 failed**; Phase 3 adds paragraph-CRLF, spill-file integrity, 16 KB page-boundary and 640×480 layout assertions. |

### v1.0.1 history (2026-12-10)

`state_log_text` removed the 512-byte line cap, chat input grew to 4096 bytes,
window bounds followed `SPI_GETWORKAREA`, and queued chat replies were logged.
Phase 3 was 186 checks, 0 failed.

## 1. Repository normalization

| Item | Status |
|---|---|
| Root `package.json` | Added. `name=dsh98-bridge`, `version=1.1.0`, `license=MIT`, `repository`, `dsh.bundle.patch=./cordis.patch.yml`, `dsh.client`, root `exports`/`files` |
| Root `cordis.patch.yml` | Added. Inserts `id: dsh98-bridge`, `name: dsh98-bridge` |
| Root `LICENSE` | Added, MIT, matches `package.json` SPDX |
| Root `.gitignore` | Added: `*.exe`, `*.obj`, `*.res`, `*.dll`, `build/`, `dist/`, `release/`, `tools/watcom/`, `__pycache__/`, `*.pyc`, `*.secret`, `dsh_bridge.json`, `dsh98_client.ini`, `security.json`, `tasks.json`, `daemon.json`, `audit.log`, `*.log`, secrets, caches |
| Root `README.md` | Rewritten in Chinese + English with architecture, install (marketplace / Git / release / build), requirements, ports, permissions, security boundary, and test commands |
| Plugin source layout | Root manifest points to `dsh98_native_plugin/index.js`, `client.js`, `locale/*.json`, `icon.svg`, and `docs/DETAIL.md`; Python backend stays in `dsh98_plugin/` |
| Duplicate manifests | `dsh98_native_plugin/package.json` and `dsh98_native_plugin/cordis.patch.yml` remain only as a local Junction compatibility entry; they are **excluded** from the release plugin zip |
| Locale detail | `meta.detail` removed from both locales; the plugin detail page now falls back to the bilingual README, matching DSH detail-document rules |

## 2. Privacy and security pre-scan

Removed or replaced across the repository:

- local LAN test IPs (`192.168.3.196`, `192.168.3.205`) replaced with documentation
  ranges (`192.0.2.10`, `192.0.2.50`);
- local user paths (`C:\Users\<user>\...`) replaced with `%USERPROFILE%`,
  `%LOCALAPPDATA%`, `python`, or `<repo>`;
- real device IDs and host names replaced with `dev-...` / `WIN98-VM`;
- the test file SHA-256 in the acceptance report replaced with `<sha256>`;
- `dsh_mcp_config.json` and `dsh98_mcp_bundle` genericized to `python` and relative
  paths (historical MCP example, not part of the native plugin release);
- ad-hoc verification scripts under `build/` (which contained the local repo path)
  were removed.

Scan result: **no hardcoded personal paths, local LAN IPs, test tokens, API keys,
Bearer tokens, or device tokens remain in tracked source/config/docs.**

Git note: this directory now has a `.git` repository (initial commit `05b2f7f`,
`origin` = `https://github.com/Paradise0721/dsh98-bridge.git`), but no `git`
executable is installed on this machine. `.gitignore` excludes binaries,
build/toolchain caches, `release/`, runtime state, and credentials; run the
commit/push steps below on a machine with Git for Windows.

## 3. Verification

| Check | Result |
|---|---|
| `cmd /c build.bat client` | 0 warnings / 0 errors; `client/dsh98.exe` 90,624 bytes |
| `python tools/test_phase1.py` | **112 checks, 0 failed** |
| `python tools/test_phase2.py` | **51 checks, 0 failed** |
| `python tools/test_phase3.py` | **214 checks, 0 failed** (CRLF, spill, 16 KB pager) |
| `python tools/test_phase4.py` | **75 checks, 0 failed** |
| Local DSH plugin (current session) | plugin active from the repository-root manifest (`link:D:/DSH98`); `/dsh98/status` HTTP 200; tools registered; daemon healthy |
| Root manifest package resolution | `import('dsh98-bridge')` from the profile resolves `apply`/`inject`; `dsh98-bridge/client`, `locale/en.json`, and `icon` resolve to the expected files |
| Release plugin zip standalone resolution | extracted zip + a fresh `node_modules/dsh98-bridge` Junction resolves `apply`, `inject`, client, locale and icon without the nested compatibility manifest |
| Release zips | contents validated; no `.exe` in plugin zip; GBK instruction file decodes strictly and uses CRLF |

### Local root-mount status (completed)

The one-time cache migration is done: the local Desktop profile now depends on
`link:D:/DSH98` (repository root) and the plugin row is `active`. Other machines
installing from this release zip use the root manifest directly and do not need
the workaround; only an existing v1.0.0 local install that still points at
`dsh98_native_plugin/` needs a DSH restart before re-adding the repository root.

## 4. Release artifacts

`release/` is ignored by Git and must be uploaded as GitHub Release assets.

| File | Contents | Size | SHA-256 |
|---|---|---|---|
| `dsh98-client-win98-xp-v1.1.0.zip` | `dsh98.exe`, GBK `使用说明_Win98_XP.txt`, `LICENSE` | 53,988 bytes | `57a6dc890c5251a86aa3a938705639f5fdd093e0c855bd934e786de1cee43691` |
| `dsh98-bridge-plugin-v1.1.0.zip` | root manifest/patch/README/LICENSE, full Windows 98 desktop screenshot, Host/Client JS, locales, icon, detail, Python daemon/GUI source | 428,069 bytes | `c1cea433ff4892e9310e73ab85088cb3dc9765ffc8c6815158d4a1011e9c19d5` |
| `SHA256SUMS.txt` | checksums of both zips and the client exe | 282 bytes | — |

Client exe SHA-256: `d1487b80cadf66e299eaf7bef1c1a7a852ce1804469ee8986d006c15c2a0c539`.

The client zip contains the current zero-dependency GUI build and the GBK
instruction file; the plugin zip contains **no** `.exe`, `.obj`, `.res`, `.dll`,
`.pyc`, build output, test harness, or MCP development residue.

## 5. GitHub push and release steps

`git` is not installed here; run these on a machine with Git for Windows:

```powershell
cd <repo>
git add .
git commit -m "feat: dsh98-bridge v1.1.0 long-text pager"
git push origin main

git tag -a v1.1.0 -m "dsh98-bridge v1.1.0"
git push origin v1.1.0
```

Then on GitHub **Releases → Draft a new release**:

1. choose tag `v1.1.0`, title `dsh98-bridge v1.1.0`;
2. upload `release/dsh98-client-win98-xp-v1.1.0.zip` and
   `release/dsh98-bridge-plugin-v1.1.0.zip`;
3. paste the relevant sections of this report as release notes;
4. publish.

If your GitHub owner/repository is not `Paradise0721/dsh98-bridge`, update the
`repository`, `homepage`, and `bugs` URLs in `package.json`, plus the clone URL in
`README.md`, before pushing.

## 6. dsh.so / dshplugins submission checklist

Requirements gathered from the public submission pages:

- public GitHub repository, accurate description, README with install instructions;
- open-source license with a recognizable SPDX identifier (**MIT** here);
- valid `package.json` with `dsh.bundle` (root-level here);
- scannable source (JS/TS/Python), no docs-only or empty repo;
- security scan passes: no hardcoded secrets, exfiltration endpoints, destructive
  operations, or mining; warnings need manual review;
- recommend the `dsh-plugin` GitHub topic;
- submit at <https://www.dsh.so/zh/submit> (English: <https://www.dsh.so/submit>);
- dshplugins.ai checks `dsh.bundle`, README, and license at
  <https://dshplugins.ai/submit>.

Pre-submission checklist:

- [x] root `package.json` with `dsh.bundle.patch` and `dsh.client`
- [x] MIT `LICENSE` and `license` field
- [x] bilingual README with install, usage, permissions, security boundary
- [x] release tag/assets prepared (`v1.1.0`)
- [x] no secrets, personal paths, or private LAN IPs in source
- [x] regression tests green (112 / 51 / 167 / 75)
- [ ] push to GitHub and make the repository public
- [ ] optional: add the `dsh-plugin` topic and repository description
- [ ] run the marketplace security scanner and address warning-level findings
- [ ] submit the repository URL and choose the **DSH-98 Bridge** listing metadata

## 7. Known limitations / follow-ups

- A one-time DSH restart is required to switch the local profile from the cached
  compatibility package directory to the root manifest; new installs from the
  release zip do not have this issue.
- Marketplace rendering of the plugin detail page/icon remains to be checked in the
  marketplace UI; local resource paths were validated.
- The historical MCP adapter (`dsh98_plugin/mcp_server.py`,
  `dsh98_mcp_bundle/`, `dsh_mcp_config.json`) is retained in the repository for
  Phase 2 tests and is **not** part of the native plugin release zip.
- Windows 98/XP client behavior is still validated by the C89 harness and the real
  device; replace the device client from the new release zip for the latest fixes.
