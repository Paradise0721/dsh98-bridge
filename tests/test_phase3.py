#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 3 Step 3.2 acceptance tests: Win98/XP C89+GBK client.

Static checks
    * client/main.c decodes as GBK (CP936) and holds GBK UI strings
    * no `//`, no C99 constructs, declarations precede statements (pycparser
      AST walk), no SetConsoleOutputCP/SetConsoleCP, no CreatePipe
    * CreateThread is called with a valid thread-id address, WSAStartup uses
      MAKEWORD(1, 1), COMSPEC output uses temp-file redirection
    * client/dsh98.exe is a 32-bit PE GUI image importing wsock32.dll and
      carrying the icon + version resources

Runtime checks (real daemon on ephemeral ports, chat backend "echo")
    * build.bat client -> client\\dsh98.exe with 0 warnings / 0 errors
    * build.bat clienttest -> build\\dsh98_clienttest.exe, a console harness
      compiled from the very same main.c
    * pairing, registration, heartbeat, polling, ACK/result state machine
    * sys.info, diag.snapshot, fs.list, fs.read, chat, file.download tasks
    * persisted device token reuse, offline queueing and the cancel path
    * UDP DISCOVER_DSH98_HOST auto discovery
    * v1.2.0 隐藏敏感信息: the real GUI checkbox masks the host/pairing-code
      controls, status, log, task list and both pagers (session + archive),
      while the on-disk transcripts stay raw; unchecking restores everything

The production GUI binary is never launched (it would open a window and block
a headless CLI); its protocol layer is exercised through the harness build.

Run from the repository root:

    python tests/test_phase3.py
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dsh98_plugin.core.daemon_manager import DaemonError, DaemonManager  # noqa: E402

SOURCE = REPO / "client" / "main.c"
RESOURCE = REPO / "client" / "dsh98.rc"
ICON = REPO / "assets" / "dsh98.ico"
EXE = REPO / "client" / "dsh98.exe"
HARNESS = REPO / "build" / "dsh98_clienttest.exe"
CLIENT_CONFIG = REPO / "build" / "dsh98_client.ini"
CLIENT_SHARE = REPO / "build" / "share"
CLIENT_INBOX = REPO / "build" / "inbox"
GUI_INBOX = REPO / "client" / "inbox"

CHECK_COUNT = 0
FAIL = 0


def check(condition: Any, message: str) -> None:
    global CHECK_COUNT
    if not condition:
        raise AssertionError(message)
    CHECK_COUNT += 1
    print(f"  PASS {message}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def run_command(command: list[str], *, timeout: float = 240.0, cwd: Optional[Path] = None,
                env: Optional[dict[str, str]] = None) -> tuple[int, str]:
    completed = subprocess.run(
        command,
        cwd=str(cwd or REPO),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )
    return completed.returncode, completed.stdout.decode("gbk", errors="replace")


# ---------------------------------------------------------------------------
# Source-level verification
# ---------------------------------------------------------------------------
def strip_c_comments(text: str) -> str:
    """Remove comments while leaving string and character literals intact."""
    output = []
    index = 0
    length = len(text)
    state = "code"
    while index < length:
        char = text[index]
        nxt = text[index + 1] if index + 1 < length else ""
        if state == "code":
            if char == "/" and nxt == "*":
                state = "block"
                index += 2
                continue
            if char == "/" and nxt == "/":
                state = "line"
                index += 2
                continue
            output.append(char)
            if char == '"':
                state = "string"
            elif char == "'":
                state = "char"
            index += 1
            continue
        if state == "block":
            if char == "*" and nxt == "/":
                state = "code"
                index += 2
                continue
            index += 1
            continue
        if state == "line":
            if char == "\n":
                state = "code"
                output.append(char)
            index += 1
            continue
        if state in ("string", "char"):
            output.append(char)
            if char == "\\":
                if index + 1 < length:
                    output.append(text[index + 1])
                index += 2
                continue
            if (state == "string" and char == '"') or (state == "char" and char == "'"):
                state = "code"
            index += 1
            continue
    return "".join(output)


C89_FORBIDDEN_PATTERNS = [
    (r"\blong\s+long\b", "C99 long long"),
    (r"\binline\b", "C99 inline"),
    (r"\brestrict\b", "C99 restrict"),
    (r"#include\s*<stdint\.h>", "C99 stdint.h"),
    (r"#include\s*<stdbool\.h>", "C99 stdbool.h"),
    (r"\b_Bool\b", "C99 _Bool"),
    (r"\bsnprintf\s*\(", "C99 snprintf"),
    (r"\bvsnprintf\s*\(", "C99 vsnprintf"),
    (r"\bfor\s*\(\s*(?:int|char|long|short|unsigned|signed|double|float|size_t)\b",
     "C99 declaration inside for"),
]

FAKE_PRELUDE = r"""
typedef unsigned int size_t;
typedef int ptrdiff_t;
typedef unsigned long DWORD;
typedef unsigned long *LPDWORD;
typedef unsigned long ULONG;
typedef unsigned int UINT;
typedef unsigned short WORD;
typedef unsigned short WCHAR;
typedef unsigned short u_short;
typedef unsigned long u_long;
typedef unsigned char BYTE;
typedef char CHAR;
typedef int BOOL;
typedef void *HANDLE;
typedef void *HWND;
typedef void *HINSTANCE;
typedef void *HMODULE;
typedef void *FARPROC;
typedef void *HICON;
typedef void *HCURSOR;
typedef void *HBRUSH;
typedef void *HFONT;
typedef void *HMENU;
typedef void *HDC;
typedef void *HBITMAP;
typedef void *HGDIOBJ;
typedef void *LPVOID;
typedef char *LPSTR;
typedef const char *LPCSTR;
typedef long LPARAM;
typedef unsigned int WPARAM;
typedef long LRESULT;
typedef unsigned int SOCKET;
typedef char *va_list;
typedef struct __stdio_file FILE;
typedef struct _CRITICAL_SECTION { int spare; } CRITICAL_SECTION;
typedef struct _SYSTEMTIME { WORD wYear; WORD wMonth; WORD wDayOfWeek; WORD wDay;
    WORD wHour; WORD wMinute; WORD wSecond; WORD wMilliseconds; } SYSTEMTIME;
typedef struct _MEMORYSTATUS { DWORD dwLength; DWORD dwMemoryLoad; DWORD dwTotalPhys;
    DWORD dwAvailPhys; } MEMORYSTATUS;
typedef struct _OSVERSIONINFOA { DWORD dwOSVersionInfoSize; DWORD dwMajorVersion;
    DWORD dwMinorVersion; DWORD dwBuildNumber; DWORD dwPlatformId;
    char szCSDVersion[128]; } OSVERSIONINFOA;
typedef struct _FILETIME { DWORD dwLowDateTime; DWORD dwHighDateTime; } FILETIME;
typedef struct _WIN32_FIND_DATAA { DWORD dwFileAttributes; DWORD nFileSizeLow;
    DWORD nFileSizeHigh; FILETIME ftLastWriteTime; char cFileName[260]; } WIN32_FIND_DATAA;
typedef struct _STARTUPINFOA { DWORD cb; DWORD dwFlags; WORD wShowWindow; } STARTUPINFOA;
typedef struct _PROCESS_INFORMATION { HANDLE hProcess; HANDLE hThread; DWORD dwProcessId;
    DWORD dwThreadId; } PROCESS_INFORMATION;
typedef struct _WSADATA { WORD wVersion; WORD wHighVersion; char szDescription[257]; } WSADATA;
struct in_addr { unsigned long s_addr; };
struct sockaddr_in { short sin_family; u_short sin_port; struct in_addr sin_addr;
    char sin_zero[8]; };
struct hostent { char *h_name; char **h_addr_list; short h_length; };
struct timeval { long tv_sec; long tv_usec; };
typedef struct _fd_set { unsigned int fd_count; SOCKET fd_array[64]; } fd_set;
typedef struct _RECT { long left; long top; long right; long bottom; } RECT;
typedef struct _POINT { long x; long y; } POINT;
typedef struct _MINMAXINFO { POINT ptReserved; POINT ptMaxSize; POINT ptMaxPosition;
    POINT ptMinTrackSize; POINT ptMaxTrackSize; } MINMAXINFO;
typedef struct _MSG { HWND hwnd; UINT message; WPARAM wParam; LPARAM lParam;
    DWORD time; POINT pt; } MSG;
typedef struct _WNDCLASSA { UINT style; LRESULT (*lpfnWndProc)(HWND, UINT, WPARAM, LPARAM);
    int cbClsExtra; int cbWndExtra; HINSTANCE hInstance; HICON hIcon; HCURSOR hCursor;
    HBRUSH hbrBackground; LPCSTR lpszMenuName; LPCSTR lpszClassName; } WNDCLASSA;
typedef struct _OPENFILENAMEA { DWORD lStructSize; HWND hwndOwner; LPCSTR lpstrFilter;
    LPSTR lpstrFile; DWORD nMaxFile; LPCSTR lpstrInitialDir; DWORD Flags; } OPENFILENAMEA;
typedef long time_t;
struct tm { int tm_sec; int tm_min; int tm_hour; int tm_mday; int tm_mon;
    int tm_year; int tm_wday; int tm_yday; int tm_isdst; };
typedef struct _PROCESSENTRY32 { DWORD dwSize; DWORD cntThreads;
    DWORD th32ParentProcessID; long pcPriClassBase; DWORD dwFlags;
    char szExeFile[260]; DWORD th32ProcessID; } PROCESSENTRY32;
typedef struct _EVENTLOGRECORD { DWORD Length; DWORD Reserved; DWORD RecordNumber;
    DWORD TimeGenerated; DWORD TimeWritten; DWORD EventID; WORD EventType;
    WORD NumStrings; WORD EventCategory; WORD ReservedFlags; DWORD ClosingRecordNumber;
    DWORD StringOffset; DWORD UserSidLength; DWORD UserSidOffset; DWORD DataLength;
    DWORD DataOffset; } EVENTLOGRECORD;
typedef struct _GUID { DWORD Data1; WORD Data2; WORD Data3; BYTE Data4[8]; } GUID;
typedef struct tagBITMAPINFOHEADER { DWORD biSize; long biWidth; long biHeight;
    WORD biPlanes; WORD biBitCount; DWORD biCompression; DWORD biSizeImage;
    long biXPelsPerMeter; long biYPelsPerMeter; DWORD biClrUsed;
    DWORD biClrImportant; } BITMAPINFOHEADER;
typedef struct tagRGBQUAD { BYTE rgbBlue; BYTE rgbGreen; BYTE rgbRed;
    BYTE rgbReserved; } RGBQUAD;
typedef struct tagBITMAPINFO { BITMAPINFOHEADER bmiHeader; RGBQUAD bmiColors[1]; } BITMAPINFO;
"""


def mini_preprocess(text: str, defined: set[str]) -> str:
    """Resolve conditionals and expand simple object-like macros.

    Function-like macros are left as calls because pycparser parses those
    fine; object-like macros must be expanded because they appear in string
    literal concatenation and array dimensions.
    """
    output: list[str] = []
    stack: list[tuple[bool, bool]] = []  # (parent_active, active)
    macros: dict[str, str] = {}

    def active() -> bool:
        return stack[-1][1] if stack else True

    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith("#"):
            directive = stripped[1:].strip()
            if directive.startswith("define "):
                joined = directive[len("define "):]
                while stripped.endswith("\\") and index + 1 < len(lines):
                    index += 1
                    stripped = lines[index].strip()
                    joined = joined.rstrip("\\").rstrip() + " " + stripped
                if "(" not in joined.split(" ")[0]:
                    name, _, body = joined.partition(" ")
                    macros[name] = body.strip()
                index += 1
                continue
            # Skip remaining multi-line directives (continuation lines).
            if directive.startswith(("include", "pragma", "undef", "error", "line")):
                while stripped.endswith("\\") and index + 1 < len(lines):
                    index += 1
                    stripped = lines[index].strip()
                index += 1
                continue
            if directive.startswith("ifdef "):
                name = directive[6:].strip()
                parent = active()
                stack.append((parent, parent and name in defined))
                index += 1
                continue
            if directive.startswith("ifndef "):
                name = directive[7:].strip()
                parent = active()
                stack.append((parent, parent and name not in defined))
                index += 1
                continue
            if directive.startswith("if "):
                expression = directive[3:].strip()
                match = re.fullmatch(r"defined\s*\(\s*(\w+)\s*\)", expression)
                negated = re.fullmatch(r"!\s*defined\s*\(\s*(\w+)\s*\)", expression)
                parent = active()
                if match:
                    stack.append((parent, parent and match.group(1) in defined))
                elif negated:
                    stack.append((parent, parent and negated.group(1) not in defined))
                else:
                    raise AssertionError(f"unsupported #if expression in client source: {expression}")
                index += 1
                continue
            if directive.startswith("else"):
                if not stack:
                    raise AssertionError("#else without #if")
                parent, previous = stack.pop()
                stack.append((parent, parent and not previous))
                index += 1
                continue
            if directive.startswith("endif"):
                if not stack:
                    raise AssertionError("#endif without #if")
                stack.pop()
                index += 1
                continue
            raise AssertionError(f"unsupported preprocessor directive: {directive}")
        if active():
            output.append(line)
        index += 1
    if stack:
        raise AssertionError("unbalanced preprocessor conditionals in client source")
    combined = "\n".join(output)
    # Expand object-like macros (two passes cover one level of nesting).
    for _ in range(2):
        changed = False
        for name in sorted(macros, key=len, reverse=True):
            if not macros[name]:
                continue
            pattern = rf"\b{re.escape(name)}\b"
            replaced = re.sub(pattern, macros[name].replace("\\", "\\\\"), combined)
            if replaced != combined:
                combined = replaced
                changed = True
        if not changed:
            break
    return combined


def parse_client_variant(source_text: str, headless: bool) -> Any:
    from pycparser import c_parser  # imported lazily so the rest still runs without it

    defined = {"DSH98_HEADLESS_TEST"} if headless else set()
    body = mini_preprocess(source_text, defined)
    body = strip_c_comments(body)
    # Calling-convention macros have no meaning for the parser.
    for macro in ("WINAPI", "CALLBACK", "APIENTRY"):
        body = re.sub(rf"\b{macro}\b", "", body)
    combined = FAKE_PRELUDE + "\n" + body
    parser = c_parser.CParser()
    return parser.parse(combined, filename=str(SOURCE))


def walk_ast(node: Any):
    """Depth-first walk that tolerates pycparser's mixed list/single children."""
    yield node
    for _attribute, child in node.children():
        if child is None:
            continue
        if isinstance(child, list):
            for item in child:
                yield from walk_ast(item)
        elif hasattr(child, "children"):
            yield from walk_ast(child)


def declaration_order_violations(tree: Any) -> list[str]:
    from pycparser import c_ast

    class Checker(c_ast.NodeVisitor):
        def __init__(self) -> None:
            self.violations: list[str] = []

        def visit_Compound(self, node: Any) -> None:
            seen_statement = False
            for item in node.block_items or []:
                if isinstance(item, c_ast.Decl):
                    if seen_statement:
                        self.violations.append(
                            f"declaration after statement near line {item.coord.line}")
                elif isinstance(item, c_ast.Label):
                    continue
                else:
                    seen_statement = True
            self.generic_visit(node)

    checker = Checker()
    checker.visit(tree)
    return checker.violations


def find_calls(tree: Any, name: str) -> list[Any]:
    from pycparser import c_ast

    calls: list[Any] = []
    for node in walk_ast(tree):
        if isinstance(node, c_ast.FuncCall) and isinstance(node.name, c_ast.ID):
            if node.name.name == name:
                calls.append(node)
    return calls


def identifiers(tree: Any) -> set[str]:
    from pycparser import c_ast

    names: set[str] = set()
    for node in walk_ast(tree):
        if isinstance(node, c_ast.ID):
            names.add(node.name)
    return names


def pe_summary(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    if data[:2] != b"MZ":
        raise AssertionError(f"{path.name} is not an MZ image")
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_offset:pe_offset + 4] != b"PE\0\0":
        raise AssertionError(f"{path.name} has no PE signature")
    machine, section_count = struct.unpack_from("<HH", data, pe_offset + 4)
    optional_offset = pe_offset + 24
    magic = struct.unpack_from("<H", data, optional_offset)[0]
    subsystem = struct.unpack_from("<H", data, optional_offset + 68)[0]
    size_of_optional = struct.unpack_from("<H", data, pe_offset + 20)[0]
    section_offset = optional_offset + size_of_optional
    sections = []
    for index in range(section_count):
        base = section_offset + index * 40
        name = data[base:base + 8].rstrip(b"\0").decode("ascii", errors="replace")
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, base + 8)
        sections.append({
            "name": name, "vaddr": virtual_address, "vsize": virtual_size,
            "raw": raw_pointer, "raw_size": raw_size,
        })

    def rva_to_offset(rva: int) -> Optional[int]:
        for entry in sections:
            start = entry["vaddr"]
            end = start + max(entry["vsize"], entry["raw_size"])
            if start <= rva < end:
                return entry["raw"] + (rva - start)
        return None

    import_rva, import_size = struct.unpack_from("<II", data, optional_offset + 104)
    imports: list[str] = []
    functions: list[str] = []
    if import_rva:
        offset = rva_to_offset(import_rva)
        while offset is not None and offset + 20 <= len(data):
            description = struct.unpack_from("<IIIII", data, offset)
            original_thunk, timestamp, forwarder, name_rva, first_thunk = description
            if name_rva == 0 and original_thunk == 0 and first_thunk == 0:
                break
            name_offset = rva_to_offset(name_rva)
            if name_offset is None:
                break
            end = data.index(b"\0", name_offset)
            imports.append(data[name_offset:end].decode("ascii", errors="replace"))
            thunk_rva = original_thunk or first_thunk
            thunk_offset = rva_to_offset(thunk_rva) if thunk_rva else None
            while thunk_offset is not None and thunk_offset + 4 <= len(data):
                value = struct.unpack_from("<I", data, thunk_offset)[0]
                if value == 0:
                    break
                if not (value & 0x80000000):
                    hint_offset = rva_to_offset(value)
                    if hint_offset is not None:
                        function_end = data.index(b"\0", hint_offset + 2)
                        functions.append(data[hint_offset + 2:function_end].decode("ascii", errors="replace"))
                thunk_offset += 4
            offset += 20
    return {
        "machine": machine,
        "subsystem": subsystem,
        "magic": magic,
        "sections": sections,
        "imports": imports,
        "functions": functions,
        "data": data,
    }


def resource_present(path: Path, resource_type: int, resource_id: int) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LoadLibraryExW.restype = ctypes.c_void_p
    kernel32.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
    kernel32.FreeLibrary.argtypes = [ctypes.c_void_p]
    kernel32.FindResourceW.restype = ctypes.c_void_p
    kernel32.FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    module = kernel32.LoadLibraryExW(str(path), None, 0x00000002)  # LOAD_LIBRARY_AS_DATAFILE
    if not module:
        return False
    try:
        found = kernel32.FindResourceW(ctypes.c_void_p(module), ctypes.c_void_p(resource_id),
                                       ctypes.c_void_p(resource_type))
        return bool(found)
    finally:
        kernel32.FreeLibrary(ctypes.c_void_p(module))


