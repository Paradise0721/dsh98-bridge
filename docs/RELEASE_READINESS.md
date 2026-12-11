# Release Readiness Report - dsh98-bridge v1.2.1

Date: 2026-12-11  
Repository: `<repo>`  
Package: `dsh98-bridge` (SPDX: `MIT`)

This report covers the **v1.2.1** release: the Open Watcom multithreaded CRT
heap-lock crash fix, the full-version alignment to `1.2.1`, the rebuilt client,
the refreshed release assets, and the final pre-push checks. The v1.2.0 feature
set (multi-turn sessions, conversation workspace, hide-sensitive mode) and the
earlier v1.0.0–v1.1.0 history are unchanged.

## 0. v1.2.1 delta (2026-12-11)

| Change | Detail |
|---|---|
| Field crash fix | `dsh98.exe` written against a real Windows XP SP3 machine crashed with `0xc0000005` at `0x00400000+0x0000df55` after concurrent `file.download` tasks, with the window minimised. The offset resolves to `__MemFree + 0x35` inside Watcom's near heap (`clib3r.lib`), i.e. the free-list unlink after heap-metadata corruption. |
| Root cause | The client uses `CreateThread` for its network worker but was linked without Watcom's multi-threaded CRT start-up record. `__AccessNHeap` / `__ReleaseNHeap` therefore stayed at the bare `RET` stub, so the UI timer (redaction/log-rebuild allocations) and the worker (`/poll` JSON/HTTP buffers) called `malloc/free` concurrently without locks. |
| Fix | `client/main.c` now references `_imthread` (the `imthread.obj` XI start-up record inside `clib3r.lib`); `__WinMain`'s `__InitRtns()` runs `__NTThreadInit_` → `__InitMultipleThread_` before any thread exists and installs the heap / stdio / TDList semaphores. `-bm` alone does **not** pull the record on this toolchain (measured), so the explicit reference is mandatory and documented in `AGENTS.md`. `WM_SIZE` also ignores `SIZE_MINIMIZED` for the main window and the pager. |
| Real-hardware validation | The v1.2.1 client was validated on a real **Windows XP SP3** machine (2 GB RAM) with long-running concurrent downloads while the window stayed minimised: **0 crashes**. |
| Versions | Root `package.json`, compatibility `dsh98_native_plugin/package.json`, `DAEMON_VERSION`, `DSH98_CLIENT_VERSION` and `client/dsh98.rc` are now all **1.2.1 / 1.2.1.0**; the client `User-Agent` is `DSH98-Client/1.2.1`. |
| Regression gate | New `dsh98_clienttest.exe --mt-selftest` asserts the CRT heap locks are installed (`hooks=1`) and a 4-thread `malloc/free` stress leaves `_heapchk()` at `_HEAPOK` (`heap=0`). Phase 3 also replays the crash scenario against the real GUI (hide-sensitive, two `file.download` tasks, six minimise/restore cycles, repeated `WM_TIMER` refreshes and idle `/poll` rounds). |
| Acceptance | Phase 1/2/3/4 = **241/51/373/161, 0 failed**; `build.bat client` and `build.bat clienttest` are 0 warnings / 0 errors. |

### v1.2.0 and earlier (unchanged)

v1.2.0 added the daemon-owned session store (multi-turn context), the Win98/XP
conversation workspace (new conversation / history archive / 16 KB pager), and
the two-sided **Hide sensitive info** mode. v1.1.0 added CRLF fidelity,
spill-to-file and the 16 KB pager; v1.0.1 fixed long-text logging and
`SPI_GETWORKAREA` bounds; v1.0.0 was the first packaged release.

## 1. Repository normalization

