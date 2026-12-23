# -*- coding: utf-8 -*-
"""Security primitives for the DSH-98 bridge.

Covers the Phase 1 contract:

* six-digit, one-time pairing codes (10 minute TTL, at most five failed
  attempts per minute per client address);
* pairing exchanges issue a 32-byte (256-bit) random ``device_token`` and only
  its SHA-256 hex digest is persisted;
* device revocation and re-pairing;
* an audit trail that never records plaintext tokens (or pairing codes);
* a generation-aware structured capability table (Win98 / WinXP);
* parameter validation that rejects path traversal and writes to sensitive
  directories.

All text handled here is Unicode ``str``.  The bridge's GBK boundary lives in
``daemon.py``; this module never encodes application text to a legacy code page.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
PAIRING_TTL_SECONDS = 600.0          # 10 minutes
PAIRING_MAX_ATTEMPTS = 5             # failed attempts ...
PAIRING_RATE_WINDOW = 60.0           # ... per minute, per client address
DEVICE_TOKEN_BYTES = 32              # 256-bit token, hex encoded on the wire
MAX_DEVICE_NAME = 64
MAX_OS_NAME = 64
MAX_CHAT_CHARS = 32768
MAX_PUSH_BYTES = 1024 * 1024         # MVP: small files only
MAX_MCP_PUSH_BYTES = 2 * 1024 * 1024  # default ceiling (win9x / unknown tier)
# v1.3.0: a device that reports the nt5 tier (Windows 2000/XP) may receive up
# to 25 MiB through retro_push_file / retro_download_to_device.
MAX_PUSH_BYTES_NT5 = 25 * 1024 * 1024  # 26,214,400 bytes
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_PATH_CHARS = 240
SUPPORTED_PROTOCOLS = frozenset({1})

# Runtime OS tiers reported by the v1.3.0 client's detect_runtime_os().
OS_TIER_WIN9X = "win9x"
OS_TIER_NT5 = "nt5"
OS_TIERS = frozenset({OS_TIER_WIN9X, OS_TIER_NT5})
# v1.4.0 controlled device -> host file pull: only these top-level sandboxes
# may be the source of an fs.pull task.  There is still no arbitrary upload
# surface (fs.push remains unadvertised by the retro client).
PULL_SANDBOX_ROOTS = frozenset({"share", "inbox"})

SENSITIVE_INBOX_NAMES = frozenset({
    "autoexec.bat", "config.sys", "win.ini", "system.ini", "boot.ini",
    "ntldr", "ntdetect.com", "io.sys", "msdos.sys", "bootmgr",
    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "desktop.ini",
})

GENERATION_WIN98 = "win98"
GENERATION_WINXP = "winxp"
SUPPORTED_GENERATIONS = frozenset({GENERATION_WIN98, GENERATION_WINXP})

_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_CRC32_RE = re.compile(r"^[0-9a-fA-F]{8}$")
_RESERVED_WINDOWS_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class SecurityError(Exception):
    """Base security failure with an HTTP mapping."""

    code = "SECURITY_ERROR"
    http_status = 400

    def __init__(self, message: str, *, code: Optional[str] = None, http_status: Optional[int] = None,
                 retry_after: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.retry_after = retry_after


class RateLimited(SecurityError):
    code = "PAIR_RATE_LIMITED"
    http_status = 429

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            f"too many failed pairing attempts; retry in {retry_after}s",
            retry_after=retry_after,
        )


class PairingError(SecurityError):
    code = "PAIR_INVALID"
    http_status = 401


class PairingExpired(PairingError):
    code = "PAIR_EXPIRED"
    http_status = 410


class PairingUsed(PairingError):
    code = "PAIR_USED"
    http_status = 410


class AuthenticationError(SecurityError):
    code = "DEVICE_UNAUTHORIZED"
    http_status = 401


class CapabilityError(SecurityError):
    code = "CAPABILITY_INVALID"
    http_status = 400


class ParameterError(SecurityError):
    code = "PARAMETER_INVALID"
    http_status = 400


class PathSecurityError(SecurityError):
    code = "PATH_REJECTED"
    http_status = 400


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------
def utc_iso(ts: Optional[float] = None) -> str:
    moment = datetime.fromtimestamp(time.time() if ts is None else ts, timezone.utc)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def hash_device_token(token: str) -> str:
    """SHA-256 hex digest persisted for a device token."""
    return hashlib.sha256(token.lower().encode("ascii")).hexdigest()


def _code_digest(salt_hex: str, code: str) -> str:
    return hashlib.sha256((salt_hex + ":" + code).encode("ascii")).hexdigest()


# ---------------------------------------------------------------------------
# Generation / capability model
# ---------------------------------------------------------------------------
def normalize_generation(os_name: Any) -> str:
    """Map a client OS string to the Win98 or WinXP capability generation."""
    if not isinstance(os_name, str) or not os_name.strip():
        raise CapabilityError("os must be a non-empty string", code="OS_INVALID")
    compact = re.sub(r"[^a-z0-9]+", "", os_name.strip().lower())
    if "98" in compact:
        return GENERATION_WIN98
    if "xp" in compact:
        return GENERATION_WINXP
    # Windows 2000 is NT 5.0 and belongs to the same enhanced tier as XP; the
    # client reports it by name, so accept it instead of rejecting the pairing.
    if "2000" in compact:
        return GENERATION_WINXP
    raise CapabilityError(
        f"unsupported OS generation {os_name!r}; expected Win98 or WinXP",
        code="OS_UNSUPPORTED",
    )


def normalize_os_tier(os_tier: Any) -> str:
    """Coerce a client-reported runtime tier; unknown/absent means win9x.

    The conservative default is deliberate: only a device that explicitly
    reports ``nt5`` is allowed past the 2 MiB push ceiling, so an old client
    without the field can never be mistaken for an enhanced-tier machine.
    """
    if isinstance(os_tier, str):
        compact = os_tier.strip().lower()
        if compact in ("nt5", "win2k", "win2000", "nt"):
            return OS_TIER_NT5
        if compact in ("win9x", "win98", "win95", "winme", "9x"):
            return OS_TIER_WIN9X
    return OS_TIER_WIN9X


def device_os_tier(device: Mapping[str, Any]) -> str:
    """Resolved tier for a stored device record (missing field -> win9x)."""
    if not isinstance(device, Mapping):
        return OS_TIER_WIN9X
    return normalize_os_tier(device.get("os_tier"))


def device_push_limit(device: Mapping[str, Any]) -> int:
    """Per-device single-file ceiling: 25 MiB for nt5, 2 MiB otherwise."""
    return MAX_PUSH_BYTES_NT5 if device_os_tier(device) == OS_TIER_NT5 else MAX_MCP_PUSH_BYTES


def device_push_timeout(device: Mapping[str, Any]) -> float:
    """Transfer/poll budget: 180 s for nt5, the historical value otherwise."""
    return 180.0 if device_os_tier(device) == OS_TIER_NT5 else 60.0


@dataclass(frozen=True)
class Capability:
    name: str
    generations: frozenset[str]
    min_proto: int
    params: Mapping[str, Any]
    description: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "generations": sorted(self.generations),
            "minProto": self.min_proto,
            "params": dict(self.params),
            "description": self.description,
        }


_CAPABILITY_LIST: tuple[Capability, ...] = (
    Capability(
        "sys.info", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1, {},
        "Report OS version, computer name and bridge protocol.",
    ),
    Capability(
        "fs.list", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {"path": {"type": "string", "format": "relative-path", "maxLength": 240,
                  "description": "directory inside the bridge staging area; empty = root"}},
        "List a directory inside the shared staging area.",
    ),
    Capability(
        "fs.read", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {"path": {"type": "string", "format": "relative-path", "maxLength": 240,
                  "description": "file inside the bridge staging area"}},
        "Read a small text file from the staging area.",
    ),
    Capability(
        "fs.push", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {
            "path": {"type": "string", "format": "relative-path", "maxLength": 240},
            "size": {"type": "integer", "minimum": 0, "maximum": MAX_PUSH_BYTES},
            "sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"},
            "crc32": {"type": "string", "pattern": "^[0-9a-fA-F]{8}$", "optional": True},
        },
        "Push one small file into the staging area.",
    ),
    Capability(
        "file.download", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {"name": {"type": "string", "format": "relative-path", "maxLength": 240}},
        "Download a file from the read-only /dl share.",
    ),
    Capability(
        "fs.pull", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {
            "path": {"type": "string", "format": "relative-path", "maxLength": 240,
                     "description": "file inside the device share\\ or inbox\\ sandbox"},
            "size": {"type": "integer", "minimum": 0, "maximum": MAX_PUSH_BYTES_NT5,
                     "optional": True},
            "sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$", "optional": True},
            "crc32": {"type": "string", "pattern": "^[0-9a-fA-F]{8}$", "optional": True},
        },
        "Pull one file from the device share\\ or inbox\\ sandbox back to the host.",
    ),
    Capability(
        "chat", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {"text": {"type": "string", "minLength": 1, "maxLength": MAX_CHAT_CHARS}},
        "Natural-language chat through the bridge.",
    ),
    Capability(
        "diag.snapshot", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1, {},
        "Request a structured diagnostic snapshot.",
    ),
    Capability(
        "proc.list", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1, {},
        "List running processes (name, PID, main window title); read-only.",
    ),
    Capability(
        "diag.logs", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1, {},
        "Collect read-only OS troubleshooting logs (event log on NT5, BOOTLOG/FAULTLOG on win9x).",
    ),
    Capability(
        "screen.capture", frozenset({GENERATION_WIN98, GENERATION_WINXP}), 1,
        {"quality": {"type": "integer", "minimum": 1, "maximum": 100, "optional": True}},
        "Capture the full screen (minimise client window, GDI BMP, upload to host pulls); Win98 and XP.",
    ),
    Capability(
        "process.list", frozenset({GENERATION_WINXP}), 1, {},
        "List processes; only advertised to the XP generation.",
    ),
)
CAPABILITIES: dict[str, Capability] = {cap.name: cap for cap in _CAPABILITY_LIST}


def capabilities_for(generation: str, proto: int) -> list[Capability]:
    if generation not in SUPPORTED_GENERATIONS:
        raise CapabilityError(f"unsupported generation {generation!r}", code="OS_UNSUPPORTED")
    if proto not in SUPPORTED_PROTOCOLS:
        raise CapabilityError(f"unsupported protocol {proto}", code="PROTO_UNSUPPORTED", http_status=426)
    return [cap for cap in _CAPABILITY_LIST if generation in cap.generations and proto >= cap.min_proto]


def capability_manifest(generation: str, proto: int) -> list[dict[str, Any]]:
    return [cap.as_dict() for cap in capabilities_for(generation, proto)]


def validate_capabilities(generation: str, proto: int, requested: Any) -> list[str]:
    """Validate a client's CAPS declaration against the generation table.

    An empty/omitted declaration means "all capabilities for this generation".
    Unknown capabilities and cross-generation claims are rejected rather than
    silently ignored, so the registry never advertises something the client
    did not actually negotiate.
    """
    allowed = {cap.name for cap in capabilities_for(generation, proto)}
    if requested is None:
        return sorted(allowed)
    if not isinstance(requested, list) or len(requested) > 64:
        raise CapabilityError("caps must be a list of at most 64 names", code="CAPS_INVALID")
    result: set[str] = set()
    for item in requested:
        if not isinstance(item, str) or not item:
            raise CapabilityError("capability names must be non-empty strings", code="CAPS_INVALID")
        name = item.strip().lower()
        if name not in CAPABILITIES:
            raise CapabilityError(f"unknown capability {item!r}", code="CAP_UNKNOWN")
        if name not in allowed:
            raise CapabilityError(
                f"capability {name!r} is not available for generation {generation}",
                code="CAP_UNSUPPORTED_GENERATION",
            )
        result.add(name)
    if not result:
        return sorted(allowed)
    return sorted(result)


def validate_device_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ParameterError("device name must be a string", code="NAME_INVALID")
    name = name.strip()
    if not 1 <= len(name) <= MAX_DEVICE_NAME:
        raise ParameterError(f"device name must be 1..{MAX_DEVICE_NAME} characters", code="NAME_INVALID")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ParameterError("device name must not contain control characters", code="NAME_INVALID")
    return name


def validate_os_name(os_name: Any) -> str:
    if not isinstance(os_name, str):
        raise ParameterError("os must be a string", code="OS_INVALID")
    os_name = os_name.strip()
    if not 1 <= len(os_name) <= MAX_OS_NAME:
        raise ParameterError(f"os must be 1..{MAX_OS_NAME} characters", code="OS_INVALID")
    return os_name


def validate_operation(device: Mapping[str, Any], operation: str, params: Any) -> None:
    """Validate a task operation against the device's negotiated capabilities."""
    caps = device.get("caps") or []
    if operation not in caps:
        raise CapabilityError(
            f"operation {operation!r} is not in the device capability set",
            code="OP_NOT_CAPABLE",
        )
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ParameterError("params must be an object", code="PARAMS_INVALID")

    if operation in ("fs.list", "fs.read"):
        path = params.get("path", "")
        if not isinstance(path, str):
            raise ParameterError("path must be a string", code="PATH_INVALID")
        if path:
            safe_relative_path(path)
    elif operation == "fs.push":
        path = params.get("path")
        if not isinstance(path, str) or not path:
            raise ParameterError("path is required", code="PATH_INVALID")
        safe_relative_path(path, require_file=True)
        size = params.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= MAX_PUSH_BYTES:
            raise ParameterError(f"size must be 0..{MAX_PUSH_BYTES}", code="SIZE_INVALID")
        sha = params.get("sha256")
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            raise ParameterError("sha256 must be 64 hex characters", code="HASH_INVALID")
        crc = params.get("crc32")
        if crc is not None and (not isinstance(crc, str) or not _CRC32_RE.match(crc)):
            raise ParameterError("crc32 must be 8 hex characters", code="HASH_INVALID")
    elif operation == "chat":
        text = params.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ParameterError("text is required", code="TEXT_INVALID")
        if len(text) > MAX_CHAT_CHARS:
            raise ParameterError(f"text exceeds {MAX_CHAT_CHARS} characters", code="TEXT_TOO_LONG")
        if "\x00" in text:
            raise ParameterError("text must not contain NUL", code="TEXT_INVALID")
    elif operation == "screen.capture":
        quality = params.get("quality")
        if quality is not None and (not isinstance(quality, int) or not 1 <= quality <= 100):
            raise ParameterError("quality must be an integer 1..100", code="PARAM_INVALID")
    elif operation == "file.download":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise ParameterError("name is required", code="NAME_INVALID")
        validate_share_name(name)
        target_path = params.get("path")
        if target_path is not None:
            if not isinstance(target_path, str):
                raise ParameterError("path must be a string", code="PATH_INVALID")
            normalized = safe_relative_path(target_path, require_file=True)
            expected = "inbox/" + name
            if normalized != expected:
                raise ParameterError(
                    f"file.download path must be exactly {expected!r} (client inbox sandbox)",
                    code="INBOX_PATH_REQUIRED",
                )
        overwrite = params.get("overwrite")
        if overwrite is not None and not isinstance(overwrite, bool):
            raise ParameterError("overwrite must be a boolean", code="OVERWRITE_INVALID")
        size = params.get("size")
        if size is not None:
            limit = device_push_limit(device)
            if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= limit:
                raise ParameterError(
                    f"size must be 0..{limit} for this device tier (os_tier={device_os_tier(device)})",
                    code="SIZE_INVALID",
                )
    elif operation == "fs.pull":
        path = params.get("path")
        if not isinstance(path, str) or not path:
            raise ParameterError("path is required", code="PATH_INVALID")
        validate_pull_path(path)
        size = params.get("size")
        if size is not None:
            limit = device_push_limit(device)
            if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= limit:
                raise ParameterError(
                    f"size must be 0..{limit} for this device tier (os_tier={device_os_tier(device)})",
                    code="SIZE_INVALID",
                )
        sha = params.get("sha256")
        if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.match(sha)):
            raise ParameterError("sha256 must be 64 hex characters", code="HASH_INVALID")
        crc = params.get("crc32")
        if crc is not None and (not isinstance(crc, str) or not _CRC32_RE.match(crc)):
            raise ParameterError("crc32 must be 8 hex characters", code="HASH_INVALID")
    elif operation in ("sys.info", "diag.snapshot", "process.list",
                       "proc.list", "diag.logs"):
        pass
    else:
        raise ParameterError(f"unknown operation {operation!r}", code="OP_UNKNOWN")