def test_source_static() -> str:
    section("client source: GBK encoding, C89, Win98 rules")
    raw = SOURCE.read_bytes()
    check(bool(raw), "client/main.c exists")
    check(not raw.startswith(b"\xef\xbb\xbf"), "client/main.c has no UTF-8 BOM")
    try:
        text = raw.decode("gbk")
    except UnicodeDecodeError as exc:
        raise AssertionError(f"client/main.c is not valid GBK/CP936: {exc}") from exc
    check(True, "client/main.c decodes strictly as GBK (CP936)")
    check("任务" in text and "配对" in text and "客户端" in text,
          "client/main.c carries Simplified Chinese UI strings")

    code = strip_c_comments(text)
    check("//" not in code, "no // comments (C89 only)")
    for pattern, label in C89_FORBIDDEN_PATTERNS:
        check(re.search(pattern, code) is None, f"no {label}")
    check("SetConsoleOutputCP" not in code, "SetConsoleOutputCP is never called")
    check("SetConsoleCP" not in code, "SetConsoleCP is never called")
    check("CreatePipe" not in code, "no anonymous pipe based COMSPEC capture")
    check('GetTempFileNameA' in code and '/c %s > \\"%s\\"' in code,
          "COMSPEC output uses temp-file redirection")
    check("DSH98_PROCESS_WAIT_MS" in code and "15000" in code,
          "COMSPEC child process uses the 15000 ms reap timeout")
    check(re.search(r"WSAStartup\s*\(\s*MAKEWORD\s*\(\s*1\s*,\s*1\s*\)", code) is not None,
          "Winsock 1.1 WSAStartup(MAKEWORD(1, 1), ...)")
    check("wsock32.lib" in (REPO / "build.bat").read_text(encoding="utf-8", errors="replace"),
          "build.bat links wsock32.lib")

    # Resource script + icon
    resource_text = RESOURCE.read_text(encoding="utf-8")
    check("ICON" in resource_text and "dsh98.ico" in resource_text,
          "client/dsh98.rc declares the icon resource")
    check(ICON.is_file(), "assets/dsh98.ico exists for the resource compiler")

    # AST level verification (strict C89 declaration order, API usage shapes)
    from pycparser import c_ast

    gui_tree = parse_client_variant(text, headless=False)
    headless_tree = parse_client_variant(text, headless=True)
    check(True, "client/main.c parses as C89 in both build variants (pycparser)")
    gui_violations = declaration_order_violations(gui_tree)
    check(not gui_violations, f"GUI variant declares all locals at block top ({gui_violations[:3]})")
    headless_violations = declaration_order_violations(headless_tree)
    check(not headless_violations,
          f"harness variant declares all locals at block top ({headless_violations[:3]})")

    thread_calls = find_calls(gui_tree, "CreateThread")
    check(len(thread_calls) >= 1, "GUI build creates the worker with CreateThread")

    def call_arguments(call: Any) -> list[Any]:
        if call.args is None:
            return []
        if isinstance(call.args, c_ast.ExprList):
            return list(call.args.exprs)
        return [call.args]

    ok_thread_id = True
    for call in thread_calls:
        arguments = call_arguments(call)
        if len(arguments) != 6 or not isinstance(arguments[5], c_ast.UnaryOp):
            ok_thread_id = False
        elif arguments[5].op != "&":
            ok_thread_id = False
    check(ok_thread_id, "every CreateThread passes &dwThreadId (never NULL)")

    startup_calls = find_calls(gui_tree, "WSAStartup")
    check(len(startup_calls) == 1, "one WSAStartup call in the GUI entry point")
    startup_arguments = call_arguments(startup_calls[0])
    first_argument = startup_arguments[0]
    check(isinstance(first_argument, c_ast.FuncCall)
          and isinstance(first_argument.name, c_ast.ID)
          and first_argument.name.name == "MAKEWORD",
          "WSAStartup receives MAKEWORD(...)")
    numbers = [int(argument.value) for argument in call_arguments(first_argument)]
    check(numbers == [1, 1], "WSAStartup requests Winsock 1.1 exactly")

    gui_names = identifiers(gui_tree)
    check("SetConsoleOutputCP" not in gui_names and "SetConsoleCP" not in gui_names,
          "no console code page API is referenced in the AST")
    check("MessageBoxA" in gui_names, "GUI uses native MessageBoxA for user feedback")
    check("CreateWindowExA" in gui_names and "RegisterClassA" in gui_names,
          "GUI is built on pure Win32 controls (no Tkinter/no extra runtime)")
    check("客户端不支持该任务类型" in text,
          "client explicitly rejects task kinds outside its capability set")
    check("inbox 文件名校验失败" in text and "safe_inbox_name" in code,
          "client re-validates inbox filenames before writing")

    # --- data precision fixes (bytes vs MB, real build number, >2 GB disks) ---
    check("LOWORD(info.dwBuildNumber)" in code,
          "client extracts the real WIN_98_9X build from LOWORD(dwBuildNumber)")
    check("memory_total_kb" not in code and "dwTotalPhys / 1024" not in code,
          "client never mislabels GlobalMemoryStatus bytes as KB")
    check("memory_total_bytes" in code and "memory_total_mb" in code
          and "bytes_to_mb" in code and "524288UL" in code and "1048576UL" in code,
          "client stores physical memory in bytes and rounds MB with safe 32-bit arithmetic")
    check("GetDiskFreeSpaceExA" in code and "GetProcAddress" in code
          and "GetDiskFreeSpaceA" in code,
          "client prefers dynamically loaded GetDiskFreeSpaceExA with a 9x fallback")

    # --- v1.0.1: long chat text, GBK-safe chunking, low-resolution layout ---
    check("state_log_text" in code and "gbk_chunk_length" in code,
          "client has a dedicated long-text log path instead of fixed 512-byte lines")
    check("DSH98_LOG_CHUNK" in code and "0x81" in code and "0xFE" in code,
          "long-text chunks are cut on GBK double-byte boundaries (0x81..0xFE)")
    check(re.search(r"#define\s+DSH98_CHAT_MAX\s+32768", code) is not None,
          "chat input buffer/limit raised to 32768 bytes")
    check("EM_SETLIMITTEXT" in code and "(DSH98_CHAT_MAX - 1)" in code,
          "chat EDIT control limit follows the 32 KB budget")
    check("SPI_GETWORKAREA" in code and "SystemParametersInfoA" in code
          and "gui_min_track_size" in code,
          "window bounds and minimum size follow the desktop work area")

    # --- v1.1.0: CRLF preservation, spill-to-file, 16 KB pager -------------
    check("sb_normalize_crlf" in code and '"\\r\\n"' in code,
          "client normalises lone LF/CR to CRLF before display")
    check("client_log_chat_reply" in code and "write_reply_file" in code,
          "long replies are spilled to inbox via the spill-aware logger")
    check(re.search(r"#define\s+DSH98_REPLY_SPILL_WIN9X\s+3000", code) is not None
          and re.search(r"#define\s+DSH98_REPLY_SPILL_NT5\s+16000", code) is not None,
          "reply spill threshold is 3,000 bytes on win9x and 16,000 on nt5")
    check(re.search(r"#define\s+DSH98_VIEW_PAGE\s+16384", code) is not None
          and "viewer_render" in code and "page_start" in code,
          "16 KB paged reader is implemented")
    check("GetOpenFileNameA" in code and "comdlg32.lib" in
          (REPO / "build.bat").read_text(encoding="utf-8", errors="replace"),
          "paged reader can open a chat file through the common dialog")
    check("WM_SETREDRAW" in code,
          "batch log appends suspend repainting")
    check("DSH98_VIEWER_CLASS" in code and "IDC_VIEWER_NEXT" in code,
          "the reader window exposes prev/next controls")

    # --- v1.2.0: new conversation, archive dialog, session transcript ----
    check(re.search(r'#define\s+DSH98_CLIENT_VERSION\s+"1\.4\.0"', code) is not None,
          "client version constant is 1.4.0 (resume + controlled pull release)")
    check("1.1.0" not in code and "1.1.0.0" not in resource_text,
          "no stale 1.1.0 version string remains")
    check("IDC_NEWCHAT" in code and "IDC_ARCHIVE" in code
          and '"新建对话"' in text and '"历史归档"' in text,
          "the bottom control area exposes 新建对话 and 历史归档 buttons")
    check('"/chat/new"' in text and '"/chat/sessions"' in text
          and "/chat/sessions/%s/activate" in text and "/chat/sessions/%s" in text,
          "the client calls POST /chat/new, GET /chat/sessions and activate/transcript endpoints")
    check("session_append_turn" in code and "session_" in text,
          "completed turns are appended to inbox\\session_<id>.txt")
    check('"archive_%s.txt"' in text and '"%s.part"' in text and "MoveFileA" in code,
          "archives are written through .part + MoveFileA into inbox\\archive_<id>.txt")
    check("archive_dialog_run" in code and "IDC_ARCHIVE_LIST" in code
          and "IDC_ARCHIVE_VIEW" in code and "IDC_ARCHIVE_ACTIVATE" in code,
          "历史归档 opens a native modal dialog with 查看归档/切换继续/关闭")
    check("EnableWindow" in code, "the archive dialog disables its owner while modal")
    check("DSH98_WM_ARCHIVE_LIST" in code and "DSH98_WM_ARCHIVE_OPEN" in code,
          "worker results return to the UI thread through WM_APP messages")
    check("open_viewer" in code and "session_" in code and "chat_inbox_latest" in code,
          "查看全文 prefers the continuous session transcript with a chat_*.txt fallback")
    check("1,4,0,0" in resource_text and "1.4.0.0" in resource_text,
          "client/dsh98.rc carries version 1.4.0.0")

    # --- v1.2.1: thread-safe CRT heap and minimised layout guards --------
    check("_imthread" in code and "g_crt_mt_startup" in code,
          "client references the Watcom imthread start-up record (locks the CRT heap)")
    check(code.count("SIZE_MINIMIZED") >= 2,
          "WM_SIZE ignores SIZE_MINIMIZED for the main window and the pager")
    check("CreateThread" in code and "&thread_id" in code,
          "worker thread still created with a valid lpThreadId (Win98 rule)")

    # --- v1.3.0: runtime OS adaptation, streaming download, 2 new caps ----
    check("detect_runtime_os" in code and "GetVersion()" in code
          and "g_is_nt_2k_plus" in code and '"nt5"' in text and '"win9x"' in text,
          "client detects win9x vs nt5 at startup with GetVersion()")
    check(re.search(r"#define\s+DSH98_REPLY_SPILL_WIN9X\s+3000", code) is not None
          and re.search(r"#define\s+DSH98_REPLY_SPILL_NT5\s+16000", code) is not None
          and "reply_spill_limit" in code,
          "reply preview/spill limit adapts 3,000 (win9x) / 16,000 (nt5) bytes")
    check(re.search(r"#define\s+DSH98_EDIT_LIMIT_WIN9X\s+0x0000FFFF", code) is not None
          and re.search(r"#define\s+DSH98_EDIT_LIMIT_NT5\s+0x00100000", code) is not None
          and "edit_limit_bytes" in code,
          "EM_SETLIMITTEXT adapts 64 KB (win9x) / 1 MB (nt5)")
    check(re.search(r"#define\s+DSH98_TASK_HISTORY_WIN9X\s+100", code) is not None
          and re.search(r"#define\s+DSH98_TASK_HISTORY_NT5\s+200", code) is not None
          and "task_history_limit" in code,
          "task history list limit doubles on nt5")
    check("os_tier" in text and "runtime_mode" in text
          and code.count("g_os_tier") >= 6,
          "startup log, /register payload and sys.info snapshot report os_tier")
    check(re.search(r"#define\s+DSH98_DOWNLOAD_BUF\s+8192", code) is not None
          and re.search(r"#define\s+DSH98_DOWNLOAD_CHUNK\s+262144L", code) is not None,
          "download uses an 8 KB receive buffer and 256 KB ranged chunks")
    check("dl_stream_request" in code and "crc32_update" in code
          and "sha256_update" in code and 'fopen(part, "ab")' in code,
          "download streams to .part while updating CRC32/SHA-256 incrementally")
    check("X-Chunk-CRC32" in code and "X-Content-Size" in code
          and "X-Chunk-Offset" in code and "task_id=%s" in text,
          "ranged download validates per-chunk CRC and task-id addressing")
    check(".part" in text and "MoveFileA" in code,
          "download completes through .part + MoveFileA atomic rename")
    check("proc.list" in text and "diag.logs" in text
          and '\\"proc.list\\"' in text and '\\"diag.logs\\"' in text,
          "the client advertises exactly the two new read-only capabilities")
    check("CreateToolhelp32Snapshot" in code and "Process32First" in code
          and "Process32Next" in code and "EnumWindows" in code,
          "proc.list enumerates processes and main window titles via ToolHelp32")
    check("OpenEventLogA" in text and "ReadEventLogA" in text
          and "GetProcAddress" in code and "BOOTLOG.TXT" in text
          and "FAULTLOG.TXT" in text,
          "diag.logs uses dynamically resolved event log APIs and win9x BOOTLOG/FAULTLOG")
    check("LoadLibraryA" in code and "advapi32.dll" in text,
          "NT-only event log imports are resolved at run time for Win98 safety")
    check("shell32" not in code and "WinExec" not in code and "system(" not in code,
          "v1.3.0 troubleshooting capabilities add no free-form shell execution")

    # --- v1.3.0 audit reject fixes (B1/B2/B3/M1/M4/M5) --------------------
    check("dl_consume_body" in code and "body_in_headers" in code
          and "headers = (char *)malloc(DSH98_DOWNLOAD_BUF)" in code
          and "buffer = (unsigned char *)malloc(DSH98_DOWNLOAD_BUF)" in code,
          "B1: coalesced header/body bytes are split and written as body from heap buffers")
    check("CREATE_NO_WINDOW" in code and "creation_flags" in code
          and "runtime_is_nt5() ? CREATE_NO_WINDOW : 0" in code,
          "B2: NT5 COMSPEC children use CREATE_NO_WINDOW (Win9x keeps SW_HIDE only)")
    check("Win9x 仅报告本机 IP" in text
          and code.count('run_comspec_command("ipconfig') == 1,
          "B2: win9x diag.logs never launches ipconfig (only Win2K/XP does)")
    check("read_calls >= 64" in code and "8000UL" in code and "read_calls++" in code,
          "B3: event-log reads are capped at 64 calls and 8,000 ms")
    check("written_kb" in code and "total_kb" in code
          and "written * 100L" not in code,
          "M1: progress percent divides before multiplying (22-25 MiB safe)")
    check("proc_row_set_name" in code and "gbk_chunk_length" in code
          and '\\"pid\\":%ld' in text,
          "M4/M5: proc.list extracts the basename with GBK-safe truncation and signed PID")
    check("bounded_strlen" in code and "source_limit" in code and "string_limit" in code,
          "M7: event-log strings are bounded by record->Length")
    check("truncated = 1" in code and '\\"truncated\\":%d' in text,
          "M4/M5: proc/diag output sets truncated before closing the JSON")

    # --- v1.4.0: resumable .part download, fs.pull upload, task details ----
    check("resume_offset" in code and "resume_crc32" in code
          and "X-Resume-Accepted" in code and "resume_pending" in code
          and "resume_crc_text" in code,
          "v1.4.0: client resumes a .part after prefix CRC confirmation (206/X-Resume-Accepted)")
    check('fopen(part, "ab")' in code and 'fopen(part, "wb")' in code
          and "524288UL" in code and "1048576UL" in code,
          "v1.4.0: resume appends to .part, restarts truncated at zero, and rounds MB")
    check('\\"fs.pull\\"' in text and "task_fs_pull" in code
          and "http_upload_chunk" in code and "/upload?task_id=%s&offset=%ld&total=%ld" in text,
          "v1.4.0: client advertises fs.pull and streams files to POST /upload")
    check("DSH98_PUSH_LIMIT_WIN9X" in code and "DSH98_PUSH_LIMIT_NT5" in code
          and "http_upload_chunk" in code and "DSH98_UPLOAD_BUF" in code,
          "v1.4.0: client enforces 2 MiB / 25 MiB pull limits with 8 KB streaming reads")
    check("LBN_DBLCLK" in code and "show_task_detail" in code
          and "task_detail_ring" in code and '"任务详情"' in text,
          "v1.4.0: double-clicking a task row opens the full redacted-capable detail dialog")
    check("LBS_NOTIFY" in code and "list_style | WS_TABSTOP | LBS_NOTIFY" in code,
          "v1.4.0 audit: the task LISTBOX creation style includes LBS_NOTIFY")
    check("out = NULL" in code and "goto cleanup" in code
          and "if (out != NULL)" in code,
          "v1.4.0 audit: a failed 409 restart sets out=NULL and uses the guarded cleanup path")
    check("meta.full_sha[0] == '\\0' || !str_ieq(meta.full_sha, expect_sha)" in code,
          "v1.4.0 audit: resume requires the whole-file SHA header when one is declared")
    check('"CONIN$"' in code and '"CONOUT$"' in code,
          "v1.4.0 audit: reserved device names include CONIN$ and CONOUT$")

    # --- v1.4.0 Milestone 2 Gate 2 dual-hardware fixes --------------------
    check(re.search(r"#define\s+DSH98_DN_STARTED\s+0x00000008UL", code) is not None
          and "0x00000001UL" not in code[
              code.find("DSH98_DN_STARTED"):code.find("DSH98_DN_STARTED") + 40],
          "Gate 2: DSH98_DN_STARTED uses the real DN_STARTED bit 0x00000008")
    check("pnp_problem_is_anomaly" in code
          and "if (!pnp_problem_is_anomaly(status, problem))" in code
          and "return problem != 0UL;" in code
          and "(status & DSH98_DN_STARTED) != 0UL && problem == 0UL" not in code
          and "异常 PnP 设备数量" in text,
          "Gate 2: [1] reports only Problem!=0 nodes; DN_STARTED is never a health test")
    check("probe_buf[DSH98_DOWNLOAD_BUF]" not in code
          and "unsigned char buffer[DSH98_DOWNLOAD_BUF]" not in code
          and "char headers[DSH98_DOWNLOAD_BUF]" not in code
          and "probe_buf = (unsigned char *)malloc(DSH98_DOWNLOAD_BUF)" in code
          and "chat_text = (char *)malloc(DSH98_CHAT_MAX)" in code
          and "headers = (char *)malloc(DSH98_DOWNLOAD_BUF)" in code,
          "Gate 2: download/probe/chat buffers are off the 64 KB XP worker stack")
    check("path_canonical_existing" in code
          and 'GetProcAddress' in code
          and re.search(r'GetModuleHandleA\("kernel32\.dll"\)', code) is not None
          and re.search(r'GetProcAddress\s*\(\s*module,\s*"GetLongPathNameA"\s*\)',
                        code) is not None,
          "Gate 2: GetLongPathNameA is resolved dynamically (Win98/XP compatible fallback)")
    check("path_canonical_existing(path, canonical, sizeof(canonical))" in code
          and "str_ieq(seen[index], canonical)" in code
          and "str_copy(seen[*seen_count], MAX_PATH * 2, canonical)" in code
          and "toolbox_dir_bytes(canonical, 0, budget, &hit)" in code,
          "Gate 2: [3] normalises case/trailing separators and de-duplicates canonical dirs")
    check("else if (also_chat)" in code
          and "已上传但未附带到本次分析" in text
          and "toolbox_run_upload(conn, choice == 6 ? 1 : 0)" in code,
          "Gate 2: the attachment-limit notice is emitted only by [6] upload-and-analyse")

    # --- v1.4.0 Milestone 2: local toolbox, diagnostics and screenshots ----
    check("IDC_TOOLBOX" in code and '"工具箱"' in text and "toolbox_armed" in code
          and "toolbox_log_menu" in code and "toolbox_dispatch" in code,
          "v1.4.0 M2: native 工具箱 button arms the local numbered toolbox state")
    check("DSH98_OUTBOX_DIR" in code and "ensure_client_directories" in code
          and "outbox 目录为空" in text and "client_upload_direct" in code
          and "/upload?name=%s&offset=%ld&total=%ld" in text,
          "v1.4.0 M2: outbox is created at startup and pushed through the direct /upload channel")
    check('LoadLibraryA("setupapi.dll")' in text and 'LoadLibraryA("cfgmgr32.dll")' in text
          and "SetupDiGetClassDevsA" in text and "CM_Get_DevNode_Status" in text
          and "LoadFail" in text and "InitFail" in text and "VEN_" in text
          and "DEV_" in text,
          "v1.4.0 M2: driver check resolves setupapi/cfgmgr32 dynamically and filters BOOTLOG failures")
    check("1001" in code and "1003" in code and "Minidump" in text
          and "FAULTLOG.TXT" in text and "BOOTLOG.TXT" in text
          and "toolbox_collect_bsod_nt5" in code and "toolbox_collect_bsod_win9x" in code,
          "v1.4.0 M2: BSOD screening covers NT5 1001/1003 + Minidump and Win9x FAULTLOG/BOOTLOG")
    check("$NtUninstall" in text and "Temporary Internet Files" in text
          and "只读扫描，未执行任何删除" in text and "toolbox_dir_bytes" in code
          and "toolbox_collect_disk" in code,
          "v1.4.0 M2: space cleanup is a pure read-only scan of the system drive")
    check("GetDC(NULL)" in code and "CreateCompatibleBitmap" in code and "BitBlt" in code
          and "GetDIBits" in code and "shot_%04d%02d%02d_%02d%02d%02d.bmp" in text,
          "v1.4.0 M2: screenshots use pure Win32 GDI and timestamped BMP names")
    check("SW_MINIMIZE" in code and "SW_RESTORE" in code and "Sleep(300)" in code
          and "DSH98_BMP_SOFT_LIMIT" in code and "bpp = 16" in code and "bpp = 8" in code
          and "palette" in code,
          "v1.4.0 M2: screenshots minimize/restore and drop to 16/8-bit under Win98 limits")
    check('"screen.capture\\"' in text and "task_screen_capture" in code
          and 'strcmp(kind, "screen.capture") == 0' in code,
          "v1.4.0 M2: screen.capture is registered and executed by the client")
    check("toolbox_chat" in code and "client_chat_full" in code
          and '\\"attachments\\":' in text and '\\"screenshot\\":true' in text,
          "v1.4.0 M2: /chat carries upload attachment metadata and the screenshot flag")
    check("ShowWindow(g_main_hwnd" not in code
          and "SetForegroundWindow(g_main_hwnd" not in code
          and "DSH98_WM_UI_ACTION" in code
          and "ui_request_window_action" in code
          and "ShowWindow(hwnd, SW_MINIMIZE)" in code
          and "ShowWindow(hwnd, SW_RESTORE)" in code,
          "v1.4.0 M2 gate: minimize/restore runs on the UI thread via PostMessage, never from the worker")
    check("SelectObject(memory_dc, old_bitmap);" in code
          and "old_bitmap = NULL;" in code
          and code.find("SelectObject(memory_dc, old_bitmap);")
          < code.find("GetDIBits(memory_dc, bitmap"),
          "v1.4.0 M2 gate: the old bitmap is restored before GetDIBits (API contract)")
    check("DSH98_TOOLBOX_MAX_ATTACHMENTS" in code
          and "attachment_count < DSH98_TOOLBOX_MAX_ATTACHMENTS" in code
          and "uploaded > attachment_count" in code
          and "本次分析仅附带前" in text
          and "toolbox_trim_report(&prompt, 28000)" in code
          and "toolbox_trim_report(&prompt, 32000)" in code,
          "v1.4.0 M2 gate: [6] caps attachments at 16 and trims the prompt GBK-safely")
    check("toolbox_trim_report(&report, (size_t)DSH98_TOOLBOX_REPORT_MAX)" in code
          and "toolbox_trim_report(&report, 14000)" not in code
          and "#define DSH98_TOOLBOX_REPORT_MAX 6144" in code,
          "v1.4.0 M2 gate: [4] report stays within the 6 KB toolbox budget")

    # --- v1.2.0 demo/redaction mode --------------------------------------
    check("IDC_HIDE" in code and '"隐藏敏感信息"' in text and "BS_AUTOCHECKBOX" in code,
          "the client exposes a native 隐藏敏感信息 auto-checkbox")
    check("redact_sensitive_text" in code and "hide_sensitive" in code,
          "client text redaction is implemented as redact_sensitive_text()")
    for marker in ("[IP已隐藏]", "dev-****", "[设备名已隐藏]",
                   "[TOKEN已隐藏]", "C:\\\\Users\\\\***\\\\", "******"):
        check(marker in text, f"redaction replacement marker present: {marker}")
    check("EM_SETPASSWORDCHAR" in code and "EM_SETREADONLY" in code,
          "hidden mode masks the pairing code and makes the host edit read-only")
    check("viewer_apply_hide_mode" in code and "display_hidden" in code,
          "the pager keeps a redacted display buffer and can re-render on toggle")
    check("redact_match_key_token" in code and "redact_match_known_token" in code
          and "redact_match_token" not in code,
          "tokens are masked only by known credential or sensitive-key context")
    check("0.0.0.0" in text and "255.255.255.255" in text and "127.0.0.1" in text
          and "redact_ipv4_exempt" in code,
          "the client exempts 127.0.0.1, 0.0.0.0 and 255.255.255.255 from IP masking")
    check('"hide_sensitive=%d"' in text or "hide_sensitive=%d" in text,
          "hide_sensitive is persisted in dsh98_client.ini")

    verify_source = (REPO / "tests" / "verify_win98.c").read_bytes().decode("gbk")
    verify_code = strip_c_comments(verify_source)
    check("LOWORD(osvi.dwBuildNumber)" in verify_code,
          "verify_win98.c prints the real LOWORD build number")
    check("total=%lu KB" not in verify_code and "1048576" in verify_code
          and "MB" in verify_code,
          "verify_win98.c reports memory as bytes plus MB, not bytes labelled KB")
    check("GetDiskFreeSpaceExA" in verify_code and "GetProcAddress" in verify_code,
          "verify_win98.c uses the dynamic 64-bit disk API")
    return text


