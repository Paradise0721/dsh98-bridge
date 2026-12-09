# -*- coding: utf-8 -*-
"""Daemon singleton manager for the DSH-98 bridge.

Responsibilities:

* serialise concurrent starts with a cross-process ``start.lock``;
* reuse a healthy running daemon instead of spawning another one;
* generate the random local ``IPC_SECRET`` before launch and pass it to the
  child through its environment;
* wait for ``GET /health`` and verify the actual ``/ipc/status`` with the
  secret;
* stop the daemon through the authenticated loopback ``POST /shutdown`` so a
  later GUI/MCP process closing never kills the background service.

The manager itself is stateless with respect to devices and tasks; it only
knows how to start, inspect and stop the single daemon process.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

try:  # package import
    from dsh98_plugin.core import daemon as core
except ImportError:  # direct execution
    import daemon as core  # type: ignore[no-redef]


# Windows process creation flags.  DETACHED_PROCESS and CREATE_NO_WINDOW are
# mutually exclusive in practice, so the daemon uses CREATE_NO_WINDOW (plus a
# hidden STARTUPINFO) instead of detaching with a console.
_CREATE_NO_WINDOW = 0x08000000


def _prefer_pythonw(executable: str) -> str:
    """Prefer pythonw.exe beside python.exe so no console window is created."""
    if os.name != "nt":
        return executable
    path = Path(executable)
    name = path.name.lower()
    if not name.startswith("python") or not name.endswith(".exe") or "pythonw" in name:
        return executable
    candidate = path.with_name("pythonw.exe")
    try:
        if candidate.is_file():
            return str(candidate)
    except OSError:
        pass
    return executable


class DaemonError(RuntimeError):
    """Raised when the daemon cannot be started, reached or stopped."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DaemonStatus:
    running: bool
    pid: Optional[int] = None
    http_port: Optional[int] = None
    udp_port: Optional[int] = None
    version: Optional[str] = None
    instance_id: Optional[str] = None
    started_at: Optional[str] = None

    @property
    def base_url(self) -> Optional[str]:
        if not self.running or not self.http_port:
            return None
        return f"http://127.0.0.1:{self.http_port}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "pid": self.pid,
            "http_port": self.http_port,
            "udp_port": self.udp_port,
            "version": self.version,
            "instance_id": self.instance_id,
            "started_at": self.started_at,
            "base_url": self.base_url,
        }