# ---------------------------------------------------------------------------
# Path safety
# ---------------------------------------------------------------------------
def _normalize_text(value: str) -> str:
    # Windows treats Unicode normalization loosely; NFC keeps comparisons sane.
    return unicodedata.normalize("NFC", value)


def safe_relative_path(value: Any, *, require_file: bool = False, allow_empty: bool = False) -> str:
    """Return a normalized POSIX-style relative path or raise.

    Rejects absolute paths, drive letters, UNC prefixes, ``..`` traversal,
    NTFS alternate data streams, Windows reserved device names and control
    characters.
    """
    if not isinstance(value, str):
        raise PathSecurityError("path must be a string", code="PATH_INVALID")
    text = _normalize_text(value)
    if not text:
        if allow_empty:
            return ""
        raise PathSecurityError("path must not be empty", code="PATH_INVALID")
    if len(text) > MAX_PATH_CHARS:
        raise PathSecurityError("path is too long", code="PATH_TOO_LONG")
    if "\x00" in text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise PathSecurityError("path contains control characters", code="PATH_INVALID")

    slash = text.replace("\\", "/")
    if slash.startswith("/") or slash.startswith("//"):
        raise PathSecurityError("absolute paths are not allowed", code="PATH_ABSOLUTE")
    if re.match(r"^[A-Za-z]:", slash):
        raise PathSecurityError("drive-qualified paths are not allowed", code="PATH_ABSOLUTE")
    if slash.startswith("~"):
        raise PathSecurityError("home-relative paths are not allowed", code="PATH_ABSOLUTE")
    if require_file and (text.endswith("/") or text.endswith("\\")):
        raise PathSecurityError("a file path is required", code="PATH_INVALID")

    parts = slash.split("/")
    if parts and parts[-1] == "":
        parts.pop()
    if not parts:
        if allow_empty:
            return ""
        raise PathSecurityError("path must not be empty", code="PATH_INVALID")

    for part in parts:
        if part in ("", ".", ".."):
            raise PathSecurityError("path traversal is not allowed", code="PATH_TRAVERSAL")
        if ":" in part:
            raise PathSecurityError("alternate data streams are not allowed", code="PATH_ADS")
        if part.endswith(" ") or part.endswith("."):
            raise PathSecurityError("path components must not end with space or dot", code="PATH_INVALID")
        stem = part.split(".", 1)[0].upper()
        if stem in _RESERVED_WINDOWS_NAMES:
            raise PathSecurityError(f"reserved device name {part!r}", code="PATH_RESERVED")
        if len(part) > 100:
            raise PathSecurityError("path component is too long", code="PATH_TOO_LONG")

    normalized = "/".join(parts)
    if require_file and normalized.endswith("/"):
        raise PathSecurityError("a file path is required", code="PATH_INVALID")
    return normalized