def test_build() -> None:
    section("build: client\\dsh98.exe and the automation harness")
    exit_code, output = run_command(["cmd", "/c", "build.bat", "client"])
    check(exit_code == 0, "build.bat client exits 0")
    check("Warning!" not in output and "Error!" not in output,
          "client compiles with 0 warnings / 0 errors at -w4")
    check(EXE.is_file(), "client/dsh98.exe was produced")

    exit_code, output = run_command(["cmd", "/c", "build.bat", "clienttest"])
    check(exit_code == 0, "build.bat clienttest exits 0")
    check("Warning!" not in output and "Error!" not in output,
          "the headless harness compiles with 0 warnings / 0 errors")
    check(HARNESS.is_file(), "build/dsh98_clienttest.exe was produced")

    exit_code, output = run_command(["cmd", "/c", "build.bat", "verify"])
    check(exit_code == 0, "build.bat verify exits 0")
    check("Warning!" not in output and "Error!" not in output,
          "tests/verify_win98.c still compiles with 0 warnings / 0 errors")


def test_pe() -> None:
    section("PE / resource verification")
    summary = pe_summary(EXE)
    check(summary["machine"] == 0x014C, "client/dsh98.exe is a 32-bit i386 PE (machine=0x014c)")
    check(summary["magic"] == 0x10B, "client/dsh98.exe uses the PE32 optional header")
    check(summary["subsystem"] == 2, "client/dsh98.exe is a GUI subsystem binary (subsystem=2)")
    imports = [name.lower() for name in summary["imports"]]
    check("wsock32.dll" in imports, "client/dsh98.exe imports wsock32.dll (Winsock 1.1)")
    check("kernel32.dll" in imports and "user32.dll" in imports,
          "client/dsh98.exe imports kernel32.dll and user32.dll")
    data = summary["data"]
    check(b"SetConsoleOutputCP" not in data and b"SetConsoleCP" not in data,
          "the binary never imports SetConsoleOutputCP/SetConsoleCP")
    check("配对并连接".encode("gbk") in data and "自动发现".encode("gbk") in data,
          "the binary embeds the Chinese UI labels as GBK bytes")
    check("WS2_32.dll" not in {name.upper() for name in summary["imports"]},
          "no Winsock 2 (ws2_32) dependency")
    check("setupapi.dll" not in imports and "cfgmgr32.dll" not in imports,
          "setupapi/cfgmgr32 are resolved dynamically (no static imports that break Win98)")
    check(resource_present(EXE, 3, 1), "RT_ICON id 1 is embedded in client/dsh98.exe")
    check(resource_present(EXE, 14, 1), "RT_GROUP_ICON id 1 is embedded in client/dsh98.exe")
    check(resource_present(EXE, 16, 1), "RT_VERSION id 1 is embedded in client/dsh98.exe")

    harness = pe_summary(HARNESS)
    check(harness["machine"] == 0x014C, "the harness is a 32-bit i386 PE")
    check(harness["subsystem"] == 3, "the harness is a console binary (subsystem=3)")
    check("wsock32.dll" in [name.lower() for name in harness["imports"]],
          "the harness also imports wsock32.dll")


def find_client_window(pid: int, title_prefix: str, timeout: float = 15.0) -> Optional[int]:
    """Poll EnumWindows for a top-level window owned by *pid*."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]

    found: list[int] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd: int, _lparam: int) -> int:
        window_pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(window_pid))
        if window_pid.value != pid:
            return 1
        buffer = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(ctypes.c_void_p(hwnd), buffer, 512)
        if buffer.value.startswith(title_prefix):
            found.append(hwnd)
            return 0
        return 1

    callback = callback_type(callback)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found.clear()
        user32.EnumWindows(callback, None)
        if found:
            return found[0]
        time.sleep(0.2)
    return None


def count_child_windows(hwnd: int) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumChildWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    count = [0]
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    def callback(child: int, _lparam: int) -> int:
        count[0] += 1
        return 1

    user32.EnumChildWindows(ctypes.c_void_p(hwnd), callback_type(callback), None)
    return count[0]


def gui_child_control(hwnd: int, control_id: int) -> Optional[int]:
    """Resolve a Win32 child control by its control id (GetDlgItem)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetDlgItem.restype = ctypes.c_void_p
    user32.GetDlgItem.argtypes = [ctypes.c_void_p, ctypes.c_int]
    handle = user32.GetDlgItem(ctypes.c_void_p(hwnd), control_id)
    return int(handle) if handle else None


def gui_control_text(hwnd: int, max_chars: int = 512) -> str:
    """Read a control's text cross-process (GetWindowText cannot do that)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    buffer = ctypes.create_unicode_buffer(max(1, max_chars))
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x000D, max_chars,  # WM_GETTEXT
                        ctypes.cast(buffer, ctypes.c_void_p))
    return buffer.value


def gui_control_limit(hwnd: int) -> int:
    """EM_GETLIMITTEXT for an EDIT control (bytes/chars accepted on send)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    return int(user32.SendMessageW(ctypes.c_void_p(hwnd), 0x00D5, 0, None))


def gui_set_control_text(hwnd: int, text: str) -> None:
    """Set a control's text cross-process (WM_SETTEXT is marshalled by USER32)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_wchar_p]
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x000C, 0, ctypes.c_wchar_p(text))


def gui_click(hwnd: int, control_id: int) -> None:
    """Post the BN_CLICKED WM_COMMAND a button click would send."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t]
    user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0111, control_id, 0)  # WM_COMMAND, BN_CLICKED=0


def gui_post_size(hwnd: int, state: int, width: int, height: int) -> None:
    """Post WM_SIZE with the given SIZE_* state and client size."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t]
    lparam = ((height & 0xFFFF) << 16) | (width & 0xFFFF)
    user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0005, state, lparam)  # WM_SIZE


def gui_post_timer(hwnd: int, timer_id: int = 1) -> None:
    """Post WM_TIMER so the client's refresh tick runs immediately."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t]
    user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0113, timer_id, 0)  # WM_TIMER


def gui_show_window(hwnd: int, command: int) -> bool:
    """ShowWindow (SW_MINIMIZE=6, SW_RESTORE=9) across processes."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_int
    return bool(user32.ShowWindow(ctypes.c_void_p(hwnd), command))


def gui_is_iconic(hwnd: int) -> bool:
    """IsIconic across processes (true while the window is minimized)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = ctypes.c_int
    return bool(user32.IsIconic(ctypes.c_void_p(hwnd)))


def gui_is_visible(hwnd: int) -> bool:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    return bool(user32.IsWindowVisible(ctypes.c_void_p(hwnd)))


def gui_checkbox_state(hwnd: int) -> int:
    """BM_GETCHECK for a Win32 checkbox."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    return int(user32.SendMessageW(ctypes.c_void_p(hwnd), 0x00F0, 0, None))


def gui_checkbox_click(hwnd: int) -> None:
    """BM_CLICK: toggle an auto-checkbox and notify its parent."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x00F5, 0, None)


def gui_password_char(hwnd: int) -> int:
    """EM_GETPASSWORDCHAR (0 when the edit shows plain text)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    return int(user32.SendMessageW(ctypes.c_void_p(hwnd), 0x00D2, 0, None))


def gui_edit_readonly(hwnd: int) -> bool:
    """Check ES_READONLY on an edit control across processes."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    style = int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), -16))  # GWL_STYLE
    return bool(style & 0x0800)  # ES_READONLY


def gui_list_count(hwnd: int) -> int:
    """LB_GETCOUNT for a Win32 LISTBOX."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    return int(user32.SendMessageW(ctypes.c_void_p(hwnd), 0x018B, 0, None))


def gui_list_select(hwnd: int, index: int) -> None:
    """LB_SETCURSEL for a Win32 LISTBOX."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0186, index, None)


def gui_list_item(hwnd: int, index: int, max_chars: int = 512) -> str:
    """LB_GETTEXT for a Win32 LISTBOX (marshalled across processes)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    buffer = ctypes.create_unicode_buffer(max(1, max_chars))
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0189, index,
                        ctypes.cast(buffer, ctypes.c_void_p))
    return buffer.value


def gui_window_style(hwnd: int) -> int:
    """GWL_STYLE of a Win32 window/control (cross-process read)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    return int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), -16))  # GWL_STYLE


def gui_list_double_click(hwnd: int, index: int) -> None:
    """Post a real WM_LBUTTONDBLCLK over the given LISTBOX row."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0186, index, None)  # LB_SETCURSEL
    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0197, index, None)  # LB_SETTOPINDEX
    height = int(user32.SendMessageW(ctypes.c_void_p(hwnd), 0x01A1, index, None))  # LB_GETITEMHEIGHT
    if height <= 0:
        height = 16
    x = 4
    y = max(1, height // 2)
    lparam = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_size_t]
    user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0203, 1, lparam)  # WM_LBUTTONDBLCLK, MK_LBUTTON


def gui_child_texts(hwnd: int) -> list[str]:
    """Collect WM_GETTEXT from every child control (works across processes)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumChildWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    user32.SendMessageW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    texts: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    def callback(child: int, _lparam: int) -> int:
        buffer = ctypes.create_unicode_buffer(4096)
        user32.SendMessageW(ctypes.c_void_p(child), 0x000D, 4096,
                            ctypes.cast(buffer, ctypes.c_void_p))
        if buffer.value:
            texts.append(buffer.value)
        return 1

    user32.EnumChildWindows(ctypes.c_void_p(hwnd), callback_type(callback), None)
    return texts


def daemon_ipc(manager: DaemonManager, port: int, method: str, path: str,
               payload: Any = None) -> dict[str, Any]:
    return manager.ipc_request(method, path, payload=payload, port=port, timeout=10)


def test_gui_smoke() -> None:
    section("GUI runtime smoke test (Win32 window, hard timeout, graceful close)")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    process = subprocess.Popen(
        [str(EXE)],
        cwd=str(REPO),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        hwnd = find_client_window(process.pid, "DSH-98 Bridge", timeout=20)
        check(hwnd is not None, "client/dsh98.exe creates its Win32 main window")
        check(count_child_windows(hwnd or 0) >= 12,
              "the window instantiates the full control set (edits/buttons/lists)")
        user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, None)  # WM_CLOSE
        exit_code = process.wait(timeout=25)
        check(exit_code == 0, "client exits 0 on WM_CLOSE (worker thread joined cleanly)")
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        config = REPO / "client" / "dsh98_client.ini"
        if config.exists():
            config.unlink()


def test_mt_runtime() -> None:
    section("v1.2.1: C run-time heap semaphores are installed (thread-safe malloc/free)")
    # The production client allocates from the UI thread (redaction buffers)
    # and the network worker thread (/poll JSON) at the same time.  Watcom's
    # clib3r heap is only protected once imthread.obj's start-up record has
    # called __InitMultipleThread_.  Without it, concurrent free/coalesce
    # corrupts the near heap and crashes inside __MemFree (the reported
    # 0xc0000005 at 0x0040df55).  --mt-selftest proves the hooks are real
    # and that a multi-threaded malloc/free stress keeps the heap valid.
    exit_code, output = run_command([str(HARNESS), "--mt-selftest"], timeout=180)
    check(exit_code == 0, "multi-threaded run-time self-test exits 0")
    line = next((entry for entry in output.splitlines() if entry.startswith("TESTMT ")), None)
    check(line is not None, "harness prints a TESTMT result line")
    fields = parse_test_line(line or "")
    check(fields.get("hooks") == "1",
          "__InitMultipleThread_ installed real __AccessNHeap/__ReleaseNHeap hooks")
    check(fields.get("heap") == "0",
          "the near heap still passes _heapchk() after concurrent malloc/free")
    check(fields.get("threads") == "4", "all four allocator stress threads were created")
    check(fields.get("errors") == "0", "no allocation failed during the stress run")


def test_hash_vectors() -> None:
    section("SHA-256 / CRC32 known-answer tests (client implementation)")
    exit_code, output = run_command([str(HARNESS), "--hash-selftest"], timeout=60)
    check(exit_code == 0, "hash self-test mode exits 0")
    cases = {
        "empty": b"",
        "abc": b"abc",
        "digits": b"123456789",
        "binary": bytes(range(256)),
    }
    saw = {}
    for line in output.splitlines():
        if not line.startswith("TESTHASH "):
            continue
        fields = parse_test_line(line)
        saw[fields.get("case", "")] = fields
    for name, payload in cases.items():
        fields = saw.get(name)
        check(fields is not None, f"hash self-test covers the {name} vector")
        check(fields.get("sha") == hashlib.sha256(payload).hexdigest(),
              f"SHA-256 matches hashlib for the {name} vector (state/{len(payload)} bytes)")
        check(fields.get("crc") == f"{zlib.crc32(payload) & 0xFFFFFFFF:08x}",
              f"CRC32 matches zlib for the {name} vector")


