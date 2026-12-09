# -*- coding: utf-8 -*-
"""Local DeepSeek Harness (DSH) CLI / configuration adapter.

This module is the *only* place in DSH-98 that knows how to talk to the local
DSH installation.  Everything here was probed against the real installation on
this machine; no command-line flags are guessed.

Probed facts (DSH 0.2.2-rc.5, Windows, 2026-12-09)
--------------------------------------------------
* Launcher: ``%LOCALAPPDATA%\\Programs\\DeepSeek Harness\\resources\\runtime\\cli\\bin\\dsh.cmd``
  (not on ``PATH`` by default).  It bootstraps the Electron binary with
  ``ELECTRON_RUN_AS_NODE=1`` and the packaged ``dsh-desktop-host/lib/cli.js``.
* Home:      ``DSH_HOME`` (default ``%USERPROFILE%\\.dsh``).
* Profiles:  ``%DSH_HOME%\\profiles\\<name>\\``; a profile is composed from its
  ``package.json`` bundles plus ``cordis.patch.yml``.  ``desktop`` is reserved
  for the Electron application; ``headless`` is CLI-invocable.
* Non-interactive call (verified)::

      dsh --profile headless --json --permission-mode read-only \
          --approval-policy never -- <task on stdin>

  ``--json`` emits newline-delimited JSON events.  Observed event types:
  ``session`` (sessionId, cwd), ``status``, and ``final`` (text, reason).  A
  failure still produces a ``final`` event with ``reason.kind == "error"``;
  the process then exits non-zero.
* Model selection: composed ``agent-default-model`` config.  For ``headless``
  this is shipped by the profile bundles (``deepseek-official`` /
  ``deepseek-flash``); per-user overrides live in
  ``%DSH_HOME%\\profiles\\<name>\\cordis.patch.yml`` under ``agent-default-model``.
  ``dsh --dump-config --profile headless`` prints the composed tree; the
  ``desktop`` profile refuses this command ("managed exclusively by the
  Electron application"), so its patch file is parsed directly.
* Credentials: the ``headless`` profile disables the desktop credentials
  service.  The ``deepseek-official`` route needs ``DEEPSEEK_API_KEY`` in the
  launching environment.  Without it the CLI fails fast with
  ``MISSING_CREDENTIAL``; :func:`probe` reports that condition instead of
  silently pretending DSH is usable.

Encoding contract
-----------------
DSH is UTF-8.  This adapter returns UTF-8 ``str`` values only.  The Bridge
Core is responsible for encoding anything sent to a Win98/XP client with
``.encode("gbk", errors="replace")``; this module never emits GBK.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

__all__ = [
    "DshError",
    "DshCredentialError",
    "DshProtocolError",
    "DshTimeoutError",
    "ModelConfig",
    "DshInstall",
    "DshProbe",
    "DshAnswer",
    "discover_install",
    "read_model_config",
    "probe",
    "ask",
    "parse_events",
]

_IS_WINDOWS = os.name == "nt"
_CREATE_NO_WINDOW = 0x08000000 if _IS_WINDOWS else 0
_DEFAULT_VERSION_TIMEOUT = 25.0
_DEFAULT_QUERY_TIMEOUT = 180.0
_DEFAULT_PROFILE = "headless"
_CREDENTIAL_ENV = "DEEPSEEK_API_KEY"
_JSON_EVENT_PREFIX = "{"

# Error codes surfaced by the CLI in `final.reason.error.code`.
_MISSING_CREDENTIAL = "MISSING_CREDENTIAL"


class DshError(RuntimeError):
    """Base class for adapter failures."""

    def __init__(self, code: str, message: str, *, stderr: str = "", events: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stderr = stderr
        self.events = events or []


class DshCredentialError(DshError):
    """DSH is installed, but the selected route has no usable credential."""


class DshProtocolError(DshError):
    """The CLI produced output this adapter could not understand."""


class DshTimeoutError(DshError):
    """The CLI did not finish within the requested timeout."""


@dataclass(frozen=True)
class DshInstall:
    """A discovered, version-checked DSH CLI launcher."""

    launcher: Path
    version: str
    home: Path


@dataclass(frozen=True)
class ModelConfig:
    """The effective `agent-default-model` selection for a profile."""

    profile: str
    provider: str
    model: str
    reasoning_effort: Optional[str]
    source: str  # "dump-config" or the patch file path


@dataclass(frozen=True)
class DshProbe:
    """Read-only diagnostic snapshot used by MCP / the management GUI."""

    install: Optional[DshInstall]
    profile: str
    model: Optional[ModelConfig]
    profile_managed_by_app: bool
    profile_patch: Path
    credentials_file: Path
    credential_env: str
    credential_env_set: bool
    ready: bool
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "launcher": str(self.install.launcher) if self.install else None,
            "version": self.install.version if self.install else None,
            "home": str(self.install.home) if self.install else None,
            "profile": self.profile,
            "model": None
            if self.model is None
            else {
                "provider": self.model.provider,
                "model": self.model.model,
                "reasoningEffort": self.model.reasoning_effort,
                "source": self.model.source,
            },
            "profileManagedByApp": self.profile_managed_by_app,
            "profilePatch": str(self.profile_patch),
            "credentialsFile": str(self.credentials_file),
            "credentialEnv": self.credential_env,
            "credentialEnvSet": self.credential_env_set,
            "ready": self.ready,
            "notes": list(self.notes),
        }


@dataclass
class DshAnswer:
    """One completed non-interactive DSH turn."""

    text: str
    session_id: Optional[str]
    events: list[dict[str, Any]] = field(default_factory=list)
    stderr: str = ""
    elapsed_s: float = 0.0


def _local_appdata(env: Mapping[str, str]) -> Optional[Path]:
    value = env.get("LOCALAPPDATA")
    return Path(value) if value else None


def _known_launchers(env: Mapping[str, str]) -> list[Path]:
    candidates: list[Path] = []
    for key in ("DSH_CLI", "DSH_CLI_PATH"):
        raw = env.get(key)
        if raw:
            candidates.append(Path(raw))
    which = shutil.which("dsh", path=env.get("PATH", os.environ.get("PATH", "")))
    if which:
        candidates.append(Path(which))
    local = _local_appdata(env)
    if local is not None:
        candidates.append(
            local / "Programs" / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
        )
    # De-duplicate while keeping order.
    seen: set[str] = set()
    unique: list[Path] = []
    for candidate in candidates:
        key = str(candidate).lower()
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def _run_version(launcher: Path, env: Mapping[str, str], timeout: float) -> Optional[str]:
    try:
        completed = subprocess.run(
            [str(launcher), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=dict(env),
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    text = (completed.stdout or "").strip() or (completed.stderr or "").strip()
    return text.splitlines()[0].strip() if text else None


def discover_install(
    env: Optional[Mapping[str, str]] = None,
    *,
    timeout: float = _DEFAULT_VERSION_TIMEOUT,
) -> DshInstall:
    """Find the local DSH launcher and verify it with ``dsh --version``.

    Raises :class:`DshError` when no candidate answers ``--version``.
    """

    environment = dict(os.environ if env is None else env)
    tried: list[str] = []
    for candidate in _known_launchers(environment):
        if not candidate.exists():
            tried.append(f"{candidate} (missing)")
            continue
        version = _run_version(candidate, environment, timeout)
        if version:
            home = Path(environment.get("DSH_HOME") or (Path.home() / ".dsh"))
            return DshInstall(launcher=candidate, version=version, home=home)
        tried.append(f"{candidate} (--version failed)")
    raise DshError(
        "DSH_NOT_FOUND",
        "DeepSeek Harness CLI not found or not runnable. Set DSH_CLI to the dsh.cmd launcher. "
        + ("Tried: " + "; ".join(tried) if tried else "No candidates."),
    )


def _profile_dir(home: Path, profile: str) -> Path:
    return home / "profiles" / profile


def _parse_model_block(text: str) -> dict[str, str]:
    """Extract provider/model/reasoningEffort from an `agent-default-model` block."""
    result: dict[str, str] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip() != "- id: agent-default-model":
            continue
        for follow in lines[index + 1 :]:
            stripped = follow.strip()
            if stripped.startswith("- id: ") or stripped.startswith("# =="):
                break
            match = re.match(r"^(provider|model|reasoningEffort)\s*:\s*(.+?)\s*$", stripped)
            if match:
                value = match.group(2).strip().strip("\"'")
                if value and not value.startswith("!!js"):
                    result[match.group(1)] = value
        break
    return result


def _parse_patch_model(patch: Path) -> dict[str, str]:
    if not patch.is_file():
        return {}
    try:
        return _parse_model_block(patch.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def read_model_config(
    install: DshInstall,
    profile: str = _DEFAULT_PROFILE,
    *,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = _DEFAULT_VERSION_TIMEOUT,
) -> tuple[Optional[ModelConfig], bool, tuple[str, ...]]:
    """Return the effective model for *profile*.

    Preference order:
      1. ``dsh --dump-config --profile <name>`` (authoritative composed tree).
      2. ``%DSH_HOME%\\profiles\\<name>\\cordis.patch.yml`` (user override layer).

    The second path is required for the ``desktop`` profile, which the CLI
    refuses to dump.  Returns ``(model_or_None, managed_by_app, notes)``.
    """

    environment = dict(os.environ if env is None else env)
    notes: list[str] = []
    try:
        completed = subprocess.run(
            [str(install.launcher), "--dump-config", "--profile", profile],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=environment,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        completed = None
        notes.append(f"dump-config failed: {exc}")

    managed_by_app = False
    if completed is not None:
        if completed.returncode == 0:
            values = _parse_model_block(completed.stdout)
            if values.get("provider") and values.get("model"):
                return (
                    ModelConfig(
                        profile=profile,
                        provider=values["provider"],
                        model=values["model"],
                        reasoning_effort=values.get("reasoningEffort"),
                        source="dump-config",
                    ),
                    False,
                    tuple(notes),
                )
        else:
            stderr = (completed.stderr or "").strip()
            if "managed exclusively by the Electron application" in stderr:
                managed_by_app = True
                notes.append(f'profile "{profile}" is managed by the Electron app; using its patch file')
            else:
                notes.append(f"dump-config exited {completed.returncode}: {stderr[:200]}")

    patch = _profile_dir(install.home, profile) / "cordis.patch.yml"
    values = _parse_patch_model(patch)
    if values.get("provider") and values.get("model"):
        return (
            ModelConfig(
                profile=profile,
                provider=values["provider"],
                model=values["model"],
                reasoning_effort=values.get("reasoningEffort"),
                source=str(patch),
            ),
            managed_by_app,
            tuple(notes),
        )

    notes.append(f"no agent-default-model provider/model found for profile {profile!r}")
    return None, managed_by_app, tuple(notes)


def probe(
    profile: str = _DEFAULT_PROFILE,
    *,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = _DEFAULT_VERSION_TIMEOUT,
) -> DshProbe:
    """Diagnose DSH availability, model selection and credential readiness."""

    environment = dict(os.environ if env is None else env)
    install: Optional[DshInstall] = None
    notes: list[str] = []
    try:
        install = discover_install(environment, timeout=timeout)
    except DshError as exc:
        notes.append(exc.message)

    model: Optional[ModelConfig] = None
    managed = False
    if install is not None:
        model, managed, model_notes = read_model_config(install, profile, env=environment, timeout=timeout)
        notes.extend(model_notes)
    else:
        managed = False

    home = install.home if install is not None else Path(environment.get("DSH_HOME") or (Path.home() / ".dsh"))
    profile_patch = _profile_dir(home, profile) / "cordis.patch.yml"
    credentials_file = home / ".credentials.yaml"
    credential_set = bool(environment.get(_CREDENTIAL_ENV))
    runnable = install is not None and model is not None
    if profile == "desktop":
        runnable = False
    if runnable and model is not None and model.provider == "deepseek-official" and not credential_set:
        runnable = False

    if not credential_set and profile == _DEFAULT_PROFILE:
        notes.append(
            f"{_CREDENTIAL_ENV} is not set in this environment; the headless deepseek-official route "
            "will fail with MISSING_CREDENTIAL until a key is exported or the web Models page stores one."
        )
    if model is not None and model.provider == "deepseek-account":
        notes.append(
            "provider deepseek-account is normally only usable inside the desktop app; the headless CLI "
            "does not mount the account credentials service."
        )

    return DshProbe(
        install=install,
        profile=profile,
        model=model,
        profile_managed_by_app=managed,
        profile_patch=profile_patch,
        credentials_file=credentials_file,
        credential_env=_CREDENTIAL_ENV,
        credential_env_set=credential_set,
        ready=runnable,
        notes=tuple(notes),
    )


def _parse_json_line(line: str) -> Optional[dict[str, Any]]:
    line = line.strip()
    if not line.startswith(_JSON_EVENT_PREFIX):
        return None
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def parse_events(stdout: str) -> list[dict[str, Any]]:
    """Parse `dsh --json` newline-delimited events, ignoring noise lines."""

    events: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        event = _parse_json_line(line)
        if event is not None:
            events.append(event)
    return events


def _final_error(final: dict[str, Any]) -> tuple[str, str]:
    reason = final.get("reason")
    if isinstance(reason, dict):
        error = reason.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "DSH_UNKNOWN_ERROR")
            message = str(error.get("message") or "DSH turn failed")
            return code, message
        if reason.get("kind") == "error":
            return "DSH_UNKNOWN_ERROR", "DSH turn failed without an error object"
    return "DSH_UNKNOWN_ERROR", "DSH turn failed"


def ask(
    prompt: str,
    *,
    profile: str = _DEFAULT_PROFILE,
    permission_mode: str = "read-only",
    approval_policy: str = "never",
    session_id: Optional[str] = None,
    cwd: Optional[Path | str] = None,
    timeout: float = _DEFAULT_QUERY_TIMEOUT,
    env: Optional[Mapping[str, str]] = None,
    install: Optional[DshInstall] = None,
) -> DshAnswer:
    """Run one non-interactive DSH turn and return its final text.

    The task is written to stdin and the CLI is invoked with the documented
    ``-`` stdin sentinel, so prompts containing option-like text are safe.

    Raises :class:`DshCredentialError` for ``MISSING_CREDENTIAL`` and other
    :class:`DshError` subclasses for protocol/timeout failures.
    """

    if not prompt or not prompt.strip():
        raise ValueError("prompt must not be empty")

    environment = dict(os.environ if env is None else env)
    if install is None:
        install = discover_install(environment)

    command = [
        str(install.launcher),
        "--profile",
        profile,
        "--json",
        "--permission-mode",
        permission_mode,
        "--approval-policy",
        approval_policy,
    ]
    if session_id:
        command += ["--session-id", session_id]
    command += ["-"]

    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=str(cwd) if cwd else None,
            env=environment,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise DshTimeoutError(
            "DSH_TIMEOUT",
            f"DSH did not finish within {timeout:.0f}s (profile={profile}, permission={permission_mode})",
        ) from exc
    elapsed = time.monotonic() - started

    events = parse_events(completed.stdout or "")
    final = next((event for event in reversed(events) if event.get("type") == "final"), None)
    session = next((event.get("sessionId") for event in events if event.get("type") == "session"), None)
    if session is None:
        session = final.get("sessionId") if isinstance(final.get("sessionId"), str) else None

    if final is None:
        raise DshProtocolError(
            "DSH_NO_FINAL_EVENT",
            f"DSH exited {completed.returncode} without a final event",
            stderr=(completed.stderr or "").strip(),
            events=events,
        )

    reason = final.get("reason")
    if isinstance(reason, dict) and reason.get("kind") == "error":
        code, message = _final_error(final)
        stderr = (completed.stderr or "").strip()
        if code == _MISSING_CREDENTIAL:
            raise DshCredentialError(
                code,
                message + f" (export {_CREDENTIAL_ENV} for the headless profile)",
                stderr=stderr,
                events=events,
            )
        raise DshError(code, message, stderr=stderr, events=events)

    if completed.returncode != 0:
        raise DshError(
            "DSH_EXIT_NONZERO",
            f"DSH exited {completed.returncode} but reported a non-error final event",
            stderr=(completed.stderr or "").strip(),
            events=events,
        )

    text = final.get("text")
    if not isinstance(text, str):
        raise DshProtocolError("DSH_BAD_FINAL", "final event has no string text", events=events)

    return DshAnswer(text=text, session_id=session, events=events, stderr=(completed.stderr or "").strip(), elapsed_s=elapsed)


if __name__ == "__main__":  # tiny manual probe: python -m dsh98_plugin.core.dsh_adapter
    status = probe()
    print(json.dumps(status.as_dict(), ensure_ascii=False, indent=2))
    if not status.ready or not status.credential_env_set:
        raise SystemExit(1)