def _sensitive_roots() -> list[Path]:
    roots: list[Path] = []
    if os.name == "nt":
        for env_name in ("SystemRoot", "WINDIR"):
            raw = os.environ.get(env_name)
            if raw:
                roots.append(Path(raw))
        roots.append(Path(r"C:\Windows"))
        for env_name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            raw = os.environ.get(env_name)
            if raw:
                roots.append(Path(raw))
        for raw in (r"C:\Program Files", r"C:\Program Files (x86)", r"C:\ProgramData"):
            roots.append(Path(raw))
        home = Path.home()
        roots.append(home / ".ssh")
    else:
        for raw in ("/etc", "/usr", "/bin", "/sbin", "/boot", "/dev", "/proc", "/sys", "/var", "/root"):
            roots.append(Path(raw))
        home = Path.home()
        roots.append(home / ".ssh")
        roots.append(home / ".config")
    return roots


def is_sensitive_path(path: Any) -> bool:
    """True when *path* is inside a system/config directory we never write to."""
    try:
        target = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return True
    target_key = os.path.normcase(str(target))
    for root in _sensitive_roots():
        try:
            root_key = os.path.normcase(str(root.resolve(strict=False)))
        except (OSError, RuntimeError, ValueError):
            continue
        if target_key == root_key or target_key.startswith(root_key + os.sep):
            return True
    # Deny Windows system paths even when this test runs on POSIX.
    win = os.path.normcase(str(target)).replace("/", "\\")
    for prefix in ("c:\\windows", "c:\\program files", "c:\\programdata"):
        if win == prefix or win.startswith(prefix + "\\"):
            return True
    return False