def test_v140_precision() -> None:
    section("v1.4.0: bytes_to_mb rounds to nearest MiB")
    exit_code, output = run_command([str(HARNESS), "--mb-selftest"], timeout=60)
    check(exit_code == 0, "MB rounding self-test exits 0")
    lines = {}
    for line in output.splitlines():
        if not line.startswith("TESTMB "):
            continue
        fields = parse_test_line(line)
        if "bytes" in fields:
            lines[fields["bytes"]] = fields
    check(lines.get("535719936", {}).get("mb") == "511"
          and lines.get("535719936", {}).get("ok") == "1",
          "535,719,936 bytes rounds to 511 MB instead of truncating to 510")
    check(lines.get("524288", {}).get("mb") == "1"
          and lines.get("524287", {}).get("mb") == "0",
          "half-MiB boundary rounds up and just below rounds down")
    check(lines.get("1048576", {}).get("mb") == "1"
          and lines.get("26214400", {}).get("mb") == "25",
          "exact MiB multiples stay exact")


def test_path_dedupe() -> None:
    section("v1.4.0 M2 Gate 2: tool-box [3] temp path canonicalisation")
    exit_code, output = run_command([str(HARNESS), "--path-selftest"], timeout=60)
    check(exit_code == 0, "path canonicalisation self-test exits 0")
    line = next((entry for entry in output.splitlines()
                 if entry.startswith("TESTPATH ")), None)
    check(line is not None, "harness prints a TESTPATH result line")
    fields = parse_test_line(line or "")
    check(fields.get("api") in ("0", "1"),
          "GetLongPathNameA availability is reported (dynamic load, fallback allowed)")
    check(fields.get("normalize") == "1" and fields.get("case") == "1"
          and fields.get("trailing") == "1" and fields.get("ok") == "1",
          "case-insensitive and trailing-backslash variants canonicalise identically")
    check(fields.get("short_long") in ("0", "1"),
          "short/long path comparison reports whether an 8.3 alias was available")
    check(fields.get("short_long") == "1",
          "the Windows 8.3 short alias canonicalises to the same long directory")


def test_pnp_filter() -> None:
    section("v1.4.0 M2 Gate 2: tool-box [1] PnP Problem filter")
    exit_code, output = run_command([str(HARNESS), "--pnp-selftest"], timeout=60)
    check(exit_code == 0, "PnP anomaly self-test exits 0")
    rows: dict[tuple[str, str], dict[str, str]] = {}
    for line in output.splitlines():
        if not line.startswith("TESTPNP "):
            continue
        fields = parse_test_line(line)
        rows[(fields.get("status", ""), fields.get("problem", ""))] = fields
    check(len(rows) >= 7, "PnP self-test covers the XP incident status/problem pairs")
    check(all(fields.get("ok") == "1" for fields in rows.values()),
          "every PnP anomaly predicate case matches its expected result")
    check(rows.get(("0x1802000", "0"), {}).get("anomaly") == "0"
          and rows.get(("0x41802000", "0"), {}).get("anomaly") == "0",
          "XP Code 0 devices without DN_STARTED are not reported as anomalies")
    check(rows.get(("0x0", "0"), {}).get("anomaly") == "0"
          and rows.get(("0x8", "0"), {}).get("anomaly") == "0",
          "Problem=0 is normal regardless of whether DN_STARTED is set")
    check(rows.get(("0x0", "24"), {}).get("anomaly") == "1"
          and rows.get(("0x8", "10"), {}).get("anomaly") == "1"
          and rows.get(("0x1802000", "28"), {}).get("anomaly") == "1",
          "non-zero Problem codes are still reported, including Code 10/24/28")