class DaemonManager:
    def __init__(
        self,
        data_dir: Optional[Path | str] = None,
        *,
        http_port: int = core.DEFAULT_HTTP_PORT,
        udp_port: int = core.DEFAULT_UDP_PORT,
        daemon_args: Optional[Sequence[str]] = None,
        python_exe: Optional[str] = None,
        start_timeout: float = 20.0,
        stop_timeout: float = 10.0,
        repo_root: Optional[Path | str] = None,
    ) -> None:
        self.paths = core.RuntimePaths(Path(data_dir) if data_dir is not None else core.default_data_dir())
        self.paths.ensure()
        self.http_port = int(http_port)
        self.udp_port = int(udp_port)
        self.daemon_args = list(daemon_args or [])
        self.python_exe = _prefer_pythonw(python_exe or sys.executable)
        self.start_timeout = float(start_timeout)
        self.stop_timeout = float(stop_timeout)
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]

    # -- public API --------------------------------------------------------
    def ensure_running(self) -> DaemonStatus:
        """Return a healthy singleton, launching the daemon if necessary."""
        lock = core.FileLock(self.paths.start_lock_file, timeout=self.start_timeout)
        if not lock.acquire():
            raise DaemonError("START_LOCK_TIMEOUT", "another process is taking too long to start the daemon")
        try:
            status = self.status()
            if status.running:
                self._verify_ipc_secret(status)
                return status

            state = core.read_state(self.paths)
            if state is not None:
                pid = state.get("pid")
                if core.pid_alive(pid):
                    # Give an in-flight start a short grace period, then refuse
                    # to spawn a second daemon over a live unhealthy process.
                    deadline = time.monotonic() + min(3.0, self.start_timeout)
                    while time.monotonic() < deadline:
                        time.sleep(0.1)
                        status = self.status()
                        if status.running:
                            self._verify_ipc_secret(status)
                            return status
                    raise DaemonError(
                        "DAEMON_UNHEALTHY",
                        f"pid {pid} is alive but /health did not answer; refusing to start a duplicate",
                    )
                self._clear_stale_state()

            secret = secrets.token_hex(32)
            core._atomic_write(self.paths.secret_file, secret.encode("ascii"), mode=0o600)
            try:
                process = self._spawn(secret)
            except OSError as exc:
                raise DaemonError("DAEMON_SPAWN_FAILED", f"could not launch the daemon: {exc}") from exc
            deadline = time.monotonic() + self.start_timeout
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    log_tail = self.tail_log(4000)
                    raise DaemonError(
                        "DAEMON_EXITED",
                        f"daemon exited with code {process.returncode} during startup; log: {log_tail}",
                    )
                status = self.status()
                if status.running:
                    self._ipc_get("/ipc/status", secret=secret, timeout=3.0, port=status.http_port)
                    return status
                time.sleep(0.1)

            self._terminate(process)
            raise DaemonError("DAEMON_START_TIMEOUT", f"daemon did not become healthy within {self.start_timeout:.1f}s")
        finally:
            lock.release()

    def status(self) -> DaemonStatus:
        """Inspect the state file and the live /health endpoint."""
        state = core.read_state(self.paths)
        if not state:
            return DaemonStatus(running=False)
        try:
            pid = int(state.get("pid"))
            port = int(state.get("http_port"))
        except (TypeError, ValueError):
            return DaemonStatus(running=False)
        if not core.pid_alive(pid):
            return DaemonStatus(running=False)
        health = self._health(port)
        if not health or health.get("status") != "ok" or int(health.get("pid", -1)) != pid:
            return DaemonStatus(running=False)
        instance = str(state.get("instance_id") or "")
        if instance and health.get("instance_id") != instance:
            return DaemonStatus(running=False)
        return DaemonStatus(
            running=True,
            pid=pid,
            http_port=port,
            udp_port=int(state.get("udp_port", 0)) or None,
            version=str(state.get("version") or health.get("version") or ""),
            instance_id=instance or None,
            started_at=state.get("started_at"),
        )

    def is_running(self) -> bool:
        return self.status().running

    def health(self, *, timeout: float = 2.0) -> Optional[dict[str, Any]]:
        status = self.status()
        if not status.http_port:
            return None
        return self._health(status.http_port, timeout=timeout)

    def ipc_request(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        raw_body: Optional[bytes] = None,
        content_type: Optional[str] = None,
        timeout: float = 10.0,
        port: Optional[int] = None,
    ) -> dict[str, Any]:
        """Call a daemon /ipc endpoint through the loopback secret.

        MCP and future GUI adapters use this method instead of touching daemon
        state directly.  ``payload`` is UTF-8 JSON; ``raw_body`` is used by the
        file-staging endpoint.
        """
        if payload is not None and raw_body is not None:
            raise DaemonError("IPC_ARGUMENT_CONFLICT", "payload and raw_body are mutually exclusive")
        status = self.status() if port is None else None
        target_port = port or (status.http_port if status is not None else None)
        if not target_port:
            raise DaemonError("DAEMON_UNREACHABLE", "daemon is not running; cannot send an IPC request")
        secret = self.ipc_secret()
        if not secret:
            raise DaemonError("IPC_SECRET_MISSING", "local IPC secret is missing")
        body: Optional[bytes] = None
        request_content_type = content_type
        if raw_body is not None:
            body = raw_body
            request_content_type = request_content_type or "application/octet-stream"
        elif payload is not None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            request_content_type = request_content_type or "application/json; charset=utf-8"
        code, response_body = self._http_request(
            method,
            path,
            port=target_port,
            secret=secret,
            timeout=timeout,
            body=body,
            content_type=request_content_type,
        )
        try:
            value = json.loads(response_body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise DaemonError("IPC_BAD_RESPONSE", f"IPC {path} returned invalid JSON") from exc
        if code != 200:
            if isinstance(value, dict):
                code_name = str(value.get("error") or f"IPC_HTTP_{code}")
                message = str(value.get("message") or f"IPC {path} returned HTTP {code}")
            else:
                code_name = f"IPC_HTTP_{code}"
                message = f"IPC {path} returned HTTP {code}"
            raise DaemonError(code_name, message)
        if not isinstance(value, dict):
            raise DaemonError("IPC_BAD_RESPONSE", f"IPC {path} returned a non-object")
        return value

    def ipc_secret(self) -> Optional[str]:
        try:
            value = self.paths.secret_file.read_text(encoding="ascii").strip()
        except OSError:
            return None
        return value or None

    def _verify_ipc_secret(self, status: DaemonStatus) -> None:
        secret = self.ipc_secret()
        if not secret:
            raise DaemonError("IPC_SECRET_MISSING", "daemon is running but the local IPC secret file is missing")
        self._ipc_get("/ipc/status", secret=secret, timeout=3.0, port=status.http_port)

    def stop(self, *, force: bool = False) -> bool:
        """Stop the singleton through the authenticated loopback endpoint."""
        lock = core.FileLock(self.paths.start_lock_file, timeout=self.start_timeout)
        if not lock.acquire():
            raise DaemonError("START_LOCK_TIMEOUT", "could not acquire the start lock to stop the daemon")
        try:
            status = self.status()
            if not status.running:
                self._clear_stale_state()
                return False
            secret = self.ipc_secret()
            if not secret:
                raise DaemonError("IPC_SECRET_MISSING", "daemon is running but the local IPC secret file is missing")
            try:
                code, _body = self._http_request(
                    "POST", "/shutdown", port=status.http_port, secret=secret, timeout=5.0, body=b""
                )
                if code not in (200, 202):
                    raise DaemonError("SHUTDOWN_REJECTED", f"shutdown endpoint returned HTTP {code}")
            except DaemonError:
                raise

            deadline = time.monotonic() + self.stop_timeout
            while time.monotonic() < deadline:
                if not core.pid_alive(status.pid):
                    self._clear_stale_state()
                    return True
                time.sleep(0.1)
            if force and status.pid:
                try:
                    os.kill(status.pid, signal.SIGTERM)
                except OSError:
                    pass
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if not core.pid_alive(status.pid):
                        self._clear_stale_state()
                        return True
                    time.sleep(0.1)
            raise DaemonError("DAEMON_STOP_TIMEOUT", f"daemon pid {status.pid} did not stop in {self.stop_timeout:.1f}s")
        finally:
            lock.release()

    def tail_log(self, limit: int = 4000) -> str:
        try:
            data = self.paths.log_file.read_bytes()
        except OSError:
            return ""
        return data[-max(1, limit):].decode("utf-8", errors="replace")

    # -- internals ---------------------------------------------------------
    def _spawn(self, secret: str) -> subprocess.Popen:
        command = [
            self.python_exe,
            "-m",
            "dsh98_plugin.core.daemon",
            "--data-dir",
            str(self.paths.data_dir),
            "--http-port",
            str(self.http_port),
            "--udp-port",
            str(self.udp_port),
        ] + self.daemon_args
        env = os.environ.copy()
        env["DSH98_IPC_SECRET"] = secret
        existing_pythonpath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(self.repo_root) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
        log_handle = self.paths.log_file.open("ab")
        try:
            kwargs: dict[str, Any] = {
                "cwd": str(self.repo_root),
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": log_handle,
                "stderr": subprocess.STDOUT,
                "close_fds": True,
            }
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                kwargs["startupinfo"] = startupinfo
                # No DETACHED_PROCESS here: it conflicts with CREATE_NO_WINDOW.
                # CREATE_NO_WINDOW already gives the daemon no console, and the
                # child survives the short-lived launcher process.
                kwargs["creationflags"] = _CREATE_NO_WINDOW | core._CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True
            return subprocess.Popen(command, **kwargs)
        finally:
            log_handle.close()

    def _terminate(self, process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

    def _clear_stale_state(self) -> None:
        state = core.read_state(self.paths)
        if state is not None and core.pid_alive(state.get("pid")):
            return
        for path in (self.paths.state_file, self.paths.secret_file):
            try:
                path.unlink()
            except OSError:
                pass

    def _health(self, port: int, *, timeout: float = 1.5) -> Optional[dict[str, Any]]:
        try:
            code, body = self._http_request("GET", "/health", port=port, timeout=timeout)
        except DaemonError:
            return None
        if code != 200:
            return None
        try:
            value = json.loads(body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    def _ipc_get(self, path: str, *, secret: str, timeout: float = 3.0,
                 port: Optional[int] = None) -> dict[str, Any]:
        target_port = port or (self.status().http_port or 0)
        code, body = self._http_request("GET", path, port=target_port, secret=secret, timeout=timeout)
        if code != 200:
            raise DaemonError("IPC_HEALTH_FAILED", f"authenticated IPC {path} returned HTTP {code}")
        try:
            value = json.loads(body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise DaemonError("IPC_BAD_RESPONSE", f"authenticated IPC {path} returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise DaemonError("IPC_BAD_RESPONSE", f"authenticated IPC {path} returned a non-object")
        return value

    def _http_request(
        self,
        method: str,
        path: str,
        *,
        port: int,
        secret: Optional[str] = None,
        timeout: float = 3.0,
        body: Optional[bytes] = None,
        content_type: Optional[str] = None,
    ) -> tuple[int, bytes]:
        if not port:
            raise DaemonError("NO_PORT", "daemon HTTP port is unknown")
        url = f"http://127.0.0.1:{port}{path}"
        headers = {"Connection": "close"}
        if secret:
            headers["X-IPC-Secret"] = secret
        if body is not None:
            headers["Content-Length"] = str(len(body))
            headers["Content-Type"] = content_type or "application/json; charset=utf-8"
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        # Health/IPC requests must never be routed through a system proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DaemonError("DAEMON_UNREACHABLE", f"cannot reach daemon at {url}: {exc}") from exc


# ---------------------------------------------------------------------------
# CLI (status / start / stop) - useful for operators and tests
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DSH-98 daemon singleton manager")
    parser.add_argument("action", choices=("status", "start", "stop"), nargs="?", default="status")
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--http-port", type=int, default=core.DEFAULT_HTTP_PORT)
    parser.add_argument("--udp-port", type=int, default=core.DEFAULT_UDP_PORT)
    parser.add_argument("--chat-backend", choices=("dsh", "echo"), default="dsh")
    parser.add_argument("--start-timeout", type=float, default=20.0)
    parser.add_argument("--stop-timeout", type=float, default=10.0)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else None
    daemon_args = ["--chat-backend", args.chat_backend] if args.chat_backend != "dsh" else []
    manager = DaemonManager(
        data_dir,
        http_port=args.http_port,
        udp_port=args.udp_port,
        daemon_args=daemon_args,
        start_timeout=args.start_timeout,
        stop_timeout=args.stop_timeout,
    )
    try:
        if args.action == "status":
            print(json.dumps(manager.status().as_dict(), ensure_ascii=True, indent=2))
            return 0
        if args.action == "start":
            print(json.dumps(manager.ensure_running().as_dict(), ensure_ascii=True, indent=2))
            return 0
        stopped = manager.stop()
        print(json.dumps({"stopped": stopped}, ensure_ascii=True))
        return 0
    except DaemonError as exc:
        print(json.dumps({"error": exc.code, "message": exc.message}, ensure_ascii=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