def safe_join(root: Any, relative: Any, *, allow_root: bool = False) -> Path:
    """Join *relative* under *root* after proving it cannot escape.

    Resolves symlinks and rejects sensitive targets.  The returned path is
    absolute and normalized.
    """
    rel = safe_relative_path(relative, allow_empty=allow_root)
    root_path = Path(root).resolve(strict=False)
    target = (root_path / rel).resolve(strict=False) if rel else root_path
    root_key = os.path.normcase(str(root_path))
    target_key = os.path.normcase(str(target))
    if target_key != root_key and not target_key.startswith(root_key + os.sep):
        raise PathSecurityError("path escapes the allowed root", code="PATH_ESCAPE")
    if target == root_path and not allow_root:
        raise PathSecurityError("a file path is required", code="PATH_INVALID")
    if is_sensitive_path(target):
        raise PathSecurityError("sensitive directories are read-only", code="PATH_SENSITIVE")
    return target


def validate_share_name(name: Any) -> str:
    return safe_relative_path(name, require_file=True)


def validate_pull_path(path: Any) -> str:
    """Validate a device-side pull source: a file under share\\ or inbox\\.

    Path traversal, absolute/drive paths, NTFS ADS, Windows reserved device
    names and control characters are already rejected by
    :func:`safe_relative_path`; this adds the two-directory sandbox allowlist
    and requires an actual file component below the sandbox root.
    """
    normalized = safe_relative_path(path, require_file=True)
    parts = normalized.split("/")
    if len(parts) < 2 or parts[0].lower() not in PULL_SANDBOX_ROOTS:
        raise PathSecurityError(
            "fs.pull path must be a file inside share\\ or inbox\\",
            code="PULL_PATH_NOT_ALLOWED",
        )
    return normalized