| Item | Status |
|---|---|
| Root `package.json` | `name=dsh98-bridge`, `version=1.2.1`, `license=MIT`, `repository`, `dsh.bundle.patch=./cordis.patch.yml`, `dsh.client`, root `exports`/`files` |
| Root `cordis.patch.yml` | Inserts `id: dsh98-bridge`, `name: dsh98-bridge` |
| Root `LICENSE` | MIT, matches `package.json` SPDX |
| Root `.gitignore` | Ignores `*.exe`, `*.obj`, `*.res`, `*.dll`, `*.pdb`, `*.pyc`, `build/`, `dist/`, `release/`, `tools/watcom/`, runtime state (`dsh98_client.ini`, `dsh_bridge.json`, `security.json`, `tasks.json`, `daemon.json`, `audit.log`, `*.log`) and caches |
| Root `README.md` | Bilingual; download asset name is `dsh98-client-win98-xp-v1.2.1.zip`; test counts 241/51/373/161 (826 total); new v1.2.1 stability section |
| Plugin source layout | Root manifest points to `dsh98_native_plugin/index.js`, `client.js`, `locale/*.json`, `icon.svg`, `docs/DETAIL.md`; Python backend stays in `dsh98_plugin/` |
| Duplicate manifests | `dsh98_native_plugin/package.json` / `cordis.patch.yml` remain only as a local Junction compatibility entry and are **excluded** from the release plugin zip |
| Locale detail | `meta.detail` is not in the locales; the plugin detail page falls back to the bilingual README |
| Documentation archive | `docs/` holds `HANDOFF.md`, both acceptance reports and this report; `docs/legacy_mcp/` keeps the historical MCP samples (`dsh_mcp_config.json`, `dsh98_mcp_bundle/`). None of them is part of a release zip |
| Test archive | `tests/` holds the four acceptance scripts, `fake_win98_device.py` and `verify_win98.c`; `tools/` keeps only `make_icon.py` and the portable Open Watcom toolchain. `build.bat verify` compiles `tests/verify_win98.c` into `build/verify_win98.exe` |

## 2. Privacy and security pre-scan

Scanned all tracked text sources/config/docs (excluding `.git/`, `build/`,
`release/`, `tools/watcom/`, binaries and images):

