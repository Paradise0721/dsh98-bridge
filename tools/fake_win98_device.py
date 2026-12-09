#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fake Win98/XP device for Phase 2 MCP acceptance tests.

Not part of the production client.  It pairs against the daemon, polls tasks,
executes a small deterministic subset (chat, sys.info, file.download) and
writes downloads only under its local ``inbox\\`` directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("fake-win98")


class DeviceHttp:
    def __init__(self, base_url: str, token: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _headers(self, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        headers = {"Connection": "close"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        headers.update(extra or {})
        return headers

    def json(self, method: str, path: str, payload: Any = None) -> tuple[int, dict[str, Any]]:
        data = None
        headers = self._headers()
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("gbk")
            headers["Content-Type"] = "application/json; charset=gbk"
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=20) as response:
                body = response.read()
                return int(response.status), json.loads(body.decode("gbk"))
        except urllib.error.HTTPError as exc:
            body = exc.read()
            try:
                value = json.loads(body.decode("gbk"))
            except Exception:
                value = {"error": "HTTP_%s" % exc.code}
            return int(exc.code), value

    def bytes(self, path: str) -> tuple[int, dict[str, str], bytes]:
        request = urllib.request.Request(self.base_url + path, headers=self._headers())
        try:
            with self.opener.open(request, timeout=30) as response:
                return int(response.status), {k.lower(): v for k, v in response.headers.items()}, response.read()
        except urllib.error.HTTPError as exc:
            return int(exc.code), {}, exc.read()


def pair(base_url: str, code: str, name: str, os_name: str, caps: list[str]) -> tuple[str, str]:
    client = DeviceHttp(base_url)
    status, body = client.json("POST", "/pair", {
        "code": code,
        "name": name,
        "os": os_name,
        "proto": 1,
        "caps": caps,
    })
    if status != 200 or not body.get("ok"):
        raise RuntimeError(f"pairing failed: HTTP {status} {body}")
    return body["device_token"], body["device"]["device_id"]


def safe_inbox_path(inbox: Path, name: str) -> Path:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError("unsafe inbox filename")
    target = (inbox / name).resolve(strict=False)
    root = inbox.resolve(strict=False)
    if os.path.normcase(str(target)) != os.path.normcase(str(root)) and not os.path.normcase(str(target)).startswith(
        os.path.normcase(str(root)) + os.sep
    ):
        raise ValueError("inbox path escape")
    return target


def process_task(base_url: str, inbox: Path, task: dict[str, Any]) -> tuple[bool, Any, Optional[str]]:
    kind = task.get("kind")
    payload = task.get("payload") or {}
    if kind == "chat":
        text = payload.get("text", "")
        return True, {"reply": "WIN98-ECHO: " + str(text), "kind": kind}, None
    if kind == "sys.info":
        return True, {"os": "Windows 98 SE", "computer": "FAKE-WIN98", "kind": kind}, None
    if kind == "diag.snapshot":
        return True, {"os": "Win98", "free_memory_kb": 65536, "kind": kind}, None
    if kind == "file.download":
        name = str(payload.get("name") or "")
        target_path = str(payload.get("path") or ("inbox\\" + name))
        normalized = target_path.replace("/", "\\")
        if normalized.lower() != ("inbox\\" + name).lower():
            return False, None, "task target is outside the inbox sandbox"
        try:
            target = safe_inbox_path(inbox, name)
        except ValueError as exc:
            return False, None, str(exc)
        overwrite = bool(payload.get("overwrite"))
        if target.exists() and not overwrite:
            return False, None, "inbox target already exists and overwrite=false"
        url = str(payload.get("url") or "")
        status, headers, data = DeviceHttp(base_url, "").bytes(url)
        if status != 200:
            return False, None, f"download failed HTTP {status}"
        expected_sha = str(payload.get("sha256") or "").lower()
        expected_crc = str(payload.get("crc32") or "").lower()
        actual_sha = hashlib.sha256(data).hexdigest()
        actual_crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
        if expected_sha and actual_sha != expected_sha:
            return False, None, "download SHA-256 mismatch"
        if expected_crc and actual_crc != expected_crc:
            return False, None, "download CRC32 mismatch"
        if headers.get("x-content-sha256", "").lower() != actual_sha:
            return False, None, "daemon SHA-256 header mismatch"
        if headers.get("x-content-crc32", "").lower() != actual_crc:
            return False, None, "daemon CRC32 header mismatch"
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        logger.info("downloaded %s (%s bytes) -> %s", name, len(data), target)
        return True, {
            "path": str(target), "name": name, "size": len(data),
            "sha256": actual_sha, "crc32": actual_crc,
        }, None
    return False, None, f"unsupported task kind {kind!r}"


def report(client: DeviceHttp, task_id: str, status: str, *, result: Any = None, error: Optional[str] = None) -> None:
    payload: dict[str, Any] = {"task_id": task_id, "status": status}
    if result is not None:
        payload["result"] = result
    if error is not None:
        payload["error"] = error
    code, body = client.json("POST", "/result", payload)
    if code == 401:
        raise RuntimeError("device token was revoked")
    if code != 200:
        logger.warning("result report failed: %s %s", code, body)


def run(args: argparse.Namespace) -> int:
    token = args.token
    device_id = ""
    if args.code:
        token, device_id = pair(args.base_url, args.code, args.name, args.os_name, args.caps)
    if not token:
        raise RuntimeError("either --code or --token is required")
    inbox = Path(args.inbox).resolve()
    inbox.mkdir(parents=True, exist_ok=True)
    client = DeviceHttp(args.base_url, token)
    print(json.dumps({"ready": True, "device_id": device_id, "name": args.name}, ensure_ascii=True), flush=True)
    logger.info("fake device ready name=%s id=%s", args.name, device_id)

    last_heartbeat = 0.0
    while True:
        now = time.monotonic()
        if now - last_heartbeat >= args.heartbeat_interval:
            code, body = client.json("POST", "/heartbeat", {})
            if code == 401:
                logger.error("heartbeat unauthorized; exiting")
                return 2
            last_heartbeat = now
        if args.deaf:
            time.sleep(0.5)
            continue
        code, body = client.json("POST", "/poll", {"limit": 10})
        if code == 401:
            logger.error("poll unauthorized; exiting")
            return 2
        if code != 200:
            logger.warning("poll failed: %s %s", code, body)
            time.sleep(1.0)
            continue
        for task in body.get("tasks", []):
            task_id = task.get("task_id")
            if not isinstance(task_id, str):
                continue
            client.json("POST", "/ack", {"task_id": task_id})
            client.json("POST", "/result", {"task_id": task_id, "status": "running"})
            ok, result, error = process_task(args.base_url, inbox, task)
            if ok:
                report(client, task_id, "completed", result=result)
            else:
                report(client, task_id, "failed", error=error or "task failed")
        time.sleep(args.poll_interval)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fake Win98 device for DSH-98 Phase 2 tests")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--code", default="")
    parser.add_argument("--token", default="")
    parser.add_argument("--name", default="Win98-Test")
    parser.add_argument("--os", dest="os_name", default="Win98SE")
    parser.add_argument("--caps", default="chat,sys.info,file.download")
    parser.add_argument("--inbox", required=True)
    parser.add_argument("--deaf", action="store_true", help="heartbeat only; never poll/execute tasks")
    parser.add_argument("--poll-interval", type=float, default=0.15)
    parser.add_argument("--heartbeat-interval", type=float, default=5.0)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args(argv)
    args.caps = [cap.strip() for cap in args.caps.split(",") if cap.strip()]
    try:
        return run(args)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        logger.exception("fake device failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