def pull_safe_name(path: Any) -> str:
    """Basename used on the host when storing a completed fs.pull file."""
    normalized = validate_pull_path(path)
    basename = normalized.split("/")[-1]
    return validate_inbox_name(basename)


def validate_inbox_name(name: Any) -> str:
    """Validate a single filename destined for the client's ``inbox\\`` sandbox.

    The name must be one path component: no separators, no ``..``, no Windows
    reserved device name, no NTFS ADS, no control characters, no hidden dotfile
    and no well-known system/startup filename.  MCP and the daemon share-staging
    endpoint both call this; neither interprets the name as a path.
    """
    if not isinstance(name, str):
        raise PathSecurityError("remote_name must be a string", code="REMOTE_NAME_INVALID")
    text = _normalize_text(name)
    if not 1 <= len(text) <= 120:
        raise PathSecurityError("remote_name must be 1..120 characters", code="REMOTE_NAME_INVALID")
    if "/" in text or "\\" in text:
        raise PathSecurityError("remote_name must not contain path separators", code="REMOTE_NAME_PATH")
    if text in (".", ".."):
        raise PathSecurityError("remote_name must not be a traversal component", code="REMOTE_NAME_TRAVERSAL")
    if text.startswith("."):
        raise PathSecurityError("hidden remote_name is not allowed", code="REMOTE_NAME_HIDDEN")
    normalized = safe_relative_path(text, require_file=True)
    if normalized != text:
        raise PathSecurityError("remote_name must be a plain filename", code="REMOTE_NAME_INVALID")
    if text.lower() in SENSITIVE_INBOX_NAMES:
        raise PathSecurityError("sensitive system filename is not allowed", code="REMOTE_NAME_SENSITIVE")
    return text


