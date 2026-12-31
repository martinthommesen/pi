"""Shared offline fixtures, isolation and process measurement for paired Pi benchmarks.

Every helper here is standard-library only and works on Linux, macOS and Windows.
The only network endpoint is the loopback HTTP fixture.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import http.server
import json
import os
import platform
import queue
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOOD = Path(__file__).resolve().parents[1]
DEFAULT_REFERENCE = ROOT / "packages" / "coding-agent" / "dist" / "bundle" / "cli.js"
DEFAULT_BLOOD = BLOOD / "bin" / ("pi.exe" if os.name == "nt" else "pi")
DEFAULT_REFERENCE_ROAM = ROOT / "apps" / "roam" / "dist" / "pi-roam.js"
DEFAULT_BLOOD_ROAM = BLOOD / "bin" / ("pi-roam.exe" if os.name == "nt" else "pi-roam")
DEFAULT_ENV_DAEMON = BLOOD / "bin" / ("pi-env.exe" if os.name == "nt" else "pi-env")
DEFAULT_CATALOG = BLOOD / "bin" / "pi-models.json"
CATALOG_PIN = ROOT / "nix" / "model-catalog.json"
PI_VERSION = json.loads((ROOT / "packages/coding-agent/package.json").read_text(encoding="utf-8"))["version"]
KEY = "bench-local-only-credential"
MCP_STDIO_FLAG = "--mcp-stdio"


def event(delta=None, finish=None, **fields):
    data = {"id": "bench", "model": "echo", "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **fields}
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


def answer(text: str) -> str:
    return (event({"role": "assistant"}) + event({"content": text[:2]}) + event({"content": text[2:]}) +
            event(finish="stop", usage={"prompt_tokens": 14, "completion_tokens": 7, "total_tokens": 21}) +
            "data: [DONE]\n\n")


def calls(*tools) -> str:
    data = event({"role": "assistant"})
    for i, (name, args) in enumerate(tools):
        fields = json.dumps(args, ensure_ascii=False)
        data += event({"tool_calls": [{"id": f"t{i}", "type": "function", "index": i,
                                       "function": {"name": name, "arguments": fields[:3]}}]})
        data += event({"tool_calls": [{"index": i, "function": {"arguments": fields[3:]}}]})
    return data + event(finish="tool_calls") + "data: [DONE]\n\n"


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = None
        with self.server.lock:
            self.server.requests.append({
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": parsed,
            })
            if self.server.replies:
                reply = self.server.replies.popleft()
            else:
                reply = self.server.default_reply
        if callable(reply):
            reply = reply(self)
        if reply is None:
            return
        if isinstance(reply, tuple):
            status, payload = reply
            content_type = "application/json" if payload.startswith("{") else "text/event-stream"
        else:
            status, payload, content_type = 200, reply, "text/event-stream"
        data = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            for i in range(0, len(data), 61):
                self.wfile.write(data[i:i + 61])
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


@contextlib.contextmanager
def fixture():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    server.daemon_threads = True
    server.requests = []
    server.replies = deque()
    server.default_reply = answer("ok")
    server.lock = threading.Lock()
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def reset_fixture(server, replies=(), default=None):
    with server.lock:
        server.requests.clear()
        server.replies = deque(replies)
        server.default_reply = default if default is not None else answer("ok")


def configure(root: Path, server, extra_settings=None):
    agent = root / "agent"
    work = root / "work"
    agent.mkdir()
    work.mkdir()
    url = f"http://127.0.0.1:{server.server_port}/v1"
    (agent / "models.json").write_text(json.dumps({"providers": {"fixture": {
        "api": "openai-completions", "baseUrl": url, "apiKey": KEY,
        "models": [{"id": "echo", "input": ["text"]}],
    }}}), encoding="utf-8")
    settings = {"defaultProvider": "fixture", "defaultModel": "echo", "retry": {"maxRetries": 0}}
    if extra_settings:
        settings.update(extra_settings)
    (agent / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    return agent, work


def clean_env(root: Path, node_compile_cache: Path | None = None, extra=None):
    home = root / "home"
    tmp = root / "tmp"
    xdg = root / "xdg"
    dirs = [home, tmp, xdg / "config", xdg / "data", xdg / "state", xdg / "cache",
            root / "localappdata", root / "appdata"]
    for path in dirs:
        path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        system_root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or ""
        path = os.pathsep.join(part for part in (
            os.path.join(system_root, "System32") if system_root else "",
            system_root,
        ) if part)
    else:
        path = "/usr/bin:/bin"
    env = {
        "PATH": path,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "TMPDIR": str(tmp),
        "TMP": str(tmp),
        "TEMP": str(tmp),
        "XDG_CONFIG_HOME": str(xdg / "config"),
        "XDG_DATA_HOME": str(xdg / "data"),
        "XDG_STATE_HOME": str(xdg / "state"),
        "XDG_CACHE_HOME": str(xdg / "cache"),
        "LOCALAPPDATA": str(root / "localappdata"),
        "APPDATA": str(root / "appdata"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "NO_PROXY": "127.0.0.1,localhost,::1",
        "no_proxy": "127.0.0.1,localhost,::1",
        # Explicit even though every CLI is passed --offline: reference tools must never download.
        "PI_OFFLINE": "1",
    }
    for name in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "OS"):
        if name in os.environ:
            env[name] = os.environ[name]
    if node_compile_cache is not None:
        node_compile_cache.mkdir(exist_ok=True)
        env["NODE_COMPILE_CACHE"] = str(node_compile_cache)
    if extra:
        env.update(extra)
    return env


def command_for(path: Path, node: str):
    if path.suffix in (".js", ".mjs", ".cjs"):
        return [node, str(path)]
    return [str(path)]


def verify_pinned_catalog(catalog: Path = DEFAULT_CATALOG, pin: Path = CATALOG_PIN):
    revision = json.loads(pin.read_text(encoding="utf-8"))["revision"]
    if not re.fullmatch(r"sha256-[0-9a-f]{64}", revision):
        raise RuntimeError(f"Malformed catalog revision in {pin}")
    if not catalog.is_file():
        raise RuntimeError(
            f"Pinned model catalog not found: {catalog}. Run `python3 blood/scripts/catalog.py` "
            "and hydrate the reference with `node packages/ai/scripts/hydrate-model-catalog.ts blood/bin/pi-models.json`."
        )
    digest = "sha256-" + hashlib.sha256(catalog.read_bytes()).hexdigest()
    if digest != revision:
        raise RuntimeError(f"Model catalog {catalog} does not match the repository pin {revision}")


def verify_reference_catalog(node: str, catalog: Path = DEFAULT_CATALOG):
    """Validate the reference provider data against hydration from the pinned catalog, without writing it."""
    script = BLOOD / "scripts" / "verify_catalog.mjs"
    result = subprocess.run([node, str(script), str(catalog)], cwd=str(ROOT), capture_output=True,
                            text=True, timeout=120)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-1500:]
        raise RuntimeError(
            "Reference model data does not match the pinned catalog hydration. "
            "Run `node packages/ai/scripts/hydrate-model-catalog.ts blood/bin/pi-models.json`. "
            f"({detail})"
        )


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    at = (len(ordered) - 1) * p
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def summarize(samples: list[float]) -> dict:
    return {
        "samples": samples,
        "median": statistics.median(samples),
        "mean": statistics.mean(samples),
        "min": min(samples),
        "max": max(samples),
        "p25": percentile(samples, 0.25),
        "p75": percentile(samples, 0.75),
        "stdev": statistics.stdev(samples) if len(samples) > 1 else 0.0,
    }


def machine(node: str) -> dict:
    cpu = platform.processor() or ""
    try:
        if sys.platform == "darwin":
            cpu = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        pass
    node_version = "unavailable"
    try:
        node_version = subprocess.check_output([node, "--version"], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu or platform.machine(),
        "cpu_count": os.cpu_count(),
        "python": sys.version.split()[0],
        "node": node_version,
    }


def load_average():
    try:
        return list(os.getloadavg())
    except (AttributeError, OSError):
        return None


def no_secret(*texts):
    for text in texts:
        if isinstance(text, bytes):
            text = text.decode("utf-8", "replace")
        if KEY in str(text):
            raise RuntimeError("credential leaked in output")


def strip_ansi(text: str) -> str:
    text = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b[()][0-9A-Za-z]", "", text)
    text = re.sub(r"\x1b[@-_]", "", text)
    return text


def parse_cpu_time(text: str) -> float:
    days = 0
    if "-" in text:
        day_text, text = text.split("-", 1)
        days = int(day_text)
    parts = text.split(":")
    if len(parts) == 2:
        seconds = float(parts[0]) * 60 + float(parts[1])
    elif len(parts) == 3:
        seconds = float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
    else:
        raise ValueError(f"Unrecognized CPU time {text!r}")
    return (days * 86400 + seconds) * 1000.0


_WINDOWS_API = None


def _windows_api():
    global _WINDOWS_API
    if os.name != "nt":
        return None
    if _WINDOWS_API is not None:
        return _WINDOWS_API or None
    try:
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
        except OSError:
            psapi = kernel32
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(FILETIME),
                                             ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME),
                                             ctypes.POINTER(FILETIME)]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                                               wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                     ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        _WINDOWS_API = {
            "wintypes": wintypes,
            "kernel32": kernel32,
            "FILETIME": FILETIME,
            "PROCESS_MEMORY_COUNTERS": PROCESS_MEMORY_COUNTERS,
            "PROCESSENTRY32W": PROCESSENTRY32W,
            "JOBOBJECT_EXTENDED_LIMIT_INFORMATION": JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            "GetProcessTimes": kernel32.GetProcessTimes,
            "GetProcessMemoryInfo": psapi.GetProcessMemoryInfo,
            "OpenProcess": kernel32.OpenProcess,
            "CloseHandle": kernel32.CloseHandle,
            "TerminateProcess": kernel32.TerminateProcess,
            "CreateToolhelp32Snapshot": kernel32.CreateToolhelp32Snapshot,
            "Process32FirstW": kernel32.Process32FirstW,
            "Process32NextW": kernel32.Process32NextW,
            "CreateJobObjectW": kernel32.CreateJobObjectW,
            "SetInformationJobObject": kernel32.SetInformationJobObject,
            "AssignProcessToJobObject": kernel32.AssignProcessToJobObject,
            "TerminateJobObject": kernel32.TerminateJobObject,
        }
    except Exception:
        _WINDOWS_API = {}
    return _WINDOWS_API or None


def _win_handle_value(value):
    if value is None:
        return None
    number = value.value if isinstance(value, ctypes.c_void_p) else value
    if hasattr(number, "value"):
        number = number.value
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None
    if number == 0:
        return None
    bits = 8 * ctypes.sizeof(ctypes.c_void_p)
    if number & ((1 << bits) - 1) == (1 << bits) - 1:
        return None
    return number


def _win_handle(value):
    number = _win_handle_value(value)
    if number is None:
        return None
    api = _windows_api()
    if api is None:
        return None
    return api["wintypes"].HANDLE(number)


def _windows_process_metrics(handle):
    """Return (cpu_ms, current_rss_bytes, peak_rss_bytes); each is None when unavailable."""
    api = _windows_api()
    h = _win_handle(handle)
    if api is None or h is None:
        return None, None, None
    creation = api["FILETIME"]()
    exit_time = api["FILETIME"]()
    kernel = api["FILETIME"]()
    user = api["FILETIME"]()
    cpu = None
    if api["GetProcessTimes"](h, ctypes.byref(creation), ctypes.byref(exit_time),
                              ctypes.byref(kernel), ctypes.byref(user)):
        total = 0
        for value in (kernel, user):
            total += ((value.dwHighDateTime << 32) | value.dwLowDateTime) / 10_000.0
        cpu = total
    counters = api["PROCESS_MEMORY_COUNTERS"]()
    counters.cb = ctypes.sizeof(counters)
    working_set = None
    peak = None
    if api["GetProcessMemoryInfo"](h, ctypes.byref(counters), counters.cb):
        working_set = int(counters.WorkingSetSize)
        peak = int(counters.PeakWorkingSetSize)
    return cpu, working_set, peak


def _windows_process_usage(handle):
    cpu, _, peak = _windows_process_metrics(handle)
    return cpu, peak


def _windows_open_process(pid: int, access: int = 0x0410):
    api = _windows_api()
    if api is None:
        return None
    handle = api["OpenProcess"](access, False, int(pid))
    h = _win_handle(handle)
    if h is None:
        return None
    return h, api["CloseHandle"]


def _windows_close_handle(api, handle):
    if api is not None and handle is not None:
        try:
            api["CloseHandle"](handle)
        except Exception:
            pass


def _windows_terminate_pid(pid: int):
    api = _windows_api()
    if api is None:
        return
    opened = _windows_open_process(pid, 0x0001)
    if opened is None:
        return
    handle, close = opened
    try:
        api["TerminateProcess"](handle, 1)
    finally:
        close(handle)


def _windows_attach_job(proc):
    api = _windows_api()
    if api is None:
        return None
    job = _win_handle(api["CreateJobObjectW"](None, None))
    if job is None:
        return None
    try:
        info = api["JOBOBJECT_EXTENDED_LIMIT_INFORMATION"]()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api["SetInformationJobObject"](job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            _windows_close_handle(api, job)
            return None
        process_handle = _win_handle(getattr(proc, "_handle", None))
        if process_handle is None or not api["AssignProcessToJobObject"](job, process_handle):
            _windows_close_handle(api, job)
            return None
        return {"handle": job, "api": api}
    except Exception:
        _windows_close_handle(api, job)
        return None


def _windows_close_job(proc, terminate: bool):
    guard = getattr(proc, "_bench_job", None)
    if guard is None:
        return
    api = guard["api"]
    handle = guard["handle"]
    try:
        if terminate:
            api["TerminateJobObject"](handle, 1)
        api["CloseHandle"](handle)
    finally:
        proc._bench_job = None


def _windows_tree_usage(root_pid: int):
    api = _windows_api()
    if api is None:
        return None
    snapshot = _win_handle(api["CreateToolhelp32Snapshot"](0x00000002, 0))
    if snapshot is None:
        return None
    rows = {}
    try:
        entry = api["PROCESSENTRY32W"]()
        entry.dwSize = ctypes.sizeof(entry)
        ok = api["Process32FirstW"](snapshot, ctypes.byref(entry))
        while ok:
            rows[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = api["Process32NextW"](snapshot, ctypes.byref(entry))
    finally:
        _windows_close_handle(api, snapshot)
    if root_pid not in rows:
        return None
    children = {}
    for pid, ppid in rows.items():
        children.setdefault(ppid, []).append(pid)
    descendants = set()
    stack = [root_pid]
    while stack:
        pid = stack.pop()
        if pid in rows and pid not in descendants:
            descendants.add(pid)
            stack.extend(children.get(pid, []))
    rss = None
    cpu = None
    for pid in descendants:
        opened = _windows_open_process(pid)
        if opened is None:
            continue
        handle, close = opened
        try:
            process_cpu, working_set, _ = _windows_process_metrics(handle)
        finally:
            close(handle)
        if process_cpu is not None:
            cpu = (cpu or 0.0) + process_cpu
        if working_set is not None:
            rss = (rss or 0) + working_set
    if rss is None and cpu is None:
        return None
    return rss, cpu


def process_tree_usage(root_pid: int):
    """Current resident bytes and cumulative CPU milliseconds of root_pid and descendants."""
    if os.name == "nt":
        return _windows_tree_usage(root_pid)
    try:
        output = subprocess.run(["ps", "-axo", "pid=,ppid=,rss=,time="], capture_output=True,
                                text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    rows = {}
    children = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            pid, ppid, rss = int(parts[0]), int(parts[1]), int(parts[2])
            cpu = parse_cpu_time(parts[3])
        except ValueError:
            continue
        rows[pid] = (rss, cpu)
        children.setdefault(ppid, []).append(pid)
    if root_pid not in rows:
        return None
    descendants = set()
    stack = [root_pid]
    while stack:
        pid = stack.pop()
        if pid in rows and pid not in descendants:
            descendants.add(pid)
            stack.extend(children.get(pid, []))
    rss_bytes = sum(rows[pid][0] for pid in descendants) * 1024
    cpu_ms = sum(rows[pid][1] for pid in descendants)
    return rss_bytes, cpu_ms


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        opened = _windows_open_process(pid)
        if opened is None:
            return False
        opened[1](opened[0])
        return True
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class ProcessSampler:
    """Sample the resident set and CPU time of a live process tree in the background."""

    def __init__(self, pid: int, interval: float = 0.05):
        self.pid = int(pid)
        self.interval = interval
        self.peak_rss_bytes = None
        self.max_cpu_ms = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._sample()
        self._thread.start()
        return self

    def _run(self):
        while not self._stop.wait(self.interval):
            self._sample()

    def _sample(self):
        value = process_tree_usage(self.pid)
        if value is None:
            return
        rss, cpu = value
        if rss is None and cpu is None:
            return
        with self._lock:
            if rss is not None:
                self.peak_rss_bytes = rss if self.peak_rss_bytes is None else max(self.peak_rss_bytes, rss)
            if cpu is not None:
                self.max_cpu_ms = cpu if self.max_cpu_ms is None else max(self.max_cpu_ms, cpu)

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)
        self._sample()


@dataclass
class Run:
    ms: float
    cpu_ms: float | None
    peak_rss_bytes: int | None
    returncode: int
    stdout: str
    stderr: str


def spawn_process(command, *, cwd: Path, env: dict, stdin=subprocess.DEVNULL,
                  stdout=None, stderr=None):
    """Start a process in its own POSIX session or a kill-on-close Windows job object."""
    options = {"cwd": str(cwd), "env": env, "stdin": stdin, "stdout": stdout, "stderr": stderr}
    if os.name != "nt":
        options["start_new_session"] = True
    proc = subprocess.Popen(command, **options)
    if os.name == "nt":
        job = _windows_attach_job(proc)
        if job is not None:
            proc._bench_job = job
    return proc


def terminate_pid_tree(pid: int):
    """Kill a process and its descendants by pid (used for processes not started by us, like PTY children)."""
    if os.name != "nt":
        try:
            os.killpg(int(pid), signal.SIGKILL)
        except OSError:
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass
        return
    system_root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or ""
    taskkill = os.path.join(system_root, "System32", "taskkill.exe") if system_root else "taskkill"
    try:
        subprocess.run([taskkill, "/PID", str(int(pid)), "/T", "/F"],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        _windows_terminate_pid(int(pid))


def terminate_process_tree(proc):
    """Forcefully kill a spawned process and its process group or Windows job."""
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        return
    if getattr(proc, "_bench_job", None) is not None:
        _windows_close_job(proc, terminate=True)
    else:
        terminate_pid_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass


def release_process_tree(proc):
    """Release the process group/job after the root process ended, killing leftover descendants."""
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    else:
        _windows_close_job(proc, terminate=False)


def kill_and_wait(proc, timeout: float = 5.0):
    terminate_process_tree(proc)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass
    finally:
        release_process_tree(proc)


def _wait4(proc, timeout: float):
    deadline = time.monotonic() + timeout
    while True:
        try:
            pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
        except ChildProcessError:
            raise RuntimeError("process disappeared before it could be measured") from None
        if pid != 0:
            proc.returncode = os.waitstatus_to_exitcode(status)
            return proc.returncode, usage, False
        if time.monotonic() >= deadline:
            terminate_process_tree(proc)
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            return proc.returncode, usage, True
        time.sleep(0.001)


def _usage_from_wait4(usage):
    cpu_ms = (usage.ru_utime + usage.ru_stime) * 1000.0
    rss = usage.ru_maxrss if sys.platform == "darwin" else usage.ru_maxrss * 1024
    return cpu_ms, int(rss)


def wait_process(proc: subprocess.Popen, timeout: float, label: str = "process"):
    """Wait for a process and return (returncode, cpu_ms, peak_rss_bytes, timed_out).

    cpu_ms and peak_rss_bytes are None when the platform could not measure them; a missing
    measurement is never reported as zero.
    """
    if os.name != "nt":
        returncode, usage, timed_out = _wait4(proc, timeout)
        cpu_ms, rss = _usage_from_wait4(usage)
        release_process_tree(proc)
    else:
        opened = _windows_open_process(proc.pid)
        timed_out = False
        try:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                terminate_process_tree(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
                timed_out = True
            returncode = proc.returncode
            handle = opened[0] if opened is not None else getattr(proc, "_handle", None)
            cpu_ms, rss = _windows_process_usage(handle) if handle is not None else (None, None)
        finally:
            if opened is not None:
                opened[1](opened[0])
            release_process_tree(proc)
    if timed_out:
        raise RuntimeError(f"{label} timed out after {timeout:g}s")
    return returncode, cpu_ms, rss, timed_out


def run_process(command, *, cwd: Path, env: dict, timeout: float, label: str = "process") -> Run:
    """Run a one-shot process with files for output and report wall, CPU and peak RSS."""
    started = time.perf_counter_ns()
    with tempfile.TemporaryDirectory(prefix="pi-bench-io-") as folder:
        out_path = Path(folder) / "stdout"
        err_path = Path(folder) / "stderr"
        with out_path.open("wb") as out, err_path.open("wb") as err:
            proc = spawn_process(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=out, stderr=err)
            returncode, cpu_ms, rss, _ = wait_process(proc, timeout, label)
        elapsed = (time.perf_counter_ns() - started) / 1_000_000.0
        stdout = out_path.read_text(encoding="utf-8", errors="replace")
        stderr = err_path.read_text(encoding="utf-8", errors="replace")
    return Run(elapsed, cpu_ms, rss, returncode, stdout, stderr)


def http_probe(port: int, path: str, timeout: float = 10.0):
    import socket

    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        request = (f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                   "Connection: close\r\n\r\n").encode("ascii")
        sock.sendall(request)
        data = bytearray()
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data.extend(chunk)
        head, _, rest = bytes(data).partition(b"\r\n\r\n")
        lines = head.decode("latin1").split("\r\n")
        if not lines or not lines[0].startswith("HTTP/"):
            raise RuntimeError(f"unexpected HTTP response from port {port}: {head[:200]!r}")
        status = int(lines[0].split()[1])
        body = rest
        try:
            while len(body) < 65536:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                body += chunk
        except OSError:
            pass
        return status, lines[0], body


# pi-env protocol v1 client, enough to run one program in a PTY on every platform.
ENV_REQUEST, ENV_RESULT, ENV_ERROR, ENV_EVENT, ENV_CANCEL, ENV_PING = 1, 2, 3, 4, 5, 6


class EnvDaemon:
    def __init__(self, command, *, env: dict, cwd: Path, timeout: float = 15.0):
        self.token = os.urandom(16).hex()
        self.proc = spawn_process([*command, "serve", "--token", self.token], cwd=cwd, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.stderr = []
        self.pty_pids = set()
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending = {}
        self._streams = {}
        self._closed = False
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_thread.start()
        self._reader_thread = threading.Thread(target=self._read, daemon=True)
        self._reader_thread.start()
        try:
            self.request("hello", {"protocol": 1}, timeout=timeout)
        except Exception:
            self.close()
            raise

    def _read_stderr(self):
        try:
            for raw in self.proc.stderr:
                self.stderr.append(raw.decode("utf-8", "replace"))
        except (OSError, ValueError):
            pass

    @staticmethod
    def _read_exact(stream, size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            chunk = stream.read(size - len(chunks))
            if not chunk:
                raise EOFError("pi-env daemon closed stdout")
            chunks.extend(chunk)
        return bytes(chunks)

    def _read(self):
        try:
            while True:
                line = bytearray()
                while not line.endswith(b"\n"):
                    chunk = self.proc.stdout.read(1)
                    if not chunk:
                        raise EOFError("pi-env daemon closed stdout before sync line")
                    line.extend(chunk)
                text = line.decode("utf-8", "replace").strip()
                if text.startswith("PI-ENV "):
                    if text.split(" ", 1)[1] != self.token:
                        raise RuntimeError("pi-env daemon sync token mismatch")
                    break
            while True:
                header = self._read_exact(self.proc.stdout, 4)
                length = int.from_bytes(header, "big")
                if length < 9 or length > 16 * 1024 * 1024:
                    raise RuntimeError(f"invalid pi-env frame length {length}")
                body = self._read_exact(self.proc.stdout, length)
                kind = body[0]
                request_id = int.from_bytes(body[1:5], "big")
                json_len = int.from_bytes(body[5:9], "big")
                obj = json.loads(body[9:9 + json_len].decode("utf-8")) if json_len else {}
                payload = body[9 + json_len:]
                with self._lock:
                    stream = self._streams.get(request_id)
                    pending = self._pending.get(request_id)
                if stream is not None:
                    stream.put((kind, obj, payload))
                elif pending is not None:
                    pending.put((kind, obj, payload))
                    with self._lock:
                        self._pending.pop(request_id, None)
                elif kind == ENV_ERROR and request_id == 0:
                    raise RuntimeError(f"pi-env daemon error: {obj}")
        except Exception as error:
            with self._lock:
                for pending in list(self._pending.values()):
                    pending.put((ENV_ERROR, {"message": str(error)}, b""))
                for stream in list(self._streams.values()):
                    stream.put((ENV_ERROR, {"message": str(error)}, b""))
                self._pending.clear()

    def _send(self, kind: int, request_id: int, obj: dict, payload: bytes = b""):
        header = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        body = bytes([kind]) + request_id.to_bytes(4, "big") + len(header).to_bytes(4, "big") + header + payload
        frame = len(body).to_bytes(4, "big") + body
        with self._lock:
            self.proc.stdin.write(frame)
            self.proc.stdin.flush()

    def _allocate(self):
        with self._lock:
            request_id = self._next_id
            self._next_id += 1
            return request_id

    def request(self, op: str, fields: dict, payload: bytes = b"", timeout: float = 15.0):
        request_id = self._allocate()
        inbox = queue.Queue()
        with self._lock:
            self._pending[request_id] = inbox
        self._send(ENV_REQUEST, request_id, {"op": op, **fields}, payload)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"pi-env {op} timed out after {timeout:g}s")
            try:
                kind, obj, data = inbox.get(timeout=remaining)
            except queue.Empty:
                raise RuntimeError(f"pi-env {op} timed out after {timeout:g}s") from None
            if kind == ENV_EVENT:
                continue
            if kind == ENV_ERROR:
                raise RuntimeError(f"pi-env {op} failed: {obj.get('code', 'unknown')}: {obj.get('message', '')}")
            return obj, data

    def open_pty(self, *, argv, cwd: Path, env: dict, cols: int = 100, rows: int = 26):
        request_id = self._allocate()
        inbox = queue.Queue()
        with self._lock:
            self._streams[request_id] = inbox
        self._send(ENV_REQUEST, request_id, {"op": "pty", "argv": list(argv), "cwd": str(cwd),
                                             "env": env, "cols": cols, "rows": rows})
        return PtySession(self, request_id, inbox)

    def write_pty(self, target: int, data: bytes, timeout: float = 10.0):
        self.request("ptyWrite", {"target": target}, data, timeout=timeout)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            terminate_process_tree(self.proc)
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        for pid in list(self.pty_pids):
            terminate_pid_tree(pid)
        release_process_tree(self.proc)
        self._reader_thread.join(timeout=2)
        self._stderr_thread.join(timeout=2)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass

    def stderr_text(self) -> str:
        return "".join(self.stderr)


class PtySession:
    def __init__(self, daemon: EnvDaemon, request_id: int, inbox: queue.Queue):
        self.daemon = daemon
        self.id = request_id
        self.inbox = inbox
        self.output = bytearray()
        self.pid = None
        self.exit_code = None

    def _consume(self, kind, obj, payload):
        if kind == ENV_EVENT and obj.get("kind") == "output":
            self.output.extend(payload)
            return
        if kind == ENV_EVENT and obj.get("kind") == "started":
            self.pid = int(obj["pid"])
            self.daemon.pty_pids.add(self.pid)
            return
        if kind == ENV_RESULT:
            self.exit_code = int(obj.get("exitCode", 0))
            if self.pid is not None:
                self.daemon.pty_pids.discard(self.pid)
            return
        if kind == ENV_ERROR:
            raise RuntimeError(f"pi-env pty failed: {obj.get('code', 'unknown')}: {obj.get('message', '')}")

    def pump(self, timeout: float):
        try:
            kind, obj, payload = self.inbox.get(timeout=timeout)
        except queue.Empty:
            return False
        self._consume(kind, obj, payload)
        return True

    def wait_started(self, timeout: float = 15.0):
        deadline = time.monotonic() + timeout
        while self.pid is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for the pty program to start")
            if not self.pump(remaining):
                raise RuntimeError("timed out waiting for the pty program to start")

    def wait_for(self, predicate, timeout: float):
        deadline = time.monotonic() + timeout
        while True:
            if predicate(self.visible()):
                return
            if self.exit_code is not None:
                if predicate(self.visible()):
                    return
                raise RuntimeError(f"pty program exited with {self.exit_code} before the expected output")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for pty output; tail: " + self.visible()[-1000:])
            self.pump(min(remaining, 0.1))

    def wait_exit(self, timeout: float = 20.0):
        deadline = time.monotonic() + timeout
        while self.exit_code is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for the pty program to exit; tail: " + self.visible()[-1000:])
            self.pump(remaining)
        return self.exit_code

    def write(self, text: str):
        self.daemon.write_pty(self.id, text.encode("utf-8"))

    def visible(self) -> str:
        return re.sub(r"\s+", " ", strip_ansi(self.output.decode("utf-8", "replace")))