# ---------------------------------------------------------------------------
# Client process helper
# ---------------------------------------------------------------------------
class ClientRun:
    """Run build\\dsh98_clienttest.exe with a hard timeout and line capture."""

    def __init__(self, arguments: list[str], *, timeout: float) -> None:
        self.lines: list[str] = []
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stopped = False
        self.process = subprocess.Popen(
            [str(HARNESS)] + arguments,
            cwd=str(REPO),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="gbk",
            errors="replace",
            bufsize=1,
        )
        self.reader = threading.Thread(target=self._read_lines, name="client-reader", daemon=True)
        self.reader.start()
        self.deadline = time.monotonic() + timeout
        self.timeout = timeout

    def _read_lines(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            line = line.rstrip("\r\n")
            self.lines.append(line)
            self._queue.put(line)
        self._queue.put(None)

    def wait_for_line(self, prefix: str, timeout: float = 30.0) -> Optional[str]:
        while True:
            remaining = min(timeout, max(0.0, self.deadline - time.monotonic()))
            if remaining <= 0:
                return None
            try:
                line = self._queue.get(timeout=remaining)
            except queue.Empty:
                return None
            if line is None:
                return None
            if line.startswith(prefix):
                return line

    def wait(self, timeout: Optional[float] = None) -> int:
        budget = self.timeout if timeout is None else timeout
        try:
            return self.process.wait(timeout=max(1.0, budget))
        except subprocess.TimeoutExpired:
            self.stop()
            raise AssertionError("client harness did not exit within its budget")

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        if self.process.poll() is None:
            self.process.kill()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if self.process.stdout is not None:
            try:
                self.process.stdout.close()
            except OSError:
                pass


def parse_test_line(line: str) -> dict[str, str]:
    parts = line.split(" ")
    result: dict[str, str] = {"kind": parts[0]}
    for token in parts[1:]:
        if "=" in token:
            key, value = token.split("=", 1)
            result[key] = value
    return result


def find_test_line(lines: list[str], kind: str) -> Optional[dict[str, str]]:
    for line in lines:
        if line.startswith(f"TEST{kind} "):
            return parse_test_line(line)
    return None


def count_test_line(lines: list[str], kind: str) -> int:
    return sum(1 for line in lines if line.startswith(f"TEST{kind} "))


# ---------------------------------------------------------------------------
# Daemon / IPC helpers
# ---------------------------------------------------------------------------
def issue_code(manager: DaemonManager, port: int) -> str:
    payload = manager.ipc_request("POST", "/ipc/pairing/new", timeout=10, port=port)
    return str(payload["code"])


def list_devices(manager: DaemonManager, port: int) -> list[dict[str, Any]]:
    payload = manager.ipc_request("GET", "/ipc/devices", timeout=10, port=port)
    return list(payload.get("devices", []))


def enqueue(manager: DaemonManager, port: int, device_id: str, kind: str,
            payload: dict[str, Any], *, task_id: Optional[str] = None,
            idempotency_key: Optional[str] = None) -> dict[str, Any]:
    body: dict[str, Any] = {"device_id": device_id, "kind": kind, "payload": payload}
    if task_id is not None:
        body["task_id"] = task_id
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    return manager.ipc_request("POST", "/ipc/tasks", payload=body, timeout=10, port=port)["task"]


def get_task(manager: DaemonManager, port: int, task_id: str) -> dict[str, Any]:
    return manager.ipc_request("GET", f"/ipc/tasks/{task_id}", timeout=10, port=port)["task"]


def stage_share(manager: DaemonManager, port: int, name: str, data: bytes) -> dict[str, Any]:
    return manager.ipc_request(
        "POST", f"/ipc/share?name={name}&overwrite=1", raw_body=data,
        content_type="application/octet-stream", timeout=15, port=port,
    )


def download(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            return int(response.status), {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}, exc.read()


def http_post_gbk(port: int, path: str, payload: dict[str, Any],
                  token: Optional[str] = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode("gbk", errors="replace")
    headers = {"Content-Type": "application/json; charset=gbk"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                     method="POST", headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            body = response.read()
            return int(response.status), json.loads(body.decode("gbk", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return int(exc.code), json.loads(body.decode("gbk", errors="replace"))
        except Exception:
            return int(exc.code), {}


def prepare_client_share() -> bytes:
    shutil.rmtree(CLIENT_SHARE, ignore_errors=True)
    shutil.rmtree(CLIENT_INBOX, ignore_errors=True)
    CLIENT_SHARE.mkdir(parents=True, exist_ok=True)
    content = "DSH98 暂存目录测试文件\n第二行 line two\n".encode("gbk")
    (CLIENT_SHARE / "notes.txt").write_bytes(content)
    (CLIENT_SHARE / "sub").mkdir(exist_ok=True)
    (CLIENT_SHARE / "sub" / "nested.txt").write_text("nested", encoding="ascii")
    return content


def cleanup_client_artifacts() -> None:
    CLIENT_CONFIG.unlink(missing_ok=True)
    shutil.rmtree(CLIENT_SHARE, ignore_errors=True)
    shutil.rmtree(CLIENT_INBOX, ignore_errors=True)


# ---------------------------------------------------------------------------
# End-to-end test
# ---------------------------------------------------------------------------
def test_end_to_end() -> None:
    section("end-to-end: pairing, tasks, chat, download, retry, cancellation, discovery")
    root = Path(tempfile.mkdtemp(prefix="dsh98-phase3-"))
    manager = DaemonManager(
        root,
        http_port=0,
        udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "0.2"],
        start_timeout=25,
    )
    runs: list[ClientRun] = []
    try:
        status = manager.ensure_running()
        port = status.http_port or 0
        udp_port = status.udp_port or 0
        check(port > 0, "daemon HTTP port assigned")
        check(udp_port > 0, "daemon UDP discovery port assigned")

        cleanup_client_artifacts()
        prepare_client_share()

        # ---- GUI auto discovery must publish the endpoint into the edits ----
        # The production binary lives in client\, so its dsh98_client.ini is
        # read from that directory (the harness in build\ has its own).
        gui_config = REPO / "client" / "dsh98_client.ini"
        gui_config.unlink(missing_ok=True)
        gui_config.write_text(
            "version=1\r\n"
            "host=203.0.113.1\r\n"
            "port=8765\r\n"
            f"udp_port={udp_port}\r\n"
            "device_name=WIN98-GUI\r\n"
            "os_name=Windows 98\r\n"
            "device_id=\r\n"
            "token=\r\n",
            encoding="latin-1",
        )
        # Snapshot every inbox file so the finally block can remove exactly
        # what this GUI run created (chat_*, session_*, archive_* and the
        # v1.2.1 crash-scenario downloads) without touching operator files.
        gui_inbox_before = ({p.name for p in GUI_INBOX.iterdir() if p.is_file()}
                            if GUI_INBOX.exists() else set())
        gui_process = subprocess.Popen(
            [str(EXE)],
            cwd=str(REPO),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                            ctypes.c_size_t, ctypes.c_size_t]
            window = find_client_window(gui_process.pid, "DSH-98 Bridge", timeout=20)
            check(window is not None, "GUI starts for the auto-discovery regression")
            host_edit = gui_child_control(window or 0, 1002)
            port_edit = gui_child_control(window or 0, 1004)
            code_edit = gui_child_control(window or 0, 1009)
            check(host_edit is not None and port_edit is not None and code_edit is not None,
                  "GUI exposes the 服务器/端口/配对码 edit controls")
            check(gui_control_text(host_edit or 0) == "203.0.113.1"
                  and gui_control_text(port_edit or 0) == "8765",
                  "GUI starts with the configured placeholder endpoint")
            gui_click(window or 0, 1005)  # 自动发现
            check(wait_until(lambda: gui_control_text(port_edit or 0) == str(port),
                             timeout=25, interval=0.2),
                  "auto discovery mirrors the daemon port into the 端口 edit box")
            discovered_host = gui_control_text(host_edit or 0)
            check(discovered_host != "203.0.113.1"
                  and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", discovered_host) is not None,
                  f"auto discovery mirrors the discovered host into the 服务器 edit box ({discovered_host})")

            gui_code = issue_code(manager, port)
            gui_set_control_text(code_edit or 0, gui_code)
            gui_click(window or 0, 1010)  # 配对并连接
            check(wait_until(lambda: any(d.get("name") == "WIN98-GUI"
                                        for d in list_devices(manager, port)),
                             timeout=25, interval=0.2),
                  "点击 配对并连接 uses the discovered endpoint and pairs successfully")
            gui_device = next((d for d in list_devices(manager, port)
                               if d.get("name") == "WIN98-GUI"), None)
            check(gui_device is not None and gui_device.get("generation") == "win98",
                  "GUI pairing through the discovered endpoint registers a win98 device")

            # ---- v1.0.1: long GBK chat text must survive intact ----------
            section("long GBK chat reply: 512-byte log lines must no longer truncate")
            log_edit = gui_child_control(window or 0, 1016)
            chat_edit = gui_child_control(window or 0, 1017)
            send_button = gui_child_control(window or 0, 1018)
            check(log_edit is not None and chat_edit is not None and send_button is not None,
                  "GUI exposes the 运行日志 / 聊天 / 发送 controls by id")
            check(gui_control_limit(chat_edit or 0) == 32767,
                  f"聊天输入框 limit is 32767 bytes (got {gui_control_limit(chat_edit or 0)})")

            long_text = ("长回复完整性验证：甲乙丙丁戊己庚辛壬癸。" * 60)[:1000]
            expected_reply = "ECHO: " + long_text
            expected_bytes = len(expected_reply.encode("gbk"))
            check(expected_bytes > 1500,
                  f"the long reply is {expected_bytes} GBK bytes (>1500)")
            long_task = enqueue(manager, port, gui_device["device_id"], "chat",
                                {"text": long_text})
            check(wait_until(lambda: get_task(manager, port, long_task["task_id"])["status"] == "COMPLETED",
                             timeout=60, interval=0.3),
                  "the GUI client completed the long chat task")
            stored = get_task(manager, port, long_task["task_id"]).get("result") or {}
            check(stored.get("reply") == expected_reply,
                  "daemon stored the complete long reply (transport is lossless)")

            log_complete = wait_until(
                lambda: expected_reply in gui_control_text(log_edit or 0, 65536),
                timeout=30, interval=0.3,
            )
            log_text = gui_control_text(log_edit or 0, 65536)
            check(log_complete,
                  "超长 GBK 回复 (>1500 bytes) is displayed in full in 运行日志")
            start = log_text.find(expected_reply)
            check(start >= 0, "运行日志 contains the exact reply text")
            segment = log_text[start:start + len(expected_reply)] if start >= 0 else ""
            check(segment == expected_reply and "\ufffd" not in segment,
                  "displayed reply has no replacement characters (no half a GBK character)")
            check(segment.encode("gbk", "strict") == expected_reply.encode("gbk"),
                  "displayed reply round-trips to identical GBK bytes")
            check("\r\n" not in segment and "\n" not in segment,
                  "the long reply is continuous (chunks add no artificial line breaks)")

            typed = "A" * 1200
            gui_set_control_text(chat_edit or 0, typed)
            gui_click(window or 0, 1018)  # 发送
            check(wait_until(lambda: ("我：" + typed) in gui_control_text(log_edit or 0, 65536),
                             timeout=30, interval=0.3),
                  "1200-byte input reaches 运行日志 in full (no silent 1024-byte cut)")

            # ---- v1.1.0: newlines, spill-to-file, 16 KB pager ---------------
            section("v1.1.0: CRLF paragraphs, chat_*.txt spill and the 16 KB pager")
            para_text = "第一段内容\n\n第二段内容\n- 项目一\n- 项目二"
            para_task = enqueue(manager, port, gui_device["device_id"], "chat",
                                {"text": para_text})
            check(wait_until(lambda: get_task(manager, port, para_task["task_id"])["status"] == "COMPLETED",
                             timeout=45, interval=0.3),
                  "multi-line chat task completed")
            normalized_para = "ECHO: " + para_text.replace("\n", "\r\n")
            check(wait_until(lambda: normalized_para in gui_control_text(log_edit or 0, 65536),
                             timeout=30, interval=0.3),
                  "bare \\n paragraphs are normalised to \\r\\n and blank lines survive")

            tail = "尾部标记TAILMARK"
            body_lines = [f"第{i}行：长回复分页验证内容甲乙丙丁戊己庚辛壬癸。" for i in range(1, 420)]
            long_body = "\n".join(body_lines) + "\n" + tail
            expected_long = "ECHO: " + long_body
            expected_text = expected_long.replace("\n", "\r\n")
            expected_bytes = expected_text.encode("gbk")
            check(len(expected_bytes) > 16384,
                  f"the spill reply is {len(expected_bytes)} bytes (> 16 KB)")
            before_files = gui_inbox_before

            def new_chat_file() -> Optional[Path]:
                fresh = [p for p in GUI_INBOX.glob("chat_*.txt") if p.name not in before_files]
                return fresh[0] if fresh else None

            spill_task = enqueue(manager, port, gui_device["device_id"], "chat",
                                 {"text": long_body})
            check(wait_until(lambda: get_task(manager, port, spill_task["task_id"])["status"] == "COMPLETED",
                             timeout=60, interval=0.3),
                  "long chat task completed")
            check(wait_until(lambda: new_chat_file() is not None, timeout=30, interval=0.3),
                  "replies above 3 KB are spilled to inbox\\chat_*.txt")
            chat_file = new_chat_file()
            check(chat_file is not None, "chat spill file exists")
            file_bytes = chat_file.read_bytes() if chat_file else b""
            check(file_bytes.decode("gbk", "strict") == expected_text,
                  "the spill file stores the complete GBK reply (no truncation)")
            check(file_bytes.count(b"\r\n") > 0
                  and file_bytes.replace(b"\r\n", b"").count(b"\n") == 0
                  and file_bytes.replace(b"\r\n", b"").count(b"\r") == 0,
                  "the spill file uses CRLF only")
            log_after_spill = gui_control_text(log_edit or 0, 65536)
            check(wait_until(lambda: "已保存至 inbox\\chat_" in gui_control_text(log_edit or 0, 65536),
                             timeout=20, interval=0.3),
                  "the main log carries the spill notice")
            log_after_spill = gui_control_text(log_edit or 0, 65536)
            check("查看全文" in log_after_spill,
                  "the main log hints at the 查看全文 pager")
            check(f"全文共 {len(expected_bytes)} 字节" in log_after_spill,
                  "the notice reports the exact byte count")
            check(tail not in log_after_spill,
                  "only the 3 KB preview is in the main log (tail marker absent)")
            check(chat_file is not None and chat_file.name in log_after_spill,
                  "the notice names the saved file")

            # ---- v1.2.0: the continuous session transcript ---------------
            session_rows = daemon_ipc(
                manager, port, "GET",
                f"/ipc/sessions?device_id={gui_device['device_id']}",
            ).get("sessions", [])
            active_row = next((row for row in session_rows if row.get("is_active")), None)
            check(active_row is not None, "daemon reports an active session for the GUI device")
            active_session_id = str((active_row or {}).get("session_id") or "")
            check(re.fullmatch(r"sess-[A-Za-z0-9_-]{4,48}", active_session_id) is not None,
                  "the active session id matches the strict sess- pattern")
            session_file = GUI_INBOX / f"session_{active_session_id}.txt"
            check(wait_until(lambda: session_file.is_file()
                             and expected_bytes in session_file.read_bytes(),
                             timeout=30, interval=0.3),
                  "every processed chat turn is appended to inbox\\session_<id>.txt")
            session_bytes = session_file.read_bytes() if session_file.is_file() else b""
            check(b"\r\n" in session_bytes and b"DSH" in session_bytes
                  and "我".encode("gbk") in session_bytes,
                  "the session transcript is GBK + CRLF and labels 我/DSH")
            check(session_bytes.replace(b"\r\n", b"").count(b"\n") == 0
                  and session_bytes.replace(b"\r\n", b"").count(b"\r") == 0,
                  "the session transcript contains no bare LF/CR")

            # ---- paged reader: 16 KB per page, GBK/CRLF aligned -----------
            gui_click(window or 0, 1019)  # 查看全文
            viewer = find_client_window(gui_process.pid, "DSH-98 查看全文", timeout=20)
            check(viewer is not None, "查看全文 opens the paged reader window")
            viewer_edit = gui_child_control(viewer or 0, 2001)
            check(viewer_edit is not None, "the reader exposes its text control")
            viewer_status = gui_control_text(gui_child_control(viewer or 0, 2005) or 0, 256)
            check(f"共 {len(session_bytes)} 字节" in viewer_status,
                  "查看全文 loads the continuous session transcript (not only the last spill file)")
            pages: list[bytes] = []
            page_bytes = gui_control_text(viewer_edit or 0, 20000).encode("gbk")
            pages.append(page_bytes)
            check(len(page_bytes) > 0, "the reader renders the first page")
            for _ in range(1, 24):
                if sum(len(part) for part in pages) >= len(session_bytes):
                    break
                gui_click(viewer or 0, 2003)  # 下一页
                time.sleep(0.3)
                pages.append(gui_control_text(viewer_edit or 0, 20000).encode("gbk"))
            check(len(pages) > 1, "the continuous session really spans multiple 16 KB pages")
            check(all(len(part) <= 16384 for part in pages),
                  "every page is at most 16 KB")
            check(sum(len(part) for part in pages) >= len(session_bytes),
                  "every byte of the continuous session is reachable through the pager")

            def ends_on_complete_char(page: bytes) -> bool:
                """Walk whole GBK pairs from an aligned page start."""
                position = 0
                while position < len(page):
                    byte = page[position]
                    if 0x81 <= byte <= 0xFE:
                        if position + 1 >= len(page):
                            return False
                        position += 2
                    else:
                        position += 1
                return True

            for left, right in zip(pages, pages[1:]):
                check(ends_on_complete_char(left),
                      "a page boundary never splits a GBK double-byte character")
                check(not (left.endswith(b"\r") and right.startswith(b"\n")),
                      "a page boundary never splits a CRLF pair")
            check(b"".join(pages) == session_bytes,
                  "all pages concatenate back to the complete session transcript")
            user32.PostMessageW(ctypes.c_void_p(viewer), 0x0010, 0, 0)  # WM_CLOSE
            time.sleep(0.3)

            # ---- low-resolution layout: the send row stays inside 640x460 ----
            class _Rect(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            class _Point(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
            user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
            user32.ScreenToClient.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Point)]
            user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.SetWindowPos(ctypes.c_void_p(window), None, 0, 0, 640, 460,
                                0x0002 | 0x0004)  # SWP_NOMOVE | SWP_NOZORDER
            time.sleep(0.5)
            client_rect = _Rect()
            user32.GetClientRect(ctypes.c_void_p(window), ctypes.byref(client_rect))

            def control_box(control: int) -> tuple[int, int, int, int]:
                rect = _Rect()
                user32.GetWindowRect(ctypes.c_void_p(control), ctypes.byref(rect))
                point = _Point(rect.left, rect.top)
                user32.ScreenToClient(ctypes.c_void_p(window), ctypes.byref(point))
                return point.x, point.y, rect.right - rect.left, rect.bottom - rect.top

            chat_box = control_box(chat_edit or 0)
            send_box = control_box(send_button or 0)
            log_box = control_box(log_edit or 0)
            newchat_button = gui_child_control(window or 0, 1020)
            archive_button = gui_child_control(window or 0, 1021)
            check(newchat_button is not None and archive_button is not None,
                  "the 新建对话 / 历史归档 buttons exist in the main window")
            newchat_box = control_box(newchat_button or 0)
            archive_box = control_box(archive_button or 0)
            check(chat_box[1] >= 0 and chat_box[1] + chat_box[3] <= client_rect.bottom,
                  f"640x460 下聊天输入框完整位于窗口内 ({chat_box}, client={client_rect.bottom})")
            check(send_box[1] >= 0 and send_box[1] + send_box[3] <= client_rect.bottom,
                  f"640x460 下发送按钮完整位于窗口内 ({send_box})")
            check(newchat_box[1] >= 0 and newchat_box[1] + newchat_box[3] <= client_rect.bottom,
                  f"640x460 下新建对话按钮完整位于窗口内 ({newchat_box})")
            check(archive_box[1] >= 0 and archive_box[1] + archive_box[3] <= client_rect.bottom,
                  f"640x460 下历史归档按钮完整位于窗口内 ({archive_box})")
            check(newchat_box[1] + newchat_box[3] <= chat_box[1]
                  and archive_box[1] + archive_box[3] <= chat_box[1],
                  "the new-chat/archive row sits entirely above the bottom input row")
            check(log_box[1] + log_box[3] <= chat_box[1],
                  f"640x460 下运行日志不与输入行重叠 (log_bottom={log_box[1] + log_box[3]}, chat_top={chat_box[1]})")

            # ---- v1.2.0: new chat resets the active transcript ------------
            section("v1.2.0: 新建对话 resets the session and 历史归档 reads it back")
            old_session_file = GUI_INBOX / f"session_{active_session_id}.txt"
            check(old_session_file.is_file(), "the previous session transcript exists on disk")
            gui_click(window or 0, 1020)  # 新建对话
            check(wait_until(lambda: "--- 已开启新对话 (sess-" in gui_control_text(log_edit or 0, 65536),
                             timeout=30, interval=0.3),
                  "新建对话 prints the new session marker and clears the main log")
            rows_after_new = daemon_ipc(
                manager, port, "GET", f"/ipc/sessions?device_id={gui_device['device_id']}",
            ).get("sessions", [])
            new_active_row = next((row for row in rows_after_new if row.get("is_active")), None)
            new_session_id = str((new_active_row or {}).get("session_id") or "")
            check(bool(new_session_id) and new_session_id != active_session_id,
                  "新建对话 created and activated a different session")
            old_row_after_new = next((row for row in rows_after_new
                                      if row.get("session_id") == active_session_id), None)
            check(old_row_after_new is not None and old_row_after_new.get("archived") is True,
                  "新建对话 archives the previous session")
            new_session_file = GUI_INBOX / f"session_{new_session_id}.txt"
            check(not new_session_file.exists() or new_session_file.stat().st_size == 0,
                  "新建对话 resets the new session's on-disk transcript")

            gui_set_control_text(chat_edit or 0, "新对话后的消息")
            gui_click(window or 0, 1018)  # 发送
            check(wait_until(lambda: new_session_file.is_file()
                             and "ECHO: 新对话后的消息".encode("gbk") in new_session_file.read_bytes(),
                             timeout=45, interval=0.3),
                  "replies after 新建对话 are appended to session_<new id>.txt")

            # ---- 历史归档 dialog: list + view the archived transcript -----
            gui_click(window or 0, 1021)  # 历史归档
            archive_dialog = find_client_window(gui_process.pid, "DSH-98 历史归档", timeout=20)
            check(archive_dialog is not None, "历史归档 opens the native modal archive dialog")
            archive_list = gui_child_control(archive_dialog or 0, 2101)
            check(archive_list is not None and gui_list_count(archive_list or 0) >= 2,
                  "the archive dialog lists the session history in a LISTBOX")
            rows_for_dialog = daemon_ipc(
                manager, port, "GET", f"/ipc/sessions?device_id={gui_device['device_id']}",
            ).get("sessions", [])
            old_index = next((index for index, row in enumerate(rows_for_dialog)
                              if row.get("session_id") == active_session_id), 0)
            gui_list_select(archive_list or 0, old_index)
            gui_click(archive_dialog or 0, 2102)  # 查看归档
            archive_viewer = find_client_window(gui_process.pid, "DSH-98 查看全文", timeout=25)
            check(archive_viewer is not None, "查看归档 opens the reused 16 KB pager")
            archive_file = GUI_INBOX / f"archive_{active_session_id}.txt"
            check(wait_until(lambda: archive_file.is_file() and archive_file.stat().st_size > 0,
                             timeout=25, interval=0.3),
                  "查看归档 saves the GBK transcript to inbox\\archive_<id>.txt")
            expected_archive = daemon_ipc(
                manager, port, "GET", f"/ipc/sessions/{active_session_id}",
            ).get("text", "").encode("gbk", errors="replace")
            actual_archive = archive_file.read_bytes() if archive_file.is_file() else b""
            check(actual_archive == expected_archive,
                  "the archive file is byte-identical to the daemon's GBK transcript")
            check(expected_text.encode("gbk") in actual_archive,
                  "the archived session contains the earlier long reply")
            archive_status = gui_control_text(
                gui_child_control(archive_viewer or 0, 2005) or 0, 256)
            check(f"共 {len(actual_archive)} 字节" in archive_status,
                  "the pager reports the archive's exact byte count")
            user32.PostMessageW(ctypes.c_void_p(archive_viewer), 0x0010, 0, 0)  # WM_CLOSE
            time.sleep(0.3)

            # ---- 切换继续 re-activates the archived session ---------------
            user32.PostMessageW(ctypes.c_void_p(window), 0x0111, 1021, 0)  # 历史归档
            archive_dialog = find_client_window(gui_process.pid, "DSH-98 历史归档", timeout=20)
            check(archive_dialog is not None, "历史归档 can be reopened for 切换继续")
            archive_list = gui_child_control(archive_dialog or 0, 2101)
            gui_list_select(archive_list or 0, old_index)
            gui_click(archive_dialog or 0, 2103)  # 切换继续
            check(wait_until(lambda: f"--- 已切换对话 ({active_session_id})"
                             in gui_control_text(log_edit or 0, 65536),
                             timeout=30, interval=0.3),
                  "切换继续 prints the switched-session marker")
            rows_after_switch = daemon_ipc(
                manager, port, "GET", f"/ipc/sessions?device_id={gui_device['device_id']}",
            ).get("sessions", [])
            switched_active = next((row for row in rows_after_switch if row.get("is_active")), None)
            check(str((switched_active or {}).get("session_id") or "") == active_session_id,
                  "切换继续 makes the archived session active again on the daemon")
            before_switch_bytes = old_session_file.read_bytes()
            gui_set_control_text(chat_edit or 0, "切换后的消息")
            gui_click(window or 0, 1018)  # 发送
            check(wait_until(lambda: old_session_file.is_file()
                             and len(old_session_file.read_bytes()) > len(before_switch_bytes)
                             and "ECHO: 切换后的消息".encode("gbk") in old_session_file.read_bytes(),
                             timeout=45, interval=0.3),
                  "replies after 切换继续 append to the original session transcript")

            # ---- v1.2.0 demo/redaction mode ---------------------------
            section("v1.2.0 隐藏敏感信息: controls, log, pager and archive are redacted")
            hide_box = gui_child_control(window or 0, 1022)
            check(hide_box is not None, "the main window exposes the 隐藏敏感信息 checkbox")
            check(gui_checkbox_state(hide_box or 0) == 0, "redaction mode starts unchecked")
            real_host = gui_control_text(host_edit or 0)
            secret_ip = "203.0.113.77"
            secret_token = "a" * 64
            secret_sha = "c" * 64
            secret_code = "654321"
            secret_path = "C:\\Users\\alice\\secret.txt"
            sensitive_text = (
                f"敏感测试 IP {secret_ip} 通配 0.0.0.0 广播 255.255.255.255 "
                f"本机 127.0.0.1 名称 WIN98-GUI 标识 {gui_device['device_id']} "
                f"路径 {secret_path} token={secret_token} sha256={secret_sha} "
                f"配对码 {secret_code}"
            )
            gui_set_control_text(chat_edit or 0, sensitive_text)
            gui_click(window or 0, 1018)  # 发送
            check(wait_until(lambda: secret_ip in gui_control_text(log_edit or 0, 100000),
                             timeout=45, interval=0.3),
                  "the sensitive chat turn is visible before redaction is enabled")
            check(wait_until(lambda: old_session_file.is_file()
                             and sensitive_text.encode("gbk") in old_session_file.read_bytes(),
                             timeout=30, interval=0.3),
                  "the on-disk session transcript keeps the raw text")

            gui_checkbox_click(hide_box or 0)
            check(gui_checkbox_state(hide_box or 0) == 1, "the checkbox toggles to checked")
            check(wait_until(lambda: gui_control_text(host_edit or 0) == "[IP已隐藏]",
                             timeout=15, interval=0.2),
                  "hidden mode masks the host edit as [IP已隐藏]")
            check(gui_edit_readonly(host_edit or 0),
                  "the masked host edit is read-only (no mask can be saved as an IP)")
            check(gui_password_char(code_edit or 0) == ord('*'),
                  "hidden mode masks the pairing-code edit with ES_PASSWORD")
            hidden_log = gui_control_text(log_edit or 0, 100000)
            status_text = gui_control_text(gui_child_control(window or 0, 1012) or 0, 512)
            secrets = (secret_ip, gui_device["device_id"], "WIN98-GUI", "alice",
                       secret_token, secret_code)
            check(all(secret not in hidden_log for secret in secrets),
                  "the running log contains no IP, device id/name, user path, token or pairing code")
            check(secret_sha in hidden_log,
                  "a normal SHA-256 checksum survives redaction")
            check("0.0.0.0" in hidden_log and "255.255.255.255" in hidden_log
                  and "127.0.0.1" in hidden_log,
                  "the log keeps the exempt wildcard/broadcast/loopback IPs")
            check("****[TOKEN已隐藏]****[TOKEN已隐藏]" not in hidden_log
                  and "[设备名已隐藏][设备名已隐藏]" not in hidden_log,
                  "redaction markers are not nested (idempotent)")
            check(all(secret not in status_text for secret in (secret_ip, gui_device["device_id"])),
                  "the status bar contains no real IP or device id")
            check("dev-****" in status_text,
                  "the status bar shows the masked device id while hidden")
            for marker in ("***.***.***.***", "dev-****", "[设备名已隐藏]",
                           "C:\\Users\\***\\", "****[TOKEN已隐藏]****", "******"):
                check(marker in hidden_log or marker in status_text,
                      f"hidden log/status shows the expected mask: {marker}")
            gui_config_text = gui_config.read_text(encoding="latin-1", errors="replace")
            check("hide_sensitive=1" in gui_config_text,
                  "hide_sensitive=1 is persisted in dsh98_client.ini")
            check(f"host={real_host}" in gui_config_text,
                  "the ini keeps the real host while the UI shows the mask")

            gui_click(window or 0, 1019)  # 查看全文
            hidden_viewer = find_client_window(gui_process.pid, "DSH-98 查看全文", timeout=20)
            check(hidden_viewer is not None, "the pager opens while redaction is active")
            hidden_edit = gui_child_control(hidden_viewer or 0, 2001)
            hidden_pages: list[bytes] = []
            for page_index in range(0, 30):
                if page_index > 0:
                    gui_click(hidden_viewer or 0, 2003)  # 下一页
                    time.sleep(0.2)
                hidden_pages.append(gui_control_text(hidden_edit or 0, 20000).encode("gbk"))
            hidden_text = b"".join(hidden_pages).decode("gbk", errors="replace")
            check(all(secret not in hidden_text for secret in secrets),
                  "no pager page leaks IP, device id/name, user path, token or pairing code")
            check("***.***.***.***" in hidden_text and "dev-****" in hidden_text
                  and "[设备名已隐藏]" in hidden_text and "C:\\Users\\***\\" in hidden_text,
                  "the pager shows the redaction markers instead of raw values")
            check(secret_sha in hidden_text,
                  "the pager keeps a normal SHA-256 checksum unmasked")
            check("0.0.0.0" in hidden_text and "255.255.255.255" in hidden_text
                  and "127.0.0.1" in hidden_text,
                  "the pager keeps the exempt wildcard/broadcast/loopback IPs")
            check(sensitive_text.encode("gbk") in old_session_file.read_bytes(),
                  "the raw session file remains unchanged on disk")
            user32.PostMessageW(ctypes.c_void_p(hidden_viewer), 0x0010, 0, 0)  # WM_CLOSE
            time.sleep(0.3)

            # ---- v1.2.1: the real Windows XP crash reproduction ----------
            section("v1.2.1: 隐藏敏感信息 + 双 file.download + 最小化/还原 + 连续轮询")
            # Reported field crash: hide-sensitive on, two file.download tasks
            # finished (rows DELIVERED/完成, 待处理任务 0), the window was then
            # minimised with no further clicks, and minutes later dsh98.exe
            # died with 0xc0000005 at 0x0040df55 (inside the CRT's __MemFree).
            # The cause was an unsynchronised C run-time heap: the UI timer
            # frees redaction buffers while the worker thread allocates /poll
            # JSON buffers.  This block reproduces the exact sequence and then
            # hammers the timer/worker pair, so the regression cannot return
            # silently.
            tasks_list = gui_child_control(window or 0, 1014)
            status_label = gui_child_control(window or 0, 1012)
            check(tasks_list is not None and status_label is not None,
                  "GUI exposes the 任务记录 LISTBOX and the 状态 label")
            check(gui_checkbox_state(hide_box or 0) == 1,
                  "the crash scenario starts with 隐藏敏感信息 checked")

            boot_payload = bytes((index * 7 + 11) & 0xFF for index in range(98304))
            setup_payload = bytes((index * 13 + 3) & 0xFF for index in range(163840))
            boot_info = stage_share(manager, port, "boot-download.exe", boot_payload)
            setup_info = stage_share(manager, port, "sys-setup.exe", setup_payload)
            download_ids: list[str] = []
            for name, info in (("boot-download.exe", boot_info),
                               ("sys-setup.exe", setup_info)):
                task = enqueue(manager, port, gui_device["device_id"], "file.download",
                               {"name": name, "path": f"inbox/{name}",
                                "sha256": info["sha256"], "crc32": info["crc32"]})
                download_ids.append(task["task_id"])
            check(len(set(download_ids)) == 2,
                  "two independent file.download tasks were queued")
            for task_id in download_ids:
                check(wait_until(
                    lambda task_id=task_id: get_task(manager, port, task_id)["status"] == "COMPLETED",
                    timeout=60, interval=0.3),
                    f"file.download task {task_id[:12]} reached COMPLETED on the GUI client")
            for name, payload in (("boot-download.exe", boot_payload),
                                  ("sys-setup.exe", setup_payload)):
                downloaded = GUI_INBOX / name
                check(wait_until(lambda downloaded=downloaded: downloaded.is_file(),
                                 timeout=20, interval=0.2),
                      f"{name} landed in the client inbox\\")
                actual = downloaded.read_bytes() if downloaded.is_file() else b""
                check(actual == payload,
                      f"{name} is byte-identical to the staged file")
                check(hashlib.sha256(actual).hexdigest() == hashlib.sha256(payload).hexdigest(),
                      f"{name} SHA-256 matches the staged digest")
            check(wait_until(lambda: gui_list_count(tasks_list or 0) >= 2,
                             timeout=20, interval=0.2),
                  "任务记录 lists both completed downloads")

            def completed_download_rows() -> int:
                rows = [gui_list_item(tasks_list or 0, index)
                        for index in range(gui_list_count(tasks_list or 0))]
                return sum(1 for row in rows if "file.download" in row and "完成" in row)

            # The 完成 rows are published by the worker as each /result report
            # lands, so wait for both instead of sampling the list once.
            check(wait_until(lambda: completed_download_rows() >= 2,
                             timeout=20, interval=0.2),
                  "both file.download rows show 完成")
            check(wait_until(lambda: "待处理任务 0" in gui_control_text(status_label or 0, 512),
                             timeout=20, interval=0.2),
                  "the status bar reports 待处理任务 0 once both downloads finished")

            # v1.4.0 audit: the task LISTBOX must carry LBS_NOTIFY, and a real
            # WM_LBUTTONDBLCLK on a completed file.download row must open the
            # native 任务详情 MessageBox with the full task fields.
            tasks_style = gui_window_style(tasks_list or 0)
            check(bool(tasks_style & 0x0001),
                  "任务记录 LISTBOX window style includes LBS_NOTIFY (0x0001)")
            task_rows = [gui_list_item(tasks_list or 0, row)
                         for row in range(gui_list_count(tasks_list or 0))]
            download_index = next(
                (row for row, text in enumerate(task_rows)
                 if "file.download" in text and "完成" in text),
                None,
            )
            check(download_index is not None,
                  "a completed file.download row is available for the double-click test")
            gui_list_double_click(tasks_list or 0, download_index or 0)
            detail_dialog = find_client_window(gui_process.pid, "任务详情", timeout=15)
            check(detail_dialog is not None,
                  "real WM_LBUTTONDBLCLK on the task LISTBOX opens the 任务详情 dialog")
            detail_text = "\n".join(gui_child_texts(detail_dialog or 0)) if detail_dialog else ""
            check("任务 ID:" in detail_text and "能力类型:" in detail_text
                  and "file.download" in detail_text,
                  "任务详情 shows the task id and capability type")
            check("boot-download.exe" in detail_text and "SHA-256:" in detail_text
                  and "CRC32:" in detail_text and "字节数:" in detail_text,
                  "任务详情 shows the full filename, byte count, SHA-256 and CRC32")
            if detail_dialog:
                user32.PostMessageW(ctypes.c_void_p(detail_dialog), 0x0010, 0, 0)  # WM_CLOSE
            check(wait_until(
                lambda: find_client_window(gui_process.pid, "任务详情", timeout=0.1) is None,
                timeout=10, interval=0.2),
                "the 任务详情 MessageBox closes cleanly")
            check(gui_process.poll() is None,
                  "the GUI process survives the task-detail popup")

            # Minimise exactly like the user did (WM_SIZE / SIZE_MINIMIZED from
            # ShowWindow), restore, and force several UI refresh ticks plus
            # background /poll rounds between cycles.
            cycles = 0
            for cycle in range(6):
                gui_show_window(window or 0, 6)            # SW_MINIMIZE
                gui_post_size(window or 0, 1, 0, 0)        # SIZE_MINIMIZED
                time.sleep(0.4)
                check(gui_process.poll() is None,
                      f"client survives minimise round {cycle + 1}")
                gui_show_window(window or 0, 9)            # SW_RESTORE
                gui_post_size(window or 0, 0, 720, 560)    # SIZE_RESTORED
                for _ in range(4):
                    gui_post_timer(window or 0, 1)
                time.sleep(0.5)
                check(gui_process.poll() is None,
                      f"client survives restore + log refresh round {cycle + 1}")
                for _ in range(2):
                    time.sleep(1.1)                        # background /poll
                    check(gui_process.poll() is None,
                          f"client survives idle /poll heartbeat round {cycle + 1}")
                cycles += 1
            check(cycles == 6,
                  "six minimise/restore cycles with background polling were delivered")

            status_after = gui_control_text(status_label or 0, 512)
            log_after = gui_control_text(log_edit or 0, 100000)
            check(gui_process.poll() is None,
                  "the client process is still alive after the full scenario")
            check("待处理任务 0" in status_after,
                  "the status bar still reports 待处理任务 0 after minimise/restore")
            check(all(secret not in log_after
                      for secret in (secret_ip, gui_device["device_id"], "alice")),
                  "运行日志 is still redacted after minimise/restore and idle polls")
            check(all(secret not in status_after
                      for secret in (secret_ip, gui_device["device_id"])),
                  "the status bar is still redacted after minimise/restore")
            check("dev-****" in status_after,
                  "the redacted device id survives the minimise/restore cycles")
            check(gui_list_count(tasks_list or 0) >= 2,
                  "任务记录 still lists both downloads after the cycles")
            gui_set_control_text(chat_edit or 0, "最小化恢复后的对话")
            gui_click(window or 0, 1018)  # 发送
            check(wait_until(lambda: "ECHO: 最小化恢复后的对话"
                             in gui_control_text(log_edit or 0, 100000),
                             timeout=45, interval=0.3),
                  "the worker thread still round-trips /chat after minimise and idle polls")
            check(gui_process.poll() is None,
                  "the client is alive and healthy after the crash scenario")

            gui_checkbox_click(hide_box or 0)
            check(wait_until(lambda: gui_checkbox_state(hide_box or 0) == 0
                             and gui_control_text(host_edit or 0) == real_host,
                             timeout=15, interval=0.2),
                  "unchecking restores the real host in the edit box")
            check(not gui_edit_readonly(host_edit or 0) and gui_password_char(code_edit or 0) == 0,
                  "unchecking restores the host edit and plain pairing-code style")
            check(wait_until(lambda: secret_ip in gui_control_text(log_edit or 0, 100000),
                             timeout=20, interval=0.2),
                  "unchecking restores the raw text in the running log")
            gui_config_text = gui_config.read_text(encoding="latin-1", errors="replace")
            check("hide_sensitive=0" in gui_config_text,
                  "hide_sensitive=0 is persisted after unchecking")

            # ---- hidden archive browser and its pager -----------------
            renamed_title = f"敏感 {secret_ip} C:\\Users\\alice\\x"
            daemon_ipc(manager, port, "PATCH", f"/ipc/sessions/{active_session_id}",
                       {"title": renamed_title})
            gui_checkbox_click(hide_box or 0)
            check(wait_until(lambda: gui_checkbox_state(hide_box or 0) == 1,
                             timeout=15, interval=0.2),
                  "redaction can be re-enabled for the archive browser")
            gui_click(window or 0, 1021)  # 历史归档
            hidden_dialog = find_client_window(gui_process.pid, "DSH-98 历史归档", timeout=20)
            check(hidden_dialog is not None, "the archive dialog opens in redaction mode")
            hidden_list = gui_child_control(hidden_dialog or 0, 2101)
            check(hidden_list is not None and gui_list_count(hidden_list or 0) >= 1,
                  "the archive LISTBOX is populated while hidden")
            rows_for_hidden = daemon_ipc(
                manager, port, "GET", f"/ipc/sessions?device_id={gui_device['device_id']}",
            ).get("sessions", [])
            hidden_index = next((index for index, row in enumerate(rows_for_hidden)
                                 if row.get("session_id") == active_session_id), 0)
            hidden_items = [gui_list_item(hidden_list or 0, index)
                            for index in range(gui_list_count(hidden_list or 0))]
            check(all(secret_ip not in item and "alice" not in item for item in hidden_items),
                  "archive list rows do not leak the sensitive title")
            gui_list_select(hidden_list or 0, hidden_index)
            gui_click(hidden_dialog or 0, 2102)  # 查看归档
            hidden_archive_viewer = find_client_window(gui_process.pid, "DSH-98 查看全文",
                                                       timeout=25)
            check(hidden_archive_viewer is not None, "查看归档 opens the pager while hidden")
            archive_path = GUI_INBOX / f"archive_{active_session_id}.txt"
            check(wait_until(lambda: archive_path.is_file() and archive_path.stat().st_size > 0,
                             timeout=25, interval=0.3),
                  "the archive is written to inbox\\archive_<id>.txt")
            archive_edit = gui_child_control(hidden_archive_viewer or 0, 2001)
            archive_pages: list[bytes] = []
            for page_index in range(0, 30):
                if page_index > 0:
                    gui_click(hidden_archive_viewer or 0, 2003)
                    time.sleep(0.2)
                archive_pages.append(gui_control_text(archive_edit or 0, 20000).encode("gbk"))
            archive_text = b"".join(archive_pages).decode("gbk", errors="replace")
            check(all(secret not in archive_text for secret in secrets),
                  "no archive page leaks the sensitive values")
            check(secret_sha in archive_text,
                  "the archive pager keeps a normal SHA-256 checksum unmasked")
            check("0.0.0.0" in archive_text and "255.255.255.255" in archive_text
                  and "127.0.0.1" in archive_text,
                  "the archive pager keeps the exempt wildcard/broadcast/loopback IPs")
            check(secret_ip.encode("gbk") in archive_path.read_bytes()
                  and sensitive_text.encode("gbk") in archive_path.read_bytes(),
                  "the archive file itself keeps the raw GBK transcript")
            user32.PostMessageW(ctypes.c_void_p(hidden_archive_viewer), 0x0010, 0, 0)
            time.sleep(0.3)
            gui_checkbox_click(hide_box or 0)
            check(wait_until(lambda: gui_checkbox_state(hide_box or 0) == 0,
                             timeout=15, interval=0.2),
                  "redaction can be switched off again after the archive check")

            # ---- active session deletion: local archive stays independent --
            archive_before_delete = archive_path.read_bytes()
            deleted = daemon_ipc(
                manager, port, "DELETE", f"/ipc/sessions/{active_session_id}")
            check(deleted.get("ok") is True and deleted.get("deleted") is True,
                  "the daemon deletes the client's active session through IPC")
            check(archive_path.is_file()
                  and archive_path.read_bytes() == archive_before_delete,
                  "server-side session deletion never removes the local inbox archive")
            gui_set_control_text(chat_edit or 0, "删除会话后继续")
            gui_click(window or 0, 1018)  # 发送
            check(wait_until(lambda: "ECHO: 删除会话后继续"
                             in gui_control_text(log_edit or 0, 100000),
                             timeout=45, interval=0.3),
                  "the client continues chatting after its active session was deleted")
            rows_after_delete = daemon_ipc(
                manager, port, "GET", f"/ipc/sessions?device_id={gui_device['device_id']}",
            ).get("sessions", [])
            replacement_active = next((row for row in rows_after_delete
                                       if row.get("is_active")), None)
            check(replacement_active is not None
                  and replacement_active.get("session_id") != active_session_id,
                  "the daemon auto-created a replacement active session after deletion")

            user32.PostMessageW(ctypes.c_void_p(window), 0x0010, 0, 0)  # WM_CLOSE
            check(gui_process.wait(timeout=25) == 0, "GUI closes cleanly after discovery pairing")
        finally:
            if gui_process.poll() is None:
                gui_process.kill()
                try:
                    gui_process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
            gui_config.unlink(missing_ok=True)
            if GUI_INBOX.exists():
                for leftover in GUI_INBOX.iterdir():
                    if not leftover.is_file() or leftover.name in gui_inbox_before:
                        continue
                    try:
                        leftover.unlink(missing_ok=True)
                    except OSError:
                        pass

        # ---- run 1: pair, register, chat, execute tasks -------------------
        code = issue_code(manager, port)
        check(len(code) == 6 and code.isdigit(), "daemon issued a six-digit pairing code")
        chat_text = "你好，DSH-98"
        run = ClientRun([
            "--host", "127.0.0.1", "--port", str(port), "--udp-port", str(udp_port),
            "--pair-code", code, "--duration", "30", "--name", "WIN98-CLIENT",
            "--os", "Windows 98", "--chat", chat_text,
        ], timeout=65)
        runs.append(run)
        target = run.wait_for_line("TESTTARGET", timeout=15)
        check(target is not None, "client harness starts and reports its target")
        pair_line = run.wait_for_line("TESTPAIR", timeout=20)
        check(pair_line is not None, "client POST /pair completes")
        pair_info = parse_test_line(pair_line or "")
        check(pair_info.get("ok") == "1", "client pairing returned ok")
        check(pair_info.get("token_len") == "64", "client received a 64-hex device token")
        device_id = pair_info.get("device_id", "")
        check(device_id.startswith("dev-"), "client received a device_id")

        ready = run.wait_for_line("TESTREADY", timeout=20)
        check(ready is not None, "client registers and announces readiness")
        chat_line = run.wait_for_line("TESTCHAT", timeout=20)
        check(chat_line is not None and "ok=1" in chat_line,
              "client POST /chat round-trips through the echo backend")

        devices = list_devices(manager, port)
        check(any(d["device_id"] == device_id for d in devices), "daemon registry holds the client device")
        device = next(d for d in devices if d["device_id"] == device_id)
        check(device["os"] == "Windows 98", "client reported its OS string as GBK")
        check(device["generation"] == "win98", "daemon mapped the device to the win98 generation")
        check(len(device["caps"]) == 10 and "fs.push" not in device["caps"],
              "client negotiated its 10 implemented capabilities")
        check("chat" in device["caps"] and "file.download" in device["caps"],
              "capabilities include chat and file.download")
        check("proc.list" in device["caps"] and "diag.logs" in device["caps"],
              "v1.3.0 read-only proc.list / diag.logs capabilities are negotiated")
        check("fs.pull" in device["caps"],
              "v1.4.0 controlled fs.pull capability is negotiated")
        check("screen.capture" in device["caps"],
              "v1.4.0 Milestone 2 screen.capture capability is negotiated")
        check(device.get("os_tier") == "nt5",
              "the client reported its runtime os_tier as nt5 on this Windows host")

        # baseline public endpoints untouched by the client
        status_code, headers, body = download(port, "/ping")
        check(status_code == 200 and b'"service":"DSH98"' in body,
              "GET /ping still answers GBK JSON for the retro client")

        # staged file for file.download
        payload = "你好 DSH-98 文件下发测试\n".encode("gbk") * 3
        staged = stage_share(manager, port, "hello.txt", payload)
        check(staged["size"] == len(payload), "daemon staged the download file")

        # v1.3.0 B1 regression: a 900 KiB file spans four 256 KiB ranges and
        # forces the first recv() to carry the 500-byte header plus body bytes
        # in one TCP segment.  This is a real end-to-end transfer, not a regex.
        chunked_payload = bytes((index * 37) % 256 for index in range(900 * 1024))
        chunked_staged = stage_share(manager, port, "chunked.bin", chunked_payload)
        check(chunked_staged["size"] == len(chunked_payload),
              "daemon staged a 900 KiB file for the multi-chunk download")

        # v1.4.0 resume: pre-create .part files as if a previous transfer was
        # interrupted.  resume.bin keeps a valid prefix (must resume and end
        # with the exact SHA-256); restart.bin has a corrupt prefix (server
        # returns 409 and the client must truncate and restart from zero).
        resume_payload = bytes((index * 17 + 3) % 256 for index in range(700 * 1024))
        stage_share(manager, port, "resume.bin", resume_payload)
        resume_part = 300 * 1024
        CLIENT_INBOX.mkdir(parents=True, exist_ok=True)
        (CLIENT_INBOX / "resume.bin.part").write_bytes(resume_payload[:resume_part])
        restart_payload = bytes((index * 19 + 9) % 256 for index in range(400 * 1024))
        stage_share(manager, port, "restart.bin", restart_payload)
        (CLIENT_INBOX / "restart.bin.part").write_bytes(b"\x00" * (300 * 1024))

        # v1.4.0 fs.pull source file inside the client's share\ sandbox
        pull_payload = "DSH98 回传测试内容\n".encode("gbk") * 80
        (CLIENT_SHARE / "pull-me.txt").write_bytes(pull_payload)

        tasks: dict[str, str] = {}

        def add(kind: str, body: dict[str, Any], *, key: str) -> str:
            task = enqueue(manager, port, device_id, kind, body)
            tasks[key] = task["task_id"]
            return task["task_id"]

        dedup_id = add("sys.info", {}, key="sys_info")
        add("diag.snapshot", {}, key="diag")
        add("fs.list", {"path": ""}, key="fs_list_root")
        add("fs.list", {"path": "sub"}, key="fs_list_sub")
        add("fs.read", {"path": "notes.txt"}, key="fs_read")
        add("chat", {"text": "任务测试：你好"}, key="chat_task")
        add("file.download", {"name": "hello.txt", "path": "inbox/hello.txt"}, key="download")
        add("file.download", {"name": "chunked.bin", "path": "inbox/chunked.bin"},
            key="download_chunked")
        add("file.download", {"name": "resume.bin", "path": "inbox/resume.bin"},
            key="download_resume")
        add("file.download", {"name": "restart.bin", "path": "inbox/restart.bin"},
            key="download_restart")
        add("fs.pull", {"path": "share/pull-me.txt"}, key="fs_pull")
        add("screen.capture", {}, key="screen_capture")
        add("proc.list", {}, key="proc_list")
        add("diag.logs", {}, key="diag_logs")

        try:
            enqueue(manager, port, device_id, "fs.pull", {"path": "../secret.txt"})
            pull_traversal_rejected = False
        except DaemonError as exc:
            pull_traversal_rejected = exc.code == "PATH_TRAVERSAL"
        check(pull_traversal_rejected,
              "daemon rejects fs.pull path traversal before queuing a task")

        # fs.push is outside this client's negotiated capability set; the
        # daemon must refuse to queue it rather than black-holing the task.
        try:
            enqueue(manager, port, device_id, "fs.push",
                    {"path": "x.txt", "size": 1, "sha256": "0" * 64})
            push_rejected = False
        except DaemonError as exc:
            push_rejected = exc.code == "OP_NOT_CAPABLE"
        check(push_rejected, "daemon refuses fs.push for a client that did not negotiate it")

        # idempotent re-enqueue must collapse onto the same task id
        again = enqueue(manager, port, device_id, "sys.info", {}, idempotency_key="phase3-dedup")
        again2 = enqueue(manager, port, device_id, "sys.info", {}, idempotency_key="phase3-dedup")
        check(again["task_id"] == again2["task_id"], "idempotency_key collapses duplicate tasks")
        tasks["dedup"] = again["task_id"]

        exit_code = run.wait(timeout=55)
        check(exit_code == 0, "client harness exits 0 after the task window")
        done = find_test_line(run.lines, "DONE")
        check(done is not None and done.get("ok") == "1",
              "client reports a clean run (TESTDONE ok=1)")
        check(int(done.get("tasks", "0")) >= 12 if done else False,
              "client processed at least twelve queued tasks including resume and fs.pull")

        # task state machine outcomes
        sys_task = get_task(manager, port, tasks["sys_info"])
        check(sys_task["status"] == "COMPLETED", "sys.info reached COMPLETED")
        sys_result = sys_task.get("result") or {}
        check(sys_result.get("os") and sys_result.get("computer") is not None,
              "sys.info result carries OS and computer name")
        check(sys_result.get("proto") == 1, "sys.info result reports protocol version 1")
        check(isinstance(sys_result.get("caps"), list) and len(sys_result["caps"]) == 10,
              "sys.info result echoes the negotiated capability set")

        # data precision: memory bytes -> MB, real build, >2 GB disk capacity
        check(isinstance(sys_result.get("memory_total_bytes"), int)
              and sys_result["memory_total_bytes"] > 0,
              "sys.info stores physical memory in bytes")
        check(sys_result.get("memory_total_mb")
              == (sys_result["memory_total_bytes"] + 524288) // 1048576,
              "sys.info rounds memory bytes to the nearest MB")
        check(sys_result.get("memory_total_bytes") != sys_result.get("memory_total_mb"),
              "memory byte count is not silently relabelled as KB/MB")
        check(isinstance(sys_result.get("memory_avail_bytes"), int)
              and 0 < sys_result["memory_avail_bytes"] <= sys_result["memory_total_bytes"],
              "sys.info keeps available memory in bytes within the total")
        check("memory_total_kb" not in sys_result, "sys.info no longer exposes a KB field")
        check(isinstance(sys_result.get("disk_total_mb"), int)
              and sys_result["disk_total_mb"] >= sys_result.get("disk_free_mb", 0) > 0,
              "sys.info reports free <= total disk capacity in MB")
        expected_total_mb = shutil.disk_usage(REPO.drive + "\\").total // (1024 * 1024)
        check(abs(sys_result["disk_total_mb"] - expected_total_mb) <= 1,
              f"sys.info disk total matches the 64-bit OS view ({expected_total_mb} MB, no 2 GB cap)")

        diag_task = get_task(manager, port, tasks["diag"])
        check(diag_task["status"] == "COMPLETED", "diag.snapshot reached COMPLETED")
        diag_result = diag_task.get("result") or {}
        check(diag_result.get("command_output_present") == 1,
              "diag.snapshot captured COMSPEC output via temp-file redirection")
        check(str(diag_result.get("ver", "")).strip() != "",
              "diag.snapshot includes the ver command output")
        check("inbox" in str(diag_result.get("inbox", "")) or diag_result.get("inbox"),
              "diag.snapshot reports the client inbox path")
        check(diag_result.get("memory_total_bytes") == sys_result.get("memory_total_bytes"),
              "diag.snapshot reports the same byte-accurate memory total")
        check(diag_result.get("memory_total_mb")
              == (diag_result["memory_total_bytes"] + 524288) // 1048576,
              "diag.snapshot rounds memory bytes to the nearest MB")
        check("memory_total_kb" not in diag_result, "diag.snapshot no longer exposes a KB field")
        check(isinstance(diag_result.get("disk_total_mb"), int)
              and diag_result["disk_total_mb"] >= diag_result.get("disk_free_mb", 0) > 0,
              "diag.snapshot reports free <= total disk capacity in MB")
        check(re.fullmatch(r"\d+\.\d+\.\d+", str(diag_result.get("version", ""))) is not None,
              f"version string is major.minor.build ({diag_result.get('version')})")
        version_parts = str(diag_result.get("version", "")).split(".")
        check(len(version_parts) == 3 and 0 <= int(version_parts[2]) < 65536,
              "build component is the real LOWORD value (fits 16 bits)")

        list_task = get_task(manager, port, tasks["fs_list_root"])
        check(list_task["status"] == "COMPLETED", "fs.list on the staging root reached COMPLETED")
        entries = (list_task.get("result") or {}).get("entries") or []
        names = {entry.get("name") for entry in entries}
        check("notes.txt" in names, "fs.list sees the staging file")
        check("sub" in names and any(entry.get("dir") == 1 for entry in entries if entry.get("name") == "sub"),
              "fs.list marks directories")

        sub_task = get_task(manager, port, tasks["fs_list_sub"])
        check(sub_task["status"] == "COMPLETED", "fs.list on a subdirectory reached COMPLETED")
        sub_names = {entry.get("name") for entry in ((sub_task.get("result") or {}).get("entries") or [])}
        check("nested.txt" in sub_names, "fs.list enumerates a nested directory")

        read_task = get_task(manager, port, tasks["fs_read"])
        check(read_task["status"] == "COMPLETED", "fs.read reached COMPLETED")
        read_result = read_task.get("result") or {}
        check(str(read_result.get("content", "")).startswith("DSH98 暂存目录测试文件"),
              "fs.read returns GBK text intact across the bridge")
        check(read_result.get("truncated") == 0, "fs.read reports the file was not truncated")

        chat_task = get_task(manager, port, tasks["chat_task"])
        check(chat_task["status"] == "COMPLETED", "chat task reached COMPLETED")
        check("ECHO" in str((chat_task.get("result") or {}).get("reply", "")),
              "chat task reply came from the daemon chat backend")

        download_task = get_task(manager, port, tasks["download"])
        check(download_task["status"] == "COMPLETED", "file.download reached COMPLETED")
        download_result = download_task.get("result") or {}
        check(download_result.get("verified") is True, "client verified SHA-256/CRC32 of the download")
        expected_sha = hashlib.sha256(payload).hexdigest()
        check(download_result.get("sha256") == expected_sha, "download SHA-256 matches the staged file")
        inbox_file = CLIENT_INBOX / "hello.txt"
        check(inbox_file.is_file(), "download landed in the client inbox directory")
        check(inbox_file.read_bytes() == payload, "downloaded bytes are byte-identical")
        check(download_result.get("path") == "inbox/hello.txt", "download result records the inbox path")

        # v1.3.0 B1: four ranged chunks (256+256+256+132 KiB) must survive
        # header/body coalescing in the first recv() with exact bytes.
        chunked_task = get_task(manager, port, tasks["download_chunked"])
        check(chunked_task["status"] == "COMPLETED",
              "a 900 KiB multi-chunk download reached COMPLETED")
        chunked_result = chunked_task.get("result") or {}
        check(chunked_result.get("verified") is True and
              chunked_result.get("size") == len(chunked_payload),
              "the multi-chunk download reports the exact 900 KiB size and verified=true")
        chunked_inbox = CLIENT_INBOX / "chunked.bin"
        check(chunked_inbox.is_file(), "the multi-chunk file landed in inbox\\")
        check(chunked_inbox.read_bytes() == chunked_payload,
              "all four ranges are byte-identical after header/body coalescing")
        check(chunked_result.get("sha256") == hashlib.sha256(chunked_payload).hexdigest(),
              "the multi-chunk download's SHA-256 matches the staged file")

        # v1.4.0 resume recovery: .part with a valid prefix must be continued
        # and the final inbox file must still pass the whole-file SHA-256.
        resume_task = get_task(manager, port, tasks["download_resume"])
        check(resume_task["status"] == "COMPLETED",
              "file.download with an existing .part reached COMPLETED")
        resume_result = resume_task.get("result") or {}
        check(resume_result.get("verified") is True
              and resume_result.get("size") == len(resume_payload),
              "resumed download reports the full size and verified=true")
        resume_inbox = CLIENT_INBOX / "resume.bin"
        check(resume_inbox.is_file()
              and resume_inbox.read_bytes() == resume_payload,
              "bytes recovered through the .part resume path are byte-identical")
        check(resume_result.get("sha256") == hashlib.sha256(resume_payload).hexdigest(),
              "resumed download's end-to-end SHA-256 matches the staged file")
        check(not (CLIENT_INBOX / "resume.bin.part").exists(),
              "the resumed .part is renamed away after verification")

        # A stale/corrupt .part must trigger the server's 409 conflict, then
        # the client truncates and downloads the file from zero.
        restart_task = get_task(manager, port, tasks["download_restart"])
        check(restart_task["status"] == "COMPLETED",
              "file.download restart after a stale .part reached COMPLETED")
        restart_result = restart_task.get("result") or {}
        check(restart_result.get("verified") is True
              and restart_result.get("size") == len(restart_payload),
              "restarted download reports the full size and verified=true")
        restart_inbox = CLIENT_INBOX / "restart.bin"
        check(restart_inbox.is_file()
              and restart_inbox.read_bytes() == restart_payload,
              "a stale .part is discarded and the restarted download is byte-identical")

        # v1.4.0 fs.pull: the device uploads share\pull-me.txt in chunks; the
        # daemon verifies and publishes it under <data_dir>/pulls/.
        pull_task = get_task(manager, port, tasks["fs_pull"])
        check(pull_task["status"] == "COMPLETED", "fs.pull reached COMPLETED")
        pull_result = pull_task.get("result") or {}
        check(pull_result.get("path") == "share/pull-me.txt"
              and pull_result.get("size") == len(pull_payload),
              "fs.pull result reports the sandbox path and exact byte count")
        check(pull_result.get("sha256") == hashlib.sha256(pull_payload).hexdigest()
              and pull_result.get("crc32") == f"{zlib.crc32(pull_payload) & 0xFFFFFFFF:08x}",
              "fs.pull result carries the whole-file SHA-256 and CRC32")
        pulled_path = (root / "pulls" / device_id
                       / f"{tasks['fs_pull']}_pull-me.txt")
        check(pulled_path.is_file() and pulled_path.read_bytes() == pull_payload,
              "fs.pull lands byte-identically in the daemon pulls directory")
        check(not pulled_path.with_name(pulled_path.name + ".part").exists(),
              "fs.pull .part is atomically renamed after SHA-256/CRC32 verification")

        # v1.4.0 Milestone 2: the shared screen.capture capability executes
        # through the same controlled upload channel (the headless harness has
        # no window to minimise, but the GDI capture and BMP upload are real).
        capture_task = get_task(manager, port, tasks["screen_capture"])
        check(capture_task["status"] == "COMPLETED",
              "screen.capture task reached COMPLETED")
        capture_result = capture_task.get("result") or {}
        capture_path = Path(str(capture_result.get("path") or ""))
        check(capture_result.get("verified") is True
              and int(capture_result.get("width") or 0) > 0
              and int(capture_result.get("height") or 0) > 0
              and int(capture_result.get("bpp") or 0) in (8, 16, 24),
              "screen.capture reports verified BMP dimensions and bit depth")
        check(capture_path.is_file() and capture_path.read_bytes()[:2] == b"BM",
              "screen.capture lands a valid BMP in the daemon pulls directory")
        check(str(capture_path).startswith(str((root / "pulls" / device_id).resolve())),
              "the captured BMP stays inside pulls/<device_id>/")
        check(int(capture_result.get("size") or 0) == capture_path.stat().st_size,
              "screen.capture result size matches the uploaded BMP bytes")

        proc_task = get_task(manager, port, tasks["proc_list"])
        check(proc_task["status"] == "COMPLETED", "proc.list reached COMPLETED")
        proc_result = proc_task.get("result") or {}
        check(isinstance(proc_result.get("count"), int) and proc_result["count"] > 0,
              "proc.list reports a positive process count")
        check(isinstance(proc_result.get("processes"), list) and proc_result["processes"],
              "proc.list returns process rows")
        check(all("name" in row and "pid" in row and "title" in row
                  for row in proc_result["processes"][:5]),
              "proc.list rows carry name, pid and main window title")
        check(int(proc_result.get("bytes") or 0) <= 4096,
              "proc.list output is capped at 4 KB")

        diag_task = get_task(manager, port, tasks["diag_logs"])
        check(diag_task["status"] == "COMPLETED", "diag.logs reached COMPLETED")
        diag_result = diag_task.get("result") or {}
        check(isinstance(diag_result.get("events"), list),
              "diag.logs returns an events list")
        check(isinstance(diag_result.get("network"), str) and diag_result["network"].strip(),
              "diag.logs includes local network configuration")
        check(int(diag_result.get("bytes") or 0) <= 6400,
              "diag.logs output is capped at 6 KB")

        push_task = get_task(manager, port, tasks.get("fs_push", "")) if "fs_push" in tasks else None
        check(push_task is None, "no fs.push task exists for a non-negotiated capability")

        dedup_task = get_task(manager, port, tasks["dedup"])
        check(dedup_task["status"] == "COMPLETED", "idempotent task completed exactly once")
        check(dedup_task.get("delivery_count") == 1,
              f"the deduplicated task was delivered exactly once ({dedup_task.get('delivery_count')})")

        # ---- run 2: persisted token + offline queue + cancel path --------
        section("persisted token, offline queue and the cancel path")
        check(CLIENT_CONFIG.is_file(), "client persisted its configuration next to the binary")
        config_text = CLIENT_CONFIG.read_text(encoding="latin-1")
        check("token=" in config_text and device_id in config_text,
              "configuration stores the device id and token")

        offline_task = enqueue(manager, port, device_id, "sys.info", {})
        manager.ipc_request("POST", f"/ipc/tasks/{offline_task['task_id']}/cancel",
                            payload={}, timeout=10, port=port)
        cancelled = get_task(manager, port, offline_task["task_id"])
        check(cancelled["status"] == "CANCEL_REQUESTED",
              "queued task moved to CANCEL_REQUESTED while the client was offline")

        run2 = ClientRun([
            "--host", "127.0.0.1", "--port", str(port), "--udp-port", str(udp_port),
            "--duration", "8", "--name", "WIN98-CLIENT", "--os", "Windows 98",
        ], timeout=30)
        runs.append(run2)
        register2 = run2.wait_for_line("TESTREGISTER", timeout=20)
        check(register2 is not None and "ok=1" in register2,
              "client re-registers with the persisted token (no re-pairing)")
        check(find_test_line(run2.lines, "PAIR") is None, "no pairing was attempted on the second run")
        exit_code2 = run2.wait(timeout=25)
        check(exit_code2 == 0, "second run exits cleanly")
        cancelled = get_task(manager, port, offline_task["task_id"])
        check(cancelled["status"] == "CANCELLED", "client honoured CANCEL_REQUESTED and reported CANCELLED")
        check(cancelled.get("error") is not None, "cancelled task keeps a reason")

        # ---- run 3: UDP auto discovery ----------------------------------
        section("UDP DISCOVER_DSH98_HOST auto discovery")
        run3 = ClientRun([
            "--discover", "--udp-port", str(udp_port), "--duration", "8",
            "--name", "WIN98-CLIENT", "--os", "Windows 98",
        ], timeout=30)
        runs.append(run3)
        discover_line = run3.wait_for_line("TESTDISCOVER", timeout=20)
        check(discover_line is not None and "ok=1" in discover_line,
              "client discovered the daemon via UDP broadcast")
        discover_info = parse_test_line(discover_line or "")
        check(discover_info.get("port") == str(port),
              "discovery response carried the daemon HTTP port")
        target3_line = run3.wait_for_line("TESTTARGET", timeout=20)
        check(target3_line is not None and "ok=1" in target3_line,
              "client resolved a usable host address from discovery")
        target3 = parse_test_line(target3_line or "")
        check(target3.get("host", "") != "" and target3.get("port") == str(port),
              "discovered target points at the daemon host and port")
        exit_code3 = run3.wait(timeout=25)
        if exit_code3 != 0:
            # A broadcast can be answered from a virtual/VPN adapter that is
            # momentarily unreachable; retry once before failing the check.
            run3 = ClientRun([
                "--discover", "--udp-port", str(udp_port), "--duration", "8",
                "--name", "WIN98-CLIENT", "--os", "Windows 98",
            ], timeout=30)
            runs.append(run3)
            run3.wait_for_line("TESTDISCOVER", timeout=20)
            run3.wait_for_line("TESTTARGET", timeout=20)
            exit_code3 = run3.wait(timeout=25)
        check(exit_code3 == 0, "discovery run exits cleanly")

        # ---- device revocation must force re-pairing --------------------
        section("revocation handling")
        manager.ipc_request("POST", f"/ipc/devices/{device_id}/revoke", payload={},
                            timeout=10, port=port)
        run4 = ClientRun([
            "--host", "127.0.0.1", "--port", str(port), "--duration", "6",
            "--name", "WIN98-CLIENT", "--os", "Windows 98",
        ], timeout=25)
        runs.append(run4)
        register4 = run4.wait_for_line("TESTREGISTER", timeout=20)
        check(register4 is not None and "ok=0" in register4,
              "revoked device is rejected by /register")
        exit_code4 = run4.wait(timeout=20)
        check(exit_code4 != 0, "client reports failure after revocation")
        config_text = CLIENT_CONFIG.read_text(encoding="latin-1")
        check(f"device_id={device_id}" in config_text,
              "config file keeps the pairing record (operator can re-pair)")
    finally:
        for run in runs:
            run.stop()
        try:
            manager.stop()
        except Exception:
            pass
        time.sleep(0.6)
        cleanup_client_artifacts()
        shutil.rmtree(root, ignore_errors=True)


def test_gui_download_gate2() -> None:
    section("v1.4.0 M2 Gate 2: real Win32 GUI file.download small + resume")
    root = Path(tempfile.mkdtemp(prefix="dsh98-gui-download-"))
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "0.2"],
        start_timeout=25,
    )
    gui_config = REPO / "client" / "dsh98_client.ini"
    config_backup = gui_config.read_bytes() if gui_config.exists() else None
    gui_process: Optional[subprocess.Popen[bytes]] = None
    names = ("gate2_gui_small.bin", "gate2_gui_resume.bin")
    try:
        status = manager.ensure_running()
        port = status.http_port or 0
        udp_port = status.udp_port or 0
        pairing_code = issue_code(manager, port)
        pair_code, paired = http_post_gbk(
            port, "/pair",
            {"code": pairing_code, "name": "WIN98-GUI-DOWNLOAD", "os": "Windows 98",
             "proto": 1, "caps": []},
        )
        check(pair_code == 200 and paired.get("ok") is True,
              "GUI download test device pairs with the daemon")
        token = str(paired["device_token"])
        device_id = str(paired["device"]["device_id"])
        gui_config.write_text(
            "version=1\r\n"
            "host=127.0.0.1\r\n"
            f"port={port}\r\n"
            f"udp_port={udp_port}\r\n"
            "device_name=WIN98-GUI-DOWNLOAD\r\n"
            "os_name=Windows 98\r\n"
            f"device_id={device_id}\r\n"
            f"token={token}\r\n"
            "hide_sensitive=0\r\n",
            encoding="latin-1",
        )
        GUI_INBOX.mkdir(parents=True, exist_ok=True)
        for name in names:
            (GUI_INBOX / name).unlink(missing_ok=True)
            (GUI_INBOX / f"{name}.part").unlink(missing_ok=True)

        gui_process = subprocess.Popen(
            [str(EXE)],
            cwd=str(REPO),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        window = find_client_window(gui_process.pid, "DSH-98 Bridge", timeout=20)
        check(window is not None, "real Win32 GUI window starts for file.download")
        log_edit = gui_child_control(window or 0, 1016)
        check(log_edit is not None, "the GUI exposes its 运行日志 EDIT control")
        check(wait_until(
            lambda: any(d.get("device_id") == device_id
                        and "file.download" in (d.get("caps") or [])
                        and len(d.get("caps") or []) == 10
                        for d in list_devices(manager, port)),
            timeout=30, interval=0.25),
            "the GUI worker registers with file.download and all 10 capabilities")

        # Exact field reproduction: a 34-byte fresh download whose old GUI
        # path exited before the first body write.
        small = bytes((index * 3 + 7) & 0xFF for index in range(34))
        small_name = names[0]
        small_info = stage_share(manager, port, small_name, small)
        small_task = enqueue(manager, port, device_id, "file.download",
                             {"name": small_name, "path": f"inbox/{small_name}",
                              "sha256": small_info["sha256"],
                              "crc32": small_info["crc32"]})
        check(wait_until(
            lambda: get_task(manager, port, small_task["task_id"])["status"] == "COMPLETED",
            timeout=90, interval=0.3),
            "GUI file.download of a 34-byte file reaches COMPLETED")
        small_task_now = get_task(manager, port, small_task["task_id"])
        small_result = small_task_now.get("result") or {}
        small_target = GUI_INBOX / small_name
        check(small_result.get("verified") is True
              and small_result.get("size") == len(small),
              "the small GUI download reports exact size and verified=true")
        check(small_target.is_file() and small_target.read_bytes() == small,
              "the 34-byte file lands in the GUI client inbox byte-identically")
        check(not (GUI_INBOX / f"{small_name}.part").exists(),
              "the small download removes its .part after the atomic rename")
        check(gui_process.poll() is None,
              "the XP-reported crash path leaves the GUI process alive")

        # Resume path: a multi-chunk file with a 300000-byte .part prefix.
        # The first response must be 206 and the finished file must match.
        resume_source = bytes((index * 17 + 5) & 0xFF for index in range(600000))
        resume_name = names[1]
        resume_info = stage_share(manager, port, resume_name, resume_source)
        resume_part = GUI_INBOX / f"{resume_name}.part"
        resume_target = GUI_INBOX / resume_name
        resume_target.unlink(missing_ok=True)
        resume_part.write_bytes(resume_source[:300000])
        resume_task = enqueue(manager, port, device_id, "file.download",
                              {"name": resume_name, "path": f"inbox/{resume_name}",
                               "sha256": resume_info["sha256"],
                               "crc32": resume_info["crc32"]})
        check(wait_until(
            lambda: get_task(manager, port, resume_task["task_id"])["status"] == "COMPLETED",
            timeout=90, interval=0.3),
            "GUI file.download with a 300000-byte .part reaches COMPLETED")
        resume_now = get_task(manager, port, resume_task["task_id"])
        resume_result = resume_now.get("result") or {}
        check(resume_result.get("verified") is True
              and resume_result.get("size") == len(resume_source),
              "the resumed GUI download reports the full size and verified=true")
        check(resume_target.is_file()
              and resume_target.read_bytes() == resume_source,
              "the resumed GUI download is byte-identical to the staged source")
        check(not resume_part.exists(),
              "the resumed download removes .part after the atomic rename")
        check(gui_process.poll() is None,
              "the GUI process survives the resumed multi-chunk download")
        check(wait_until(
            lambda: "续传已确认" in gui_control_text(log_edit or 0, 200000),
            timeout=30, interval=0.25),
            "the GUI log shows the server-confirmed resume path")

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_size_t, ctypes.c_size_t]
        user32.PostMessageW(ctypes.c_void_p(window or 0), 0x0010, 0, 0)  # WM_CLOSE
        check(gui_process.wait(timeout=25) == 0,
              "the GUI download client closes cleanly (worker thread joined)")
    finally:
        if gui_process is not None and gui_process.poll() is None:
            gui_process.kill()
            try:
                gui_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if config_backup is not None:
            gui_config.write_bytes(config_backup)
        else:
            gui_config.unlink(missing_ok=True)
        for name in names:
            for candidate in (name, f"{name}.part"):
                try:
                    (GUI_INBOX / candidate).unlink(missing_ok=True)
                except OSError:
                    pass
        try:
            manager.stop()
        except Exception:
            pass
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


def test_toolbox_gui() -> None:
    section("v1.4.0 Milestone 2: toolbox button, numbered pipelines, screenshots")
    root = Path(tempfile.mkdtemp(prefix="dsh98-toolbox-"))
    manager = DaemonManager(
        root, http_port=0, udp_port=0,
        daemon_args=["--chat-backend", "echo", "--redeliver-after", "0.2"],
        start_timeout=25,
    )
    gui_config = REPO / "client" / "dsh98_client.ini"
    config_backup = gui_config.read_bytes() if gui_config.exists() else None
    gui_outbox = REPO / "client" / "outbox"
    inbox_before = ({p.name for p in GUI_INBOX.iterdir() if p.is_file()}
                    if GUI_INBOX.exists() else set())
    outbox_existed = gui_outbox.exists()
    created_outbox: list[Path] = []
    created_outbox_dirs: list[Path] = []
    gui_process: Optional[subprocess.Popen[bytes]] = None
    try:
        status = manager.ensure_running()
        port = status.http_port or 0
        udp_port = status.udp_port or 0
        pairing_code = issue_code(manager, port)
        pair_code, paired = http_post_gbk(
            port, "/pair",
            {"code": pairing_code, "name": "WIN98-TOOLBOX", "os": "Windows 98",
             "proto": 1, "caps": []},
        )
        check(pair_code == 200 and paired.get("ok") is True,
              "toolbox test device pairs with the daemon")
        token = str(paired["device_token"])
        device_id = str(paired["device"]["device_id"])
        gui_config.write_text(
            "version=1\r\n"
            "host=127.0.0.1\r\n"
            f"port={port}\r\n"
            f"udp_port={udp_port}\r\n"
            "device_name=WIN98-TOOLBOX\r\n"
            "os_name=Windows 98\r\n"
            f"device_id={device_id}\r\n"
            f"token={token}\r\n"
            "hide_sensitive=0\r\n",
            encoding="latin-1",
        )
        gui_outbox.mkdir(parents=True, exist_ok=True)
        outbox_a = gui_outbox / "toolbox_a.txt"
        outbox_a.write_bytes(b"TOOLBOX-OUTBOX-A\n")
        created_outbox.append(outbox_a)
        outbox_sub = gui_outbox / "toolbox_sub"
        outbox_sub.mkdir(exist_ok=True)
        created_outbox_dirs.append(outbox_sub)
        outbox_b = outbox_sub / "toolbox_b.txt"
        outbox_b.write_bytes(b"TOOLBOX-OUTBOX-B\n")
        created_outbox.append(outbox_b)
        for extra_index in range(1, 17):
            extra_file = gui_outbox / f"toolbox_extra_{extra_index:02d}.txt"
            extra_file.write_text(f"TOOLBOX-EXTRA-{extra_index}\n", encoding="ascii")
            created_outbox.append(extra_file)

        gui_process = subprocess.Popen(
            [str(EXE)],
            cwd=str(REPO),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        window = find_client_window(gui_process.pid, "DSH-98 Bridge", timeout=20)
        check(window is not None, "toolbox GUI window starts")
        log_edit = gui_child_control(window or 0, 1016)
        chat_edit = gui_child_control(window or 0, 1017)
        send_button = gui_child_control(window or 0, 1018)
        status_label = gui_child_control(window or 0, 1012)
        toolbox_button = gui_child_control(window or 0, 1023)
        hide_box = gui_child_control(window or 0, 1022)
        check(toolbox_button is not None and gui_control_text(toolbox_button) == "工具箱",
              "the main window exposes the native 工具箱 button (id 1023)")
        check(log_edit is not None and chat_edit is not None and send_button is not None
              and status_label is not None,
              "the toolbox test finds the log, input, send and status controls")

        def log_text() -> str:
            return gui_control_text(log_edit or 0, 200000)

        def chat_count() -> int:
            try:
                text = (root / "daemon.log").read_text(encoding="utf-8", errors="replace")
            except OSError:
                return 0
            return sum(1 for line in text.splitlines() if " POST /chat" in line)

        def active_messages() -> list[dict[str, Any]]:
            try:
                payload = daemon_ipc(
                    manager, port, "GET", f"/ipc/sessions?device_id={device_id}")
                active = next((row for row in payload.get("sessions", [])
                               if row.get("is_active")), None)
                if active is None:
                    return []
                detail = daemon_ipc(
                    manager, port, "GET", f"/ipc/sessions/{active['session_id']}")
                return list((detail.get("session") or {}).get("messages", []))
            except Exception:
                return []

        def last_user_text() -> str:
            users = [str(item.get("text", "")) for item in active_messages()
                     if item.get("role") == "user"]
            return users[-1] if users else ""

        def last_assistant_text() -> str:
            replies = [str(item.get("text", "")) for item in active_messages()
                       if item.get("role") == "assistant"]
            return replies[-1] if replies else ""

        pulls_dir = root / "pulls" / device_id

        def pull_files() -> list[Path]:
            if not pulls_dir.exists():
                return []
            return [p for p in pulls_dir.iterdir() if p.is_file()]

        def has_pull_bytes(data: bytes) -> bool:
            return any(p.stat().st_size == len(data) and p.read_bytes() == data
                       for p in pull_files())

        def enable_toolbox() -> None:
            gui_click(window or 0, 1023)
            wait_until(lambda: "工具箱模式" in gui_control_text(status_label or 0, 512),
                       timeout=5, interval=0.1)

        def send_choice(choice: str) -> None:
            gui_set_control_text(chat_edit or 0, choice)
            gui_click(window or 0, 1018)

        def bmp_summary(data: bytes) -> Optional[dict[str, int]]:
            if len(data) < 54 or data[:2] != b"BM":
                return None
            declared_size = struct.unpack_from("<I", data, 2)[0]
            pixel_offset = struct.unpack_from("<I", data, 10)[0]
            dib_size = struct.unpack_from("<I", data, 14)[0]
            width, height = struct.unpack_from("<ii", data, 18)
            bpp = struct.unpack_from("<H", data, 28)[0]
            pixels = data[pixel_offset:]
            if declared_size != len(data) or dib_size != 40 or width <= 0 or height <= 0:
                return None
            if bpp not in (8, 16, 24) or not pixels or all(value == 0 for value in pixels):
                return None
            return {"width": width, "height": height, "bpp": bpp,
                    "pixel_offset": pixel_offset, "bytes": len(data)}

        check(wait_until(
            lambda: any(d.get("device_id") == device_id and "screen.capture" in (d.get("caps") or [])
                        and len(d.get("caps") or []) == 10 for d in list_devices(manager, port)),
            timeout=25, interval=0.25),
            "GUI registers with 10 capabilities including screen.capture")

        # ---- button alone: menu only, no network -------------------------
        before_chat = chat_count()
        gui_click(window or 0, 1023)
        check(wait_until(lambda: "[0] 取消工具箱模式" in log_text(),
                         timeout=10, interval=0.2),
              "clicking 工具箱 prints the numbered local menu")
        check("工具箱模式" in gui_control_text(status_label or 0, 512),
              "clicking 工具箱 updates the status bar to toolbox mode")
        time.sleep(1.0)
        check(chat_count() == before_chat,
              "clicking 工具箱 sends no /chat request")

        # ---- [1]..[4]: local collection then /chat -----------------------
        expected_keywords = {
            1: "驱动程序检查",
            2: "蓝屏",
            3: "空间清理",
            4: "sys.info",
        }
        toolbox_prompts: dict[int, str] = {}
        for choice, keyword in expected_keywords.items():
            enable_toolbox()
            before = chat_count()
            send_choice(str(choice))
            check(wait_until(lambda: chat_count() > before, timeout=30, interval=0.25),
                  f"toolbox [{choice}] triggers a /chat analysis request")
            check(wait_until(lambda: keyword in last_user_text(),
                             timeout=30, interval=0.2),
                  f"toolbox [{choice}] collected local read-only data into the prompt")
            check(wait_until(lambda: last_assistant_text().startswith("ECHO:"),
                             timeout=20, interval=0.2),
                  f"toolbox [{choice}] completes the model turn")
            toolbox_prompts[choice] = last_user_text()
        pnp_prompt = toolbox_prompts.get(1, "")
        pnp_problem_values = [int(value)
                              for value in re.findall(r"problem=(\d+)", pnp_prompt)]
        check(all(value != 0 for value in pnp_problem_values),
              "toolbox [1] never reports a problem=0 device as anomalous (no Code 0)")
        pnp_match = re.search(r"异常 PnP 设备数量: (\d+)", pnp_prompt)
        check(pnp_match is None or int(pnp_match.group(1)) == len(pnp_problem_values),
              "toolbox [1] anomaly count equals the reported non-zero Problem devices")

        # ---- [5]: outbox upload only ------------------------------------
        enable_toolbox()
        before = chat_count()
        before_no_model = log_text().count("未调用大模型")
        send_choice("5")
        check(wait_until(
            lambda: has_pull_bytes(b"TOOLBOX-OUTBOX-A\n")
            and has_pull_bytes(b"TOOLBOX-OUTBOX-B\n"),
            timeout=30, interval=0.25),
            "toolbox [5] uploads multiple outbox files including a subfolder")
        check(wait_until(
            lambda: log_text().count("未调用大模型") > before_no_model,
            timeout=15, interval=0.25),
            "toolbox [5] completes with the no-model notice")
        time.sleep(1.0)
        check(chat_count() == before, "toolbox [5] performs upload only (no /chat)")
        check("已上传但未附带到本次分析" not in log_text(),
              "toolbox [5] never prints the attachment-limit analysis notice")

        # ---- [6]: outbox upload then /chat -------------------------------
        enable_toolbox()
        before = chat_count()
        before_limit_notice = log_text().count("已上传但未附带到本次分析")
        send_choice("6")
        check(wait_until(lambda: chat_count() > before, timeout=30, interval=0.25),
              "toolbox [6] calls /chat after the files are uploaded")
        check(wait_until(
            lambda: "toolbox_a.txt" in last_user_text()
            and "宿主机保存路径" in last_user_text(),
            timeout=30, interval=0.2),
            "toolbox [6] sends host pulls paths and the file listing to /chat")
        check(wait_until(
            lambda: "本次分析仅附带前 16 个附件" in last_user_text()
            and "其余 2 个未附带" in last_user_text(),
            timeout=10, interval=0.2),
            "toolbox [6] caps attachments at 16 and explicitly notes the skipped files")
        check(wait_until(lambda: last_assistant_text().startswith("ECHO:"),
                         timeout=20, interval=0.2),
              "toolbox [6] completes the model reply")
        check(wait_until(
            lambda: log_text().count("已上传但未附带到本次分析") > before_limit_notice,
            timeout=15, interval=0.25),
            "toolbox [6] alone prints the attachment-limit analysis notice")

        # ---- [7]: screenshot only, with real minimize/capture/restore ----
        enable_toolbox()
        before = chat_count()
        before_no_model = log_text().count("未调用大模型")
        before_bmps = {p.name for p in GUI_INBOX.glob("shot_*.bmp")} if GUI_INBOX.exists() else set()
        send_choice("7")
        saw_iconic = False
        shot7: Optional[Path] = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if gui_is_iconic(window or 0):
                saw_iconic = True
            candidates = [p for p in GUI_INBOX.glob("shot_*.bmp")
                          if p.name not in before_bmps]
            if candidates and not gui_is_iconic(window or 0):
                shot7 = candidates[-1]
                break
            time.sleep(0.02)
        check(saw_iconic,
              "toolbox [7] minimizes the client window before the full-screen capture")
        check(shot7 is not None and shot7.is_file(),
              "toolbox [7] writes inbox\\shot_YYYYMMDD_HHMMSS.bmp")
        check(wait_until(lambda: gui_is_visible(window or 0)
                         and not gui_is_iconic(window or 0),
                         timeout=10, interval=0.1),
              "toolbox [7] restores and keeps the client window visible")
        shot7_bytes = shot7.read_bytes() if shot7 else b""
        info7 = bmp_summary(shot7_bytes)
        check(info7 is not None,
              "toolbox [7] produces a valid BMP header with non-zero dimensions and pixels")
        check(wait_until(lambda: has_pull_bytes(shot7_bytes), timeout=30, interval=0.25),
              "toolbox [7] uploads the BMP through the chunk channel to pulls/")
        check(wait_until(
            lambda: log_text().count("未调用大模型") > before_no_model,
            timeout=15, interval=0.25),
            "toolbox [7] completes with the no-model notice")
        time.sleep(1.0)
        check(chat_count() == before, "toolbox [7] performs upload only (no /chat)")

        # ---- [8]: screenshot upload then /chat ---------------------------
        enable_toolbox()
        before = chat_count()
        before_bmps = {p.name for p in GUI_INBOX.glob("shot_*.bmp")} if GUI_INBOX.exists() else set()
        send_choice("8")
        saw_iconic = False
        shot8: Optional[Path] = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if gui_is_iconic(window or 0):
                saw_iconic = True
            candidates = [p for p in GUI_INBOX.glob("shot_*.bmp")
                          if p.name not in before_bmps]
            if candidates and not gui_is_iconic(window or 0):
                shot8 = candidates[-1]
                break
            time.sleep(0.02)
        check(saw_iconic and shot8 is not None,
              "toolbox [8] minimizes, captures a second BMP, and restores the window")
        shot8_bytes = shot8.read_bytes() if shot8 else b""
        check(bmp_summary(shot8_bytes) is not None
              and wait_until(lambda: has_pull_bytes(shot8_bytes),
                             timeout=30, interval=0.25),
              "toolbox [8] produces and uploads a valid second BMP")
        check(wait_until(lambda: chat_count() > before, timeout=30, interval=0.25),
              "toolbox [8] calls /chat after the screenshot upload")
        check(wait_until(
            lambda: "截图并分析" in last_user_text() and "shot_" in last_user_text(),
            timeout=30, interval=0.2),
            "toolbox [8] sends the screenshot path and analysis context to /chat")
        check(wait_until(lambda: last_assistant_text().startswith("ECHO:"),
                         timeout=20, interval=0.2),
              "toolbox [8] completes the screenshot analysis reply")

        # ---- 0 cancels, other text falls back to normal chat -------------
        before = chat_count()
        enable_toolbox()
        send_choice("0")
        check(wait_until(lambda: "已取消工具箱模式" in log_text(),
                         timeout=10, interval=0.2),
              "toolbox input 0 cancels the toolbox mode")
        time.sleep(0.8)
        check(chat_count() == before, "toolbox input 0 sends no /chat request")
        enable_toolbox()
        before = chat_count()
        send_choice("hello toolbox")
        check(wait_until(lambda: chat_count() > before, timeout=20, interval=0.25),
              "non-numeric input in toolbox mode falls back to normal chat")
        check(wait_until(lambda: "ECHO: hello toolbox" in log_text(),
                         timeout=30, interval=0.25),
              "non-numeric fallback is delivered as a normal chat message")
        check("已退出工具箱模式" in log_text(),
              "toolbox mode auto-resets on non-numeric input")

        # ---- redaction applies to toolbox host paths ---------------------
        if hide_box is not None:
            gui_checkbox_click(hide_box)
            check(wait_until(lambda: gui_checkbox_state(hide_box or 0) == 1,
                             timeout=10, interval=0.2),
                  "hiding sensitive information can be enabled after toolbox use")
            check(wait_until(lambda: "C:\\Users\\***" in log_text(),
                             timeout=10, interval=0.2),
                  "hidden mode redacts the host pulls path shown in toolbox output")
            hidden_log = log_text()
            check(str(root) not in hidden_log,
                  "hidden mode removes the toolbox host pulls directory from the log")
            gui_checkbox_click(hide_box)
            wait_until(lambda: gui_checkbox_state(hide_box or 0) == 0,
                       timeout=10, interval=0.2)

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_size_t, ctypes.c_size_t]
        user32.PostMessageW(ctypes.c_void_p(window or 0), 0x0010, 0, 0)  # WM_CLOSE
        check(gui_process.wait(timeout=25) == 0,
              "toolbox GUI closes cleanly (worker thread joined)")
    finally:
        if gui_process is not None and gui_process.poll() is None:
            gui_process.kill()
            try:
                gui_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if config_backup is not None:
            gui_config.write_bytes(config_backup)
        else:
            gui_config.unlink(missing_ok=True)
        for created in created_outbox:
            try:
                created.unlink(missing_ok=True)
            except OSError:
                pass
        for created_dir in reversed(created_outbox_dirs):
            try:
                created_dir.rmdir()
            except OSError:
                pass
        if not outbox_existed:
            try:
                gui_outbox.rmdir()
            except OSError:
                pass
        if GUI_INBOX.exists():
            for leftover in GUI_INBOX.iterdir():
                if not leftover.is_file() or leftover.name in inbox_before:
                    continue
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
        try:
            manager.stop()
        except Exception:
            pass
        time.sleep(0.6)
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    global FAIL
    started = time.time()
    try:
        test_source_static()
        test_build()
        test_pe()
        test_mt_runtime()
        test_hash_vectors()
        test_v140_precision()
        test_path_dedupe()
        test_pnp_filter()
        test_gui_smoke()
        test_end_to_end()
        test_gui_download_gate2()
        test_toolbox_gui()
    except Exception:
        FAIL += 1
        print("\nFAILED in Phase 3 acceptance:")
        traceback.print_exc()
    elapsed = time.time() - started
    print("\n" + "=" * 64)
    print(f"Phase 3 Step 3.2 acceptance: {CHECK_COUNT} checks, {FAIL} failed in {elapsed:.1f}s")
    print("=" * 64)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