# ---------------------------------------------------------------------------
# Pairing result / device records
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PairResult:
    device: dict[str, Any]
    token: str
    pairing_expires_at: float


def _public_device(device: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "device_id": device["device_id"],
        "name": device["name"],
        "os": device["os"],
        "generation": device["generation"],
        "os_tier": device_os_tier(device),
        "proto": device["proto"],
        "caps": list(device["caps"]),
        "created_at": device["created_at"],
        "last_seen": device["last_seen"],
        "revoked_at": device.get("revoked_at"),
    }


# ---------------------------------------------------------------------------
# Security manager
# ---------------------------------------------------------------------------
class SecurityManager:
    """Persistent pairing, token and device registry security core."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        now: Callable[[], float] = time.time,
        pairing_ttl: float = PAIRING_TTL_SECONDS,
        rate_window: float = PAIRING_RATE_WINDOW,
        max_attempts: int = PAIRING_MAX_ATTEMPTS,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._state_path = self.data_dir / "security.json"
        self._audit_path = self.data_dir / "audit.log"
        self._now = now
        self._pairing_ttl = float(pairing_ttl)
        self._rate_window = float(rate_window)
        self._max_attempts = int(max_attempts)
        self._lock = threading.RLock()
        self._state = self._load()
        try:
            os.chmod(self._state_path, 0o600)
        except OSError:
            pass

    # -- persistence -------------------------------------------------------
    def _default_state(self) -> dict[str, Any]:
        return {"version": 1, "pairing": None, "devices": {}, "attempts": {}}

    def _load(self) -> dict[str, Any]:
        if not self._state_path.exists():
            return self._default_state()
        try:
            with self._state_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise SecurityError(f"cannot read security state: {exc}", code="STATE_CORRUPT", http_status=500) from exc
        if not isinstance(data, dict):
            raise SecurityError("security state is not an object", code="STATE_CORRUPT", http_status=500)
        data.setdefault("version", 1)
        data.setdefault("pairing", None)
        data.setdefault("devices", {})
        data.setdefault("attempts", {})
        if not isinstance(data["devices"], dict) or not isinstance(data["attempts"], dict):
            raise SecurityError("security state shape is invalid", code="STATE_CORRUPT", http_status=500)
        return data

    def _save(self) -> None:
        payload = json.dumps(self._state, ensure_ascii=False, indent=1).encode("utf-8")
        tmp = self._state_path.with_name(
            f".{self._state_path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
        )
        with tmp.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self._state_path)

    def _audit(self, event: str, **fields: Any) -> None:
        record: dict[str, Any] = {"ts": utc_iso(self._now()), "event": event}
        for key, value in fields.items():
            if key.lower() in {"token", "device_token", "code", "secret", "pairing_code"}:
                continue
            record[key] = value
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        try:
            with self._lock:
                with self._audit_path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
            try:
                os.chmod(self._audit_path, 0o600)
            except OSError:
                pass
        except OSError:
            # Audit failure must not take down pairing, but it is logged by the
            # daemon's regular logger via the raised-free path.
            pass

    # -- pairing code ------------------------------------------------------
    def issue_pairing_code(self, *, actor: str = "ipc") -> dict[str, Any]:
        with self._lock:
            code = f"{secrets.randbelow(1_000_000):06d}"
            salt = secrets.token_hex(16)
            now = self._now()
            expires = now + self._pairing_ttl
            self._state["pairing"] = {
                "code_hash": _code_digest(salt, code),
                "salt": salt,
                "created_at": now,
                "expires_at": expires,
                "used": False,
            }
            self._save()
            self._audit("pairing_issued", actor=actor, expires_at=utc_iso(expires))
            return {
                "code": code,
                "expires_at": utc_iso(expires),
                "expires_in": int(self._pairing_ttl),
            }

    def pairing_status(self) -> dict[str, Any]:
        with self._lock:
            pairing = self._state.get("pairing")
            if not pairing:
                return {"active": False}
            now = self._now()
            return {
                "active": not pairing.get("used") and now < pairing.get("expires_at", 0),
                "expires_at": utc_iso(pairing.get("expires_at")),
                "used": bool(pairing.get("used")),
            }

    def _attempts_for(self, ip: str) -> list[float]:
        now = self._now()
        attempts = self._state["attempts"].get(ip, [])
        cutoff = now - self._rate_window
        attempts = [float(t) for t in attempts if float(t) > cutoff]
        self._state["attempts"][ip] = attempts
        return attempts

    def _check_rate_limit(self, ip: str) -> None:
        attempts = self._attempts_for(ip)
        if len(attempts) >= self._max_attempts:
            retry = max(1, int(attempts[0] + self._rate_window - self._now() + 0.999))
            raise RateLimited(retry)

    def _record_failure(self, ip: str) -> None:
        attempts = self._attempts_for(ip)
        attempts.append(self._now())
        self._state["attempts"][ip] = attempts
        self._save()

    def pair(
        self,
        code: Any,
        *,
        ip: str,
        name: Any,
        os_name: Any,
        proto: Any,
        caps: Any,
        os_tier: Any = None,
    ) -> PairResult:
        with self._lock:
            self._check_rate_limit(ip)
            pairing = self._state.get("pairing")
            now = self._now()
            if not pairing:
                self._record_failure(ip)
                self._audit("pair_failed", ip=ip, reason="no_active_code")
                raise PairingError("no active pairing code")

            if pairing.get("used"):
                self._record_failure(ip)
                self._audit("pair_failed", ip=ip, reason="code_used")
                raise PairingUsed("pairing code has already been used")
            if now >= float(pairing.get("expires_at", 0)):
                self._record_failure(ip)
                self._audit("pair_failed", ip=ip, reason="code_expired")
                raise PairingExpired("pairing code has expired")

            if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
                self._record_failure(ip)
                self._audit("pair_failed", ip=ip, reason="code_format")
                raise PairingError("pairing code must be six digits")
            expected = _code_digest(pairing.get("salt", ""), code)
            if not hmac.compare_digest(expected, pairing.get("code_hash", "")):
                self._record_failure(ip)
                self._audit("pair_failed", ip=ip, reason="code_mismatch")
                raise PairingError("pairing code is invalid")

            # A correct code must not be consumed by malformed metadata.
            clean_name = validate_device_name(name)
            clean_os = validate_os_name(os_name)
            generation = normalize_generation(clean_os)
            try:
                proto_int = int(proto)
            except (TypeError, ValueError):
                raise CapabilityError("proto must be 1", code="PROTO_INVALID") from None
            if proto_int not in SUPPORTED_PROTOCOLS:
                raise CapabilityError("proto must be 1", code="PROTO_UNSUPPORTED", http_status=426)
            clean_caps = validate_capabilities(generation, proto_int, caps)
            clean_tier = normalize_os_tier(os_tier)

            token = secrets.token_hex(DEVICE_TOKEN_BYTES)
            token_hash = hash_device_token(token)
            device_id = "dev-" + secrets.token_hex(12)
            created = utc_iso(now)
            device: dict[str, Any] = {
                "device_id": device_id,
                "name": clean_name,
                "os": clean_os,
                "generation": generation,
                "os_tier": clean_tier,
                "proto": proto_int,
                "caps": clean_caps,
                "token_hash": token_hash,
                "created_at": created,
                "last_seen": created,
                "last_ip": ip,
                "revoked_at": None,
            }
            self._state["devices"][device_id] = device
            pairing["used"] = True
            self._state["attempts"].pop(ip, None)
            self._save()
            self._audit(
                "pair_success",
                device_id=device_id,
                ip=ip,
                os=clean_os,
                generation=generation,
                proto=proto_int,
                caps=clean_caps,
            )
            return PairResult(device=_public_device(device), token=token, pairing_expires_at=float(pairing["expires_at"]))

    # -- tokens / devices --------------------------------------------------
    def authenticate(self, token: Any, *, ip: Optional[str] = None) -> Optional[dict[str, Any]]:
        if not isinstance(token, str) or not _TOKEN_RE.match(token):
            # Perform a dummy compare to keep timing roughly uniform.
            hmac.compare_digest(hash_device_token("0" * 64), "0" * 64)
            return None
        digest = hash_device_token(token)
        with self._lock:
            match: Optional[dict[str, Any]] = None
            for device in self._state["devices"].values():
                stored = device.get("token_hash")
                if not stored or device.get("revoked_at"):
                    continue
                if hmac.compare_digest(stored, digest):
                    match = device
                    break
            if match is None:
                return None
            now_iso = utc_iso(self._now())
            match["last_seen"] = now_iso
            if ip:
                match["last_ip"] = ip
            self._save()
            return dict(match)

    def get_device(self, device_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            device = self._state["devices"].get(device_id)
            return dict(device) if device else None

    def get_public_device(self, device_id: str) -> Optional[dict[str, Any]]:
        device = self.get_device(device_id)
        return _public_device(device) if device else None

    def list_devices(self) -> list[dict[str, Any]]:
        with self._lock:
            return [_public_device(d) for d in self._state["devices"].values()]

    def register_device(
        self,
        device_id: str,
        *,
        name: Optional[str] = None,
        os_name: Any = None,
        proto: Any = None,
        caps: Any = None,
        os_tier: Any = None,
    ) -> dict[str, Any]:
        """Update a paired device's OS / PROTO / CAPS / tier declaration."""
        with self._lock:
            device = self._state["devices"].get(device_id)
            if not device or device.get("revoked_at"):
                raise AuthenticationError("device not found or revoked", code="DEVICE_UNKNOWN", http_status=401)
            if name is not None:
                device["name"] = validate_device_name(name)
            if os_tier is not None:
                device["os_tier"] = normalize_os_tier(os_tier)
            if os_name is not None or proto is not None or caps is not None:
                clean_os = validate_os_name(os_name) if os_name is not None else device["os"]
                generation = normalize_generation(clean_os)
                try:
                    proto_int = int(proto) if proto is not None else int(device["proto"])
                except (TypeError, ValueError):
                    raise CapabilityError("proto must be 1", code="PROTO_INVALID") from None
                if proto_int not in SUPPORTED_PROTOCOLS:
                    raise CapabilityError("proto must be 1", code="PROTO_UNSUPPORTED", http_status=426)
                requested = caps if caps is not None else device["caps"]
                clean_caps = validate_capabilities(generation, proto_int, requested)
                device["os"] = clean_os
                device["generation"] = generation
                device["proto"] = proto_int
                device["caps"] = clean_caps
            device["last_seen"] = utc_iso(self._now())
            self._save()
            self._audit("device_registered", device_id=device_id, os=device["os"], proto=device["proto"], caps=device["caps"])
            return _public_device(device)

    def touch(self, device_id: str, *, ip: Optional[str] = None) -> None:
        with self._lock:
            device = self._state["devices"].get(device_id)
            if not device or device.get("revoked_at"):
                return
            device["last_seen"] = utc_iso(self._now())
            if ip:
                device["last_ip"] = ip
            self._save()

    def revoke_device(self, device_id: str, *, actor: str = "ipc", reason: str = "revoked") -> dict[str, Any]:
        with self._lock:
            device = self._state["devices"].get(device_id)
            if not device:
                raise SecurityError("device not found", code="DEVICE_UNKNOWN", http_status=404)
            if device.get("revoked_at"):
                return _public_device(device)
            device["revoked_at"] = utc_iso(self._now())
            device["token_hash"] = None
            self._save()
            self._audit("device_revoked", device_id=device_id, actor=actor, reason=reason)
            return _public_device(device)

    def count(self) -> int:
        with self._lock:
            return len(self._state["devices"])

    def audit_event(self, event: str, **fields: Any) -> None:
        """Append a non-secret security/audit event."""
        with self._lock:
            self._audit(event, **fields)


# ---------------------------------------------------------------------------
# Utility for capability declarations in IPC / tests
# ---------------------------------------------------------------------------
def capability_names(generation: str, proto: int) -> list[str]:
    return [cap.name for cap in capabilities_for(generation, proto)]
