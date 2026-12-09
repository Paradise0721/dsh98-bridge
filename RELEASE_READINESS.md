# Release Readiness Report - dsh98-bridge v1.0.0

Date: 2026-12-09  
Repository: `<repo>`  
Package: `dsh98-bridge` (SPDX: `MIT`)

This report covers the final open-source cleanup, DSH marketplace packaging,
privacy pre-scan, release artifacts, and the remaining one-time DSH restart.

## 1. Repository normalization

| Item | Status |
|---|---|
| Root `package.json` | Added. `name=dsh98-bridge`, `version=1.0.0`, `license=MIT`, `repository`, `dsh.bundle.patch=./cordis.patch.yml`, `dsh.client`, root `exports`/`files` |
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

Git note: this directory has **no `.git` and no `git` executable on this machine**, so
there is no index to clean with `git rm --cached`. `.gitignore` is in place for the
first `git init`; it excludes binaries, build/toolchain caches, `release/`, runtime
state, and credentials.

## 3. Verification

| Check | Result |
|---|---|
| `cmd /c build.bat client` | 0 warnings / 0 errors; `client/dsh98.exe` 84,992 bytes |
| `python tools/test_phase1.py` | **112 checks, 0 failed** |
| `python tools/test_phase2.py` | **51 checks, 0 failed** |
| `python tools/test_phase3.py` | **167 checks, 0 failed** |
| `python tools/test_phase4.py` | **75 checks, 0 failed** |
| Local DSH plugin (current session) | plugin active via compatibility Junction; `/dsh98/status` HTTP 200; tools registered; daemon healthy |
| Root manifest package resolution | `import('dsh98-bridge')` from the profile resolves `apply`/`inject`; `dsh98-bridge/client`, `locale/en.json`, and `icon` resolve to the expected files |
| Release plugin zip standalone resolution | extracted zip + a fresh `node_modules/dsh98-bridge` Junction resolves `apply`, `inject`, client, locale and icon without the nested compatibility manifest |
| Release zips | contents validated; no `.exe` in plugin zip; GBK instruction file decodes strictly and uses CRLF |

### One-time local root-mount restart

DSH caches the package directory of an already-installed bundle. The running process
still holds the previous `dsh98_native_plugin` package directory; activating the new
root manifest in-place reports a stale-path import failure. DSH's plugin documentation
requires a restart after replacing an installed package. To keep the current session
functional, the profile is left on the compatibility Junction
(`link:D:/DSH98/dsh98_native_plugin`).

After a full DSH restart, install the root directory once:

```text
plugin_manager remove_bundle target=dsh98-bridge
plugin_manager install_bundle target=<repo>
```

Or in **Settings → Plugins**: remove **DSH-98 Bridge**, then add the repository root.
The release zip contains only the root manifest, so new installs do not have this
transitional cache issue.

## 4. Release artifacts

`release/` is ignored by Git and must be uploaded as GitHub Release assets.

| File | Contents | Size | SHA-256 |
|---|---|---|---|
| `dsh98-client-win98-xp-v1.0.0.zip` | `dsh98.exe`, GBK `使用说明_Win98_XP.txt`, `LICENSE` | 49,959 bytes | `a2e214b6f2ccfec6407abcb855ef15da50f4bfceb1623a7809f8bb4d9c45cdc3` |
| `dsh98-bridge-plugin-v1.0.0.zip` | root manifest/patch/README/LICENSE, Host/Client JS, locales, icon, detail, Python daemon/GUI source | 74,984 bytes | `6e6130d72dfbaf4bcf71d05b14c970a41dc33d0a48a0d0f7da082d2d897e2a5b` |
| `SHA256SUMS.txt` | checksums of both zips and the client exe | 282 bytes | — |

Client exe SHA-256: `bec699fdc9d9f9c62dacacf93c7c29f7473d58a769c99db941826629b72e35fb`.

The client zip contains the current zero-dependency GUI build and the GBK
instruction file; the plugin zip contains **no** `.exe`, `.obj`, `.res`, `.dll`,
`.pyc`, build output, test harness, or MCP development residue.

## 5. GitHub push and release steps

`git` is not installed here; run these on a machine with Git for Windows:

```powershell
cd <repo>
git init
git add .
git commit -m "feat: dsh98-bridge v1.0.0"
git branch -M main
git remote add origin https://github.com/Paradise0721/dsh98-bridge.git
git push -u origin main

git tag -a v1.0.0 -m "dsh98-bridge v1.0.0"
git push origin v1.0.0
```

Then on GitHub **Releases → Draft a new release**:

1. choose tag `v1.0.0`, title `dsh98-bridge v1.0.0`;
2. upload `release/dsh98-client-win98-xp-v1.0.0.zip` and
   `release/dsh98-bridge-plugin-v1.0.0.zip`;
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
- [x] release tag/assets prepared (`v1.0.0`)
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