- **No** personal host paths, no `C:\Users\<real-name>` and no local repo path
  (the only `C:\Users\` occurrences are the redaction-rule literals in
  `client/main.c` / `plugin_gui.py`, the documentation of that rule, and
  synthetic `C:\Users\alice\` test fixtures; `C:\DSH98\` is the recommended
  *device-side* install directory).
- **No** private LAN IPs in tracked sources: test fixtures now use documentation
  ranges (`203.0.113.x`, `192.0.2.x`); only the historical v1.1.0 report quoted
  the old LAN IPs, and this report is now rewritten.
- **No** API keys, `Bearer` tokens, live device tokens or `DEEPSEEK_API_KEY`
  values. The only 64-hex strings in tracked files are release checksums in this
  report and synthetic test vectors.
- **No** real device IDs: fixtures use `dev-abc123` / `dev-...` placeholders.
- Temporary/debug artifacts removed: `clib3r.lst`, `__pycache__/*.pyc`,
  `build/` (recreated only by tests/builds); `client/inbox/` and
  `client/share/` are runtime folders ignored by Git.

Result: **no secrets, personal paths or private-network addresses remain in the
repository sources.**

## 3. Verification

| Check | Result |
|---|---|
| `cmd /c build.bat client` | 0 warnings / 0 errors → `client\dsh98.exe`, 110,080 bytes |
| `cmd /c build.bat clienttest` | 0 warnings / 0 errors → `build\dsh98_clienttest.exe` |
| `dsh98_clienttest.exe --mt-selftest` | `TESTMT hooks=1 heap=0 threads=4 rounds=6000 errors=0` |
| `dsh98_clienttest.exe --hash-selftest` | SHA-256 / CRC32 known vectors match `hashlib` / `zlib` |
| PE version resource | `1.2.1.0` present, no `1.2.0.0` string |
| Runtime heap locks (real GUI process) | `__AccessNHeap (0x0040f360) != __ReleaseNHeap (0x0040f370)` → real critical-section hooks |
| `python tests/test_phase1.py` | **241 checks, 0 failed** (`/health` reports `1.2.1`) |
| `python tests/test_phase2.py` | **51 checks, 0 failed** |
| `python tests/test_phase3.py` | **373 checks, 0 failed** (includes the v1.2.1 crash replay) |
| `python tests/test_phase4.py` | **161 checks, 0 failed** |
| Client zip | exactly `dsh98.exe`, `使用说明_Win98_XP.txt`, `LICENSE`; manual decodes strictly as GBK and is CRLF-only |
| Plugin zip | exactly 20 source/config/doc/image entries; no `.exe/.obj/.res/.dll/.pyc`, build output, tests, MCP residue or nested compatibility manifest |
| Packaged manifest | `package.json` inside the zip reports `"version": "1.2.1"`; packaged README points at the v1.2.1 client zip |
| Release checksums | `release/SHA256SUMS.txt` matches the zips and `client/dsh98.exe` |

### Local plugin install note

The local Desktop profile currently mounts the repository root with a `link:`
dependency; after replacing the repo content, reload the plugin (or restart DSH)
so the v1.2.1 manifest and JS modules are picked up. Restart the daemon once to
let `/health` report `1.2.1`. Neither action is needed for a fresh install from
the release zip.

## 4. Release artifacts

`release/` is ignored by Git and must be uploaded manually to the GitHub Release.

| File | Contents | Size | SHA-256 |
|---|---|---|---|
| `dsh98-client-win98-xp-v1.2.1.zip` | `dsh98.exe`, GBK `使用说明_Win98_XP.txt`, `LICENSE` | 65,527 bytes | `dc2eb79106a7ce023b3bc078210b4479907b9afcf9b6cc01afcdb46e244588ea` |
| `dsh98-bridge-plugin-v1.2.1.zip` | root manifest/patch/README/LICENSE, five Windows 98 demo screenshots, Host/Client JS, locales, icon, detail, Python daemon/GUI source | 1,534,462 bytes | `f50667683df28d0609b2d0306b2da001c69cd609eab0107f9202ccff76779f5d` |
| `SHA256SUMS.txt` | checksums of both zips and the client exe | 279 bytes | — |

Client executable: `client/dsh98.exe`, 110,080 bytes, SHA-256
`1e129b4f25041926ecfc6ebe4b6d1c536037c5d1500cb168205c28da1e12c8ad`.

The superseded `v1.2.0` client/plugin zips (the crash build) were removed from
`release/` so they cannot be uploaded by mistake. Older v1.0.x/v1.1.0 zips are
left in place as history; only the v1.2.1 files above are the current assets.

## 5. GitHub push and release steps

`git` is not installed on this machine; GitHub Desktop can perform the same
steps. The repository already contains a `.git` directory and the
`Paradise0721/dsh98-bridge` remote.

```powershell
cd <repo>
# GitHub Desktop: review the changed files, commit, push origin main
git add .
git commit -m "fix: v1.2.1 multithreaded CRT heap locks (0xc0000005)"
git push origin main

git tag -a v1.2.1 -m "dsh98-bridge v1.2.1"
git push origin v1.2.1
```

Then on GitHub **Releases → Draft a new release**:

1. choose tag `v1.2.1`, title `dsh98-bridge v1.2.1`;
2. upload `release/dsh98-client-win98-xp-v1.2.1.zip` and
   `release/dsh98-bridge-plugin-v1.2.1.zip`;
3. paste the bilingual release notes (the summary from
   `HANDOFF.md` / this report) and mention `SHA256SUMS.txt`;
4. publish.

If the GitHub owner/repository ever changes, update the `repository`,
`homepage`, `bugs` URLs in `package.json` and the clone URL in `README.md`
first.

## 6. dsh.so / dshplugins submission checklist

- public GitHub repository with an accurate description and install README;
- MIT license with a recognizable SPDX identifier (**MIT**);
- valid `package.json` with root `dsh.bundle` / `dsh.client`;
- scannable source (JS/Python), no docs-only repository;
- security scan: no secrets, exfiltration endpoints or destructive operations;
- recommended `dsh-plugin` GitHub topic;
- submit at <https://www.dsh.so/zh/submit> (English: <https://www.dsh.so/submit>);
- dshplugins.ai checks `dsh.bundle`, README and license at
  <https://dshplugins.ai/submit>.

Pre-submission checklist:

- [x] root `package.json` with `dsh.bundle.patch` and `dsh.client` (version 1.2.1)
- [x] MIT `LICENSE` and `license` field
- [x] bilingual README with install, usage, permissions, security boundary
- [x] release tag/assets prepared (`v1.2.1`)
- [x] no secrets, personal paths, or private LAN IPs in source
- [x] regression tests green (241 / 51 / 373 / 161)
- [ ] push to GitHub and make the repository public
- [ ] optional: add the `dsh-plugin` topic and repository description
- [ ] run the marketplace security scanner and address warning-level findings
- [ ] submit the repository URL and choose the **DSH-98 Bridge** listing metadata

## 7. Known limitations / follow-ups

- The historical MCP adapter (`dsh98_plugin/mcp_server.py`,
  `docs/legacy_mcp/dsh98_mcp_bundle/`, `docs/legacy_mcp/dsh_mcp_config.json`) is
  retained for the Phase 2 tests and is **not** part of the native plugin release
  zip.
- The Windows 98/XP client is validated by the C89 harness, the real Win98 VM
  and the real Windows XP SP3 machine; deploy the v1.2.1 `dsh98.exe` from the
  release zip to any remaining device still running the v1.2.0 build.
- Marketplace rendering of the plugin detail page/icon remains to be checked in
  the marketplace UI; local resource paths were validated.
- The client zip is intentionally only three files; the plugin zip carries the
  demo screenshots referenced by the packaged README.
