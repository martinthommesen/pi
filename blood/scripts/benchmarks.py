"""Paired offline benchmarks: original Pi (Node) against native Blood Pi and Roam.

Every sample gets a fresh temporary HOME, agent directory, working directory, TMPDIR and XDG
directories, a fresh loopback-only OpenAI-compatible fixture server, a deterministic system-only
PATH and explicit offline settings. No user configuration, credentials, network services or paid
APIs are used. Each workload verifies the result it measured: parsed JSONL sessions and message
order, normalized provider conversations, tool-call associations, RPC event order, TUI screen,
MCP calls and Roam paths/HTTP responses. Reference and Blood verified results are compared for
every paired sample. Any verification failure aborts the run.

Metrics:
  startup      CLI `--version`
  turn         one streamed print-mode turn with `--no-session --no-tools`
  turns        sustained RPC session with several streamed turns and a saved session
  tools        print-mode session that writes, reads and lists a file
  tui          interactive regular-mode TUI through a pi-env PTY (one prompt and quit)
  rpc          RPC command round trips in one long-lived process
  persistence  write a session in one process and resume it in a second
  mcp          print-mode turn calling a local stdio MCP fixture tool
  roam_paths   `pi-roam paths --dir <temp> --json`
  roam         start a Roam server, wait for HTTP, probe `/_pi-roam/signed-in`, stop it

Each sample records wall time and, when available, peak RSS of the process tree and CPU time
(user + system). Missing measurements are reported as null and excluded from resource medians and
ratios, never treated as zero. POSIX one-shot processes use wait4 rusage; long-lived processes
also sample their process tree. TUI resource values are lower bounds from sampling only.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from bench_common import (CATALOG_PIN, DEFAULT_BLOOD, DEFAULT_BLOOD_ROAM, DEFAULT_CATALOG,
                          DEFAULT_ENV_DAEMON, DEFAULT_REFERENCE, DEFAULT_REFERENCE_ROAM, KEY, MCP_STDIO_FLAG,
                          PI_VERSION, ProcessSampler, answer, calls, clean_env, command_for, configure,
                          fixture, http_probe, kill_and_wait, load_average, machine, no_secret, reset_fixture,
                          release_process_tree, run_process, spawn_process, terminate_process_tree,
                          verify_pinned_catalog, verify_reference_catalog, wait_process, EnvDaemon)

METRICS = ("startup", "turn", "turns", "tools", "tui", "rpc", "persistence", "mcp", "roam_paths", "roam")
PROMPT = "Reply with exactly: ok"
TOOL_PROMPT = "use the tools"
MCP_PROMPT = "use mcp"
PERSIST_FIRST = "first request"
PERSIST_SECOND = "second request"
TUI_PROMPT = "ping"
TUI_REPLY = "BENCH_TUI_OK"


@dataclass
class Sample:
    ms: float
    peak_rss_bytes: int | None
    cpu_ms: float | None
    details: dict = field(default_factory=dict)
    verification: dict = field(default_factory=dict)

    def as_dict(self):
        return {"ms": self.ms, "peak_rss_bytes": self.peak_rss_bytes,
                "cpu_ms": self.cpu_ms, "details": self.details,
                "verification": self.verification}


@dataclass
class Context:
    commands: dict
    node: str
    env_daemon: Path
    timeout: float
    turns: int
    rpc_commands: int
    script: Path


def extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return ""


def normalize_value(value):
    if isinstance(value, dict):
        return {str(key): normalize_value(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [normalize_value(item) for item in value]
    return value


def user_texts(body) -> list[str]:
    texts = []
    for message in body.get("messages", []) if isinstance(body, dict) else []:
        if message.get("role") == "user":
            texts.append(extract_text(message.get("content")))
    return texts


def tool_names(body):
    if not isinstance(body, dict):
        return []
    return [tool.get("function", {}).get("name") for tool in (body.get("tools") or [])
            if isinstance(tool, dict)]


def requests_for(server):
    with server.lock:
        return list(server.requests)


def verify_request(request, *, label: str):
    if request["path"] != "/v1/chat/completions":
        raise RuntimeError(f"{label}: unexpected provider path {request['path']!r}")
    if request["headers"].get("authorization") != f"Bearer {KEY}":
        raise RuntimeError(f"{label}: provider request did not use the loopback fixture credential")
    body = request["body"]
    if not isinstance(body, dict) or body.get("model") != "echo":
        raise RuntimeError(f"{label}: unexpected provider model in {body!r}")
    return body


def parse_jsonl(path: Path, label: str):
    if not path.is_file():
        raise RuntimeError(f"{label}: missing JSONL file {path}")
    entries = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as error:
            raise RuntimeError(f"{label}: malformed JSONL at line {number}: {error}") from None
        if not isinstance(entry, dict):
            raise RuntimeError(f"{label}: JSONL line {number} is not an object")
        entries.append(entry)
    if not entries:
        raise RuntimeError(f"{label}: JSONL file is empty")
    return entries


def verify_session_chain(entries, label: str):
    if entries[0].get("type") != "session" or entries[0].get("version") != 3:
        raise RuntimeError(f"{label}: first JSONL entry is not a version 3 session header")
    if not entries[0].get("id"):
        raise RuntimeError(f"{label}: session header has no id")
    chain = [entry for entry in entries[1:] if "id" in entry]
    if not chain:
        raise RuntimeError(f"{label}: session has no entries")
    previous = None
    for index, entry in enumerate(chain):
        parent = entry.get("parentId")
        if index == 0:
            if parent is not None:
                raise RuntimeError(f"{label}: first entry has parentId {parent!r}")
        elif parent != previous:
            raise RuntimeError(f"{label}: entry {index + 1} parentId {parent!r} does not follow {previous!r}")
        previous = entry.get("id")
        if not previous:
            raise RuntimeError(f"{label}: entry {index + 1} has no id")


def _message_tool_calls(message):
    result = []
    content = message.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "toolCall":
                result.append({"id": block.get("id"), "name": block.get("name"),
                               "arguments": normalize_value(block.get("arguments"))})
    for call in message.get("tool_calls") or []:
        function = call.get("function", {}) if isinstance(call, dict) else {}
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as error:
                raise RuntimeError(f"malformed tool arguments in message: {error}") from None
        result.append({"id": call.get("id"), "name": function.get("name"),
                       "arguments": normalize_value(arguments)})
    return result


def normalize_session_messages(entries, label: str):
    messages = []
    for entry in entries:
        if entry.get("type") != "message":
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            raise RuntimeError(f"{label}: message entry has no message object")
        role = message.get("role")
        if role == "system":
            continue
        if role == "user":
            messages.append({"role": "user", "text": extract_text(message.get("content"))})
        elif role == "assistant":
            messages.append({"role": "assistant", "text": extract_text(message.get("content")),
                             "tool_calls": _message_tool_calls(message)})
        elif role == "toolResult":
            messages.append({"role": "toolResult",
                             "tool_call_id": message.get("toolCallId"),
                             "tool_name": message.get("toolName"),
                             "text": extract_text(message.get("content")),
                             "is_error": bool(message.get("isError"))})
        else:
            raise RuntimeError(f"{label}: unexpected session message role {role!r}")
    return messages


def normalize_request_messages(body, label: str):
    messages = []
    for message in body.get("messages", []) if isinstance(body, dict) else []:
        role = message.get("role")
        if role == "system":
            continue
        if role == "user":
            messages.append({"role": "user", "text": extract_text(message.get("content"))})
        elif role == "assistant":
            messages.append({"role": "assistant", "text": extract_text(message.get("content")),
                             "tool_calls": _message_tool_calls(message)})
        elif role == "tool":
            messages.append({"role": "tool", "tool_call_id": message.get("tool_call_id"),
                             "text": extract_text(message.get("content"))})
        else:
            raise RuntimeError(f"{label}: unexpected provider message role {role!r}")
    return messages


def verify_tool_call_associations(messages, label: str):
    pending = []
    associations = []
    for message in messages:
        role = message.get("role")
        if role == "assistant":
            if pending:
                raise RuntimeError(f"{label}: tool results missing before the next assistant message")
            for call in message.get("tool_calls", []):
                if not call.get("id") or not call.get("name"):
                    raise RuntimeError(f"{label}: tool call has no id or name: {call!r}")
                pending.append(call)
        elif role in ("tool", "toolResult"):
            if not pending:
                raise RuntimeError(f"{label}: tool result without a preceding tool call")
            call = pending.pop(0)
            if message.get("tool_call_id") != call["id"]:
                raise RuntimeError(
                    f"{label}: tool result {message.get('tool_call_id')!r} does not match "
                    f"call {call['id']!r} ({call['name']})"
                )
            if role == "toolResult" and message.get("tool_name") != call["name"]:
                raise RuntimeError(
                    f"{label}: tool result name {message.get('tool_name')!r} does not match "
                    f"call name {call['name']!r}"
                )
            associations.append({"id": call["id"], "name": call["name"],
                                 "arguments": call["arguments"], "text": message.get("text"),
                                 "is_error": bool(message.get("is_error"))})
        elif role == "user" and pending:
            raise RuntimeError(f"{label}: tool results missing before the next user message")
    if pending:
        raise RuntimeError(f"{label}: missing tool results for {[call['id'] for call in pending]}")
    return associations


def verify_expected_messages(expected, actual, label: str):
    if expected != actual:
        raise RuntimeError(
            f"{label}: normalized messages differ: expected {expected!r}, got {actual!r}"
        )


def verify_no_session_files(root: Path, label: str):
    files = sorted(path for path in root.rglob("*.jsonl"))
    if files:
        relative = [str(path.relative_to(root)) for path in files]
        raise RuntimeError(f"{label}: unexpected session files in sample root: {relative}")


def verify_session_files(root: Path, sessions: Path, expected_count: int, label: str):
    root_resolved = root.resolve()
    allowed = sorted(path.resolve() for path in sessions.rglob("*.jsonl"))
    all_files = sorted(path.resolve() for path in root.rglob("*.jsonl"))
    outside = [str(path.relative_to(root_resolved)) for path in all_files if path not in allowed]
    if outside:
        raise RuntimeError(f"{label}: session files outside the session directory: {outside}")
    if len(allowed) != expected_count:
        raise RuntimeError(f"{label}: expected {expected_count} session file(s), got {len(allowed)}")
    return allowed


def assistant_message(calls_list=(), text=""):
    return {"role": "assistant", "text": text,
            "tool_calls": [{"id": call_id, "name": name, "arguments": normalize_value(arguments)}
                           for call_id, name, arguments in calls_list]}


def tool_message(call_id, text):
    return {"role": "tool", "tool_call_id": call_id, "text": text}


def user_message(text):
    return {"role": "user", "text": text}


def session_assistant(text):
    return {"role": "assistant", "text": text, "tool_calls": []}


def normalize_roam_paths(data, roam_dir: Path, label: str):
    base = roam_dir.resolve()

    def normalize(value):
        path = Path(value).resolve()
        if path == base:
            return "<ROAM>"
        try:
            return "<ROAM>/" + path.relative_to(base).as_posix()
        except ValueError:
            raise RuntimeError(f"{label}: path escapes the Roam directory: {value!r}") from None

    expected_keys = {"config", "plugins", "data", "state", "cache", "log", "sources", "copies"}
    if not isinstance(data, dict) or set(data) != expected_keys:
        raise RuntimeError(f"{label}: unexpected Roam path keys {sorted(data) if isinstance(data, dict) else data!r}")
    plugins = data["plugins"]
    if not isinstance(plugins, list):
        raise RuntimeError(f"{label}: plugins path is not a list: {plugins!r}")
    return {
        "config": normalize(data["config"]),
        "plugins": [normalize(item) for item in plugins],
        "data": normalize(data["data"]),
        "state": normalize(data["state"]),
        "cache": normalize(data["cache"]),
        "log": normalize(data["log"]),
        "sources": normalize(data["sources"]),
        "copies": normalize(data["copies"]),
    }


def expected_roam_paths():
    return {
        "config": "<ROAM>",
        "plugins": ["<ROAM>/plugins"],
        "data": "<ROAM>",
        "state": "<ROAM>",
        "cache": "<ROAM>/cache",
        "log": "<ROAM>/logs/server.log",
        "sources": "<ROAM>/plugin-sources",
        "copies": "<ROAM>/plugin-copies",
    }


def max_optional(*values):
    present = [value for value in values if value is not None]
    return max(present) if present else None


def max_complete(*values):
    if any(value is None for value in values):
        return None
    return max(values)


def sum_complete(*values):
    if any(value is None for value in values):
        return None
    return sum(values)


def sample_startup(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                   command: list[str], server, args) -> Sample:
    run = run_process(command + ["--version"], cwd=work, env=env, timeout=ctx.timeout, label=f"{side} startup")
    if run.returncode != 0:
        raise RuntimeError(f"{side} startup failed ({run.returncode}): {run.stderr[-1000:]}")
    no_secret(run.stdout, run.stderr)
    if run.stdout.strip() != PI_VERSION:
        raise RuntimeError(f"{side} startup returned unexpected version {run.stdout!r}")
    if requests_for(server):
        raise RuntimeError(f"{side} startup contacted the provider")
    verify_no_session_files(root, f"{side} startup")
    return Sample(run.ms, run.peak_rss_bytes, run.cpu_ms,
                  verification={"version": PI_VERSION, "requests": [], "session_files": 0})


def sample_turn(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                command: list[str], server, args) -> Sample:
    reset_fixture(server, default=answer("ok"))
    cmd = command + ["--agent-dir", str(agent), "--offline", "--no-session", "--no-tools", "-p", PROMPT]
    run = run_process(cmd, cwd=work, env=env, timeout=ctx.timeout, label=f"{side} turn")
    if run.returncode != 0:
        raise RuntimeError(f"{side} turn failed ({run.returncode}): {run.stderr[-1500:]}\n{run.stdout[-500:]}")
    no_secret(run.stdout, run.stderr)
    if run.stdout != "ok\n":
        raise RuntimeError(f"{side} turn: unexpected output {run.stdout!r}")
    requests = requests_for(server)
    if len(requests) != 1:
        raise RuntimeError(f"{side} turn: expected one provider request, got {len(requests)}")
    body = verify_request(requests[0], label=f"{side} turn")
    if body.get("tools"):
        raise RuntimeError(f"{side} turn: tools were offered with --no-tools")
    normalized = normalize_request_messages(body, f"{side} turn")
    verify_expected_messages([user_message(PROMPT)], normalized, f"{side} turn")
    verify_no_session_files(root, f"{side} turn")
    return Sample(run.ms, run.peak_rss_bytes, run.cpu_ms,
                  verification={"requests": [normalized], "version": PI_VERSION, "session_files": 0})


class RpcClient:
    def __init__(self, command, *, cwd: Path, env: dict, label: str):
        self.label = label
        self.proc = spawn_process(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.incoming = queue.Queue()
        self.stderr = []
        self.pending_events = []
        self.events = []
        self._serial = 0
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stdout(self):
        try:
            for raw in self.proc.stdout:
                self.incoming.put(raw)
        finally:
            self.incoming.put(None)

    def _read_stderr(self):
        try:
            for raw in self.proc.stderr:
                self.stderr.append(raw.decode("utf-8", "replace"))
        except (OSError, ValueError):
            pass

    def send(self, kind: str, **fields):
        self._serial += 1
        key = f"bench-{self._serial}"
        line = json.dumps({"id": key, "type": kind, **fields}, ensure_ascii=False).encode("utf-8") + b"\n"
        self.proc.stdin.write(line)
        self.proc.stdin.flush()
        return key

    def _next(self, timeout: float):
        try:
            raw = self.incoming.get(timeout=timeout)
        except queue.Empty:
            raise RuntimeError(f"{self.label}: RPC timed out waiting for an event") from None
        if raw is None:
            raise RuntimeError(f"{self.label}: RPC process ended unexpectedly: {self.stderr_text()[-1500:]}")
        no_secret(raw)
        event = json.loads(raw)
        self.events.append(event)
        return event

    def wait_response(self, key: str, timeout: float):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"{self.label}: RPC timed out waiting for response {key}")
            event = self._next(remaining)
            if event.get("type") == "response" and event.get("id") == key:
                return event
            self.pending_events.append(event)

    def wait_event(self, kind: str, timeout: float):
        deadline = time.monotonic() + timeout
        while True:
            for index, event in enumerate(self.pending_events):
                if event.get("type") == kind:
                    return self.pending_events.pop(index)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"{self.label}: RPC timed out waiting for {kind}")
            event = self._next(remaining)
            if event.get("type") == kind:
                return event
            self.pending_events.append(event)

    def close_input(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass

    def finish(self, timeout: float):
        returncode, cpu_ms, rss, _ = wait_process(self.proc, timeout, self.label)
        self._join_streams()
        no_secret(self.stderr_text())
        return returncode, cpu_ms, rss

    def _join_streams(self):
        self._stdout_thread.join(timeout=2)
        self._stderr_thread.join(timeout=2)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass

    def stderr_text(self):
        return "".join(self.stderr)

    def kill(self):
        if self.proc.poll() is None:
            kill_and_wait(self.proc, 5)
        else:
            release_process_tree(self.proc)
            self._join_streams()


def rpc_command(command, agent: Path, sessions: Path | None = None, session_id: str | None = None):
    args = command + ["--mode", "rpc", "--agent-dir", str(agent), "--offline",
                      "--no-tools", "--no-mcp", "--no-context-files"]
    if session_id is None:
        args.append("--no-session")
    else:
        args += ["--session-dir", str(sessions), "--session-id", session_id]
    return args


def normalize_rpc_events(events):
    result = []
    for event in events:
        kind = event.get("type")
        if kind in ("agent_start", "turn_start", "turn_end", "agent_end", "agent_settled"):
            result.append(kind)
        elif kind in ("message_start", "message_end"):
            message = event.get("message") or {}
            role = message.get("role")
            if role in ("user", "assistant"):
                result.append({"event": kind, "role": role,
                               "text": extract_text(message.get("content")),
                               "tool_calls": _message_tool_calls(message)})
    return result


def expected_rpc_turn_events(turns: int):
    expected = []
    for i in range(1, turns + 1):
        expected += [
            "agent_start", "turn_start",
            {"event": "message_start", "role": "user", "text": f"turn {i}", "tool_calls": []},
            {"event": "message_end", "role": "user", "text": f"turn {i}", "tool_calls": []},
            {"event": "message_start", "role": "assistant", "text": "", "tool_calls": []},
            {"event": "message_end", "role": "assistant", "text": f"turn-{i}", "tool_calls": []},
            "turn_end", "agent_end", "agent_settled",
        ]
    return expected


def sample_turns(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                 command: list[str], server, args) -> Sample:
    sessions = root / "sessions"
    sessions.mkdir()
    replies = [answer(f"turn-{i}") for i in range(1, ctx.turns + 1)]
    reset_fixture(server, replies=replies)
    cmd = rpc_command(command, agent, sessions, "bench-turns")
    started = time.perf_counter_ns()
    client = RpcClient(cmd, cwd=work, env=env, label=f"{side} turns")
    sampler = ProcessSampler(client.proc.pid, 0.05).start()
    turn_times = []
    try:
        for i in range(1, ctx.turns + 1):
            turn_started = time.perf_counter_ns()
            key = client.send("prompt", message=f"turn {i}")
            response = client.wait_response(key, ctx.timeout)
            if not response.get("success") or response.get("data", {}).get("disposition") != "started":
                raise RuntimeError(f"{side} turns: prompt {i} was not accepted: {response}")
            settled = client.wait_event("agent_settled", ctx.timeout)
            if settled.get("aborted"):
                raise RuntimeError(f"{side} turns: turn {i} was aborted")
            turn_times.append((time.perf_counter_ns() - turn_started) / 1_000_000.0)
        total_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        client.close_input()
        returncode, cpu_ms, rss = client.finish(ctx.timeout)
    finally:
        sampler.stop()
        if client.proc.poll() is None:
            client.kill()
    if returncode != 0:
        raise RuntimeError(f"{side} turns failed ({returncode}): {client.stderr_text()[-1500:]}")
    requests = requests_for(server)
    if len(requests) != ctx.turns:
        raise RuntimeError(f"{side} turns: expected {ctx.turns} provider requests, got {len(requests)}")
    normalized_requests = []
    for i, request in enumerate(requests, 1):
        body = verify_request(request, label=f"{side} turns request {i}")
        if body.get("tools"):
            raise RuntimeError(f"{side} turns: tools were offered with --no-tools")
        normalized = normalize_request_messages(body, f"{side} turns request {i}")
        expected = []
        for previous in range(1, i + 1):
            expected.append(user_message(f"turn {previous}"))
            if previous < i:
                expected.append(session_assistant(f"turn-{previous}"))
        verify_expected_messages(expected, normalized, f"{side} turns request {i}")
        normalized_requests.append(normalized)
    files = verify_session_files(root, sessions, 1, f"{side} turns")
    entries = parse_jsonl(Path(files[0]), f"{side} turns")
    verify_session_chain(entries, f"{side} turns")
    session_messages = normalize_session_messages(entries, f"{side} turns")
    expected_session = []
    for i in range(1, ctx.turns + 1):
        expected_session += [user_message(f"turn {i}"), session_assistant(f"turn-{i}")]
    verify_expected_messages(expected_session, session_messages, f"{side} turns session")
    normalized_events = normalize_rpc_events(client.events)
    expected_events = expected_rpc_turn_events(ctx.turns)
    if normalized_events != expected_events:
        raise RuntimeError(
            f"{side} turns: RPC event order differs: expected {expected_events!r}, got {normalized_events!r}"
        )
    return Sample(total_ms, max_optional(rss, sampler.peak_rss_bytes),
                  max_optional(cpu_ms, sampler.max_cpu_ms),
                  {"turn_ms": turn_times, "turn_median_ms": statistics.median(turn_times)},
                  {"events": normalized_events, "requests": normalized_requests,
                   "session_messages": session_messages})


def sample_rpc(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
               command: list[str], server, args) -> Sample:
    reset_fixture(server, default=answer("ok"))
    cmd = rpc_command(command, agent)
    started = time.perf_counter_ns()
    client = RpcClient(cmd, cwd=work, env=env, label=f"{side} rpc")
    sampler = ProcessSampler(client.proc.pid, 0.05).start()
    kinds = ("get_state", "get_messages", "get_session_stats", "get_available_models")
    command_times = []
    responses = []
    try:
        for index in range(ctx.rpc_commands):
            kind = kinds[index % len(kinds)]
            command_started = time.perf_counter_ns()
            key = client.send(kind)
            response = client.wait_response(key, ctx.timeout)
            command_times.append((time.perf_counter_ns() - command_started) / 1_000_000.0)
            if not response.get("success"):
                raise RuntimeError(f"{side} rpc: {kind} failed: {response}")
            data = response.get("data")
            if kind == "get_state":
                if not isinstance(data, dict) or data.get("isStreaming") or data.get("model", {}).get("id") != "echo":
                    raise RuntimeError(f"{side} rpc: unexpected get_state {data!r}")
                responses.append({"command": kind, "isStreaming": data.get("isStreaming"),
                                  "model": data.get("model", {}).get("id")})
            elif kind == "get_messages":
                if data != {"messages": []}:
                    raise RuntimeError(f"{side} rpc: unexpected get_messages {data!r}")
                responses.append({"command": kind, "messages": data.get("messages")})
            elif kind == "get_session_stats":
                if not isinstance(data, dict) or data.get("userMessages") != 0:
                    raise RuntimeError(f"{side} rpc: unexpected get_session_stats {data!r}")
                responses.append({"command": kind, "userMessages": data.get("userMessages")})
            elif kind == "get_available_models":
                models = data.get("models", []) if isinstance(data, dict) else []
                if not any(model.get("id") == "echo" for model in models):
                    raise RuntimeError(f"{side} rpc: fixture model missing from get_available_models")
                responses.append({"command": kind, "models": sorted(model.get("id") for model in models)})
        total_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        client.close_input()
        returncode, cpu_ms, rss = client.finish(ctx.timeout)
    finally:
        sampler.stop()
        if client.proc.poll() is None:
            client.kill()
    if returncode != 0:
        raise RuntimeError(f"{side} rpc failed ({returncode}): {client.stderr_text()[-1500:]}")
    if requests_for(server):
        raise RuntimeError(f"{side} rpc: commands unexpectedly contacted the provider")
    verify_no_session_files(root, f"{side} rpc")
    return Sample(total_ms, max_optional(rss, sampler.peak_rss_bytes),
                  max_optional(cpu_ms, sampler.max_cpu_ms),
                  {"command_ms": command_times, "command_median_ms": statistics.median(command_times)},
                  {"responses": responses, "session_files": 0})


def sample_tools(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                 command: list[str], server, args) -> Sample:
    write_call = ("t0", "write", {"path": "bench-tools.txt", "content": "alpha\nbeta\n"})
    read_call = ("t0", "read", {"path": "bench-tools.txt"})
    ls_call = ("t1", "ls", {"path": "."})
    reset_fixture(server, replies=[
        calls((write_call[1], write_call[2])),
        calls((read_call[1], read_call[2]), (ls_call[1], ls_call[2])),
        answer("TOOLS_OK"),
    ])
    cmd = command + ["--agent-dir", str(agent), "--offline", "--no-session", "--no-mcp",
                     "--no-context-files", "--tools", "read,write,ls", "-p", TOOL_PROMPT]
    run = run_process(cmd, cwd=work, env=env, timeout=ctx.timeout, label=f"{side} tools")
    if run.returncode != 0:
        raise RuntimeError(f"{side} tools failed ({run.returncode}): {run.stderr[-1500:]}\n{run.stdout[-500:]}")
    no_secret(run.stdout, run.stderr)
    if run.stdout != "TOOLS_OK\n":
        raise RuntimeError(f"{side} tools: unexpected output {run.stdout!r}")
    requests = requests_for(server)
    if len(requests) != 3:
        raise RuntimeError(f"{side} tools: expected three provider requests, got {len(requests)}")
    bodies = [verify_request(request, label=f"{side} tools request {index + 1}")
              for index, request in enumerate(requests)]
    for index, body in enumerate(bodies):
        names = sorted(tool_names(body))
        if names != ["ls", "read", "write"]:
            raise RuntimeError(f"{side} tools: request {index + 1} tool list was {names!r}")
    normalized = [normalize_request_messages(body, f"{side} tools request {index + 1}")
                  for index, body in enumerate(bodies)]
    expected = [
        [user_message(TOOL_PROMPT)],
        [user_message(TOOL_PROMPT), assistant_message([write_call]),
         tool_message("t0", "Successfully wrote to bench-tools.txt")],
        [user_message(TOOL_PROMPT), assistant_message([write_call]),
         tool_message("t0", "Successfully wrote to bench-tools.txt"),
         assistant_message([read_call, ls_call]),
         tool_message("t0", "alpha\nbeta\n"), tool_message("t1", "bench-tools.txt")],
    ]
    for index, (wanted, actual) in enumerate(zip(expected, normalized), 1):
        verify_expected_messages(wanted, actual, f"{side} tools request {index}")
    associations = []
    for index in (1, 2):
        found = verify_tool_call_associations(normalized[index], f"{side} tools request {index + 1}")
        associations.append(found)
    if [item["name"] for item in associations[1]] != ["write", "read", "ls"]:
        raise RuntimeError(f"{side} tools: tool-call association order was {associations[1]!r}")
    written = work / "bench-tools.txt"
    if not written.is_file() or written.read_text(encoding="utf-8") != "alpha\nbeta\n":
        raise RuntimeError(f"{side} tools: written file does not match")
    verify_no_session_files(root, f"{side} tools")
    return Sample(run.ms, run.peak_rss_bytes, run.cpu_ms, verification={
        "requests": normalized, "associations": associations, "file": "alpha\nbeta\n", "session_files": 0,
    })


def sample_persistence(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                       command: list[str], server, args) -> Sample:
    sessions = root / "sessions"
    sessions.mkdir()
    reset_fixture(server, replies=[answer("persisted-1"), answer("persisted-2")])
    base = command + ["--agent-dir", str(agent), "--session-dir", str(sessions), "--session-id", "bench-persist",
                      "--offline", "--no-tools", "--no-mcp", "--no-context-files"]
    first = run_process(base + ["-p", PERSIST_FIRST], cwd=work, env=env, timeout=ctx.timeout,
                        label=f"{side} persistence write")
    if first.returncode != 0:
        raise RuntimeError(f"{side} persistence: first process failed ({first.returncode}): "
                           f"{first.stderr[-1200:]}\n{first.stdout[-500:]}")
    no_secret(first.stdout, first.stderr)
    if first.stdout != "persisted-1\n":
        raise RuntimeError(f"{side} persistence: first process wrote {first.stdout!r}")
    files = verify_session_files(root, sessions, 1, f"{side} persistence write")
    first_entries = parse_jsonl(Path(files[0]), f"{side} persistence write")
    verify_session_chain(first_entries, f"{side} persistence write")
    first_messages = normalize_session_messages(first_entries, f"{side} persistence write")
    verify_expected_messages([user_message(PERSIST_FIRST), session_assistant("persisted-1")],
                             first_messages, f"{side} persistence write session")
    second = run_process(base + ["-p", PERSIST_SECOND], cwd=work, env=env, timeout=ctx.timeout,
                         label=f"{side} persistence resume")
    if second.returncode != 0:
        raise RuntimeError(f"{side} persistence: resumed process failed ({second.returncode}): "
                           f"{second.stderr[-1200:]}\n{second.stdout[-500:]}")
    no_secret(second.stdout, second.stderr)
    if second.stdout != "persisted-2\n":
        raise RuntimeError(f"{side} persistence: resumed process wrote {second.stdout!r}")
    requests = requests_for(server)
    if len(requests) != 2:
        raise RuntimeError(f"{side} persistence: expected two provider requests, got {len(requests)}")
    normalized_requests = []
    for index, request in enumerate(requests, 1):
        body = verify_request(request, label=f"{side} persistence request {index}")
        normalized = normalize_request_messages(body, f"{side} persistence request {index}")
        expected = [user_message(PERSIST_FIRST)] if index == 1 else [
            user_message(PERSIST_FIRST), session_assistant("persisted-1"), user_message(PERSIST_SECOND)
        ]
        verify_expected_messages(expected, normalized, f"{side} persistence request {index}")
        normalized_requests.append(normalized)
    files = verify_session_files(root, sessions, 1, f"{side} persistence resume")
    entries = parse_jsonl(Path(files[0]), f"{side} persistence resume")
    verify_session_chain(entries, f"{side} persistence resume")
    session_messages = normalize_session_messages(entries, f"{side} persistence resume")
    expected_session = [user_message(PERSIST_FIRST), session_assistant("persisted-1"),
                        user_message(PERSIST_SECOND), session_assistant("persisted-2")]
    verify_expected_messages(expected_session, session_messages, f"{side} persistence resume session")
    return Sample(first.ms + second.ms, max_complete(first.peak_rss_bytes, second.peak_rss_bytes),
                  sum_complete(first.cpu_ms, second.cpu_ms),
                  {"write_ms": first.ms, "resume_ms": second.ms},
                  {"requests": normalized_requests, "session_messages": session_messages})


def sample_mcp(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
               command: list[str], server, args) -> Sample:
    log_path = root / "mcp-log.log"
    (agent / "mcp.json").write_text(json.dumps({"mcpServers": {"bench": {
        "command": sys.executable,
        "args": [str(ctx.script), MCP_STDIO_FLAG],
        "env": {"PI_BENCH_MCP_LOG": str(log_path)},
        "exposure": "direct",
        "timeout": 10,
    }}}), encoding="utf-8")
    call = ("t0", "mcp__bench__echo", {"message": "mcp-bench"})
    reset_fixture(server, replies=[
        calls((call[1], call[2])),
        answer("MCP_OK"),
    ])
    cmd = command + ["--agent-dir", str(agent), "--offline", "--no-session", "--no-context-files",
                     "-p", MCP_PROMPT]
    run = run_process(cmd, cwd=work, env=env, timeout=ctx.timeout, label=f"{side} mcp")
    if run.returncode != 0:
        raise RuntimeError(f"{side} mcp failed ({run.returncode}): {run.stderr[-1500:]}\n{run.stdout[-500:]}")
    no_secret(run.stdout, run.stderr)
    if run.stdout != "MCP_OK\n":
        raise RuntimeError(f"{side} mcp: unexpected output {run.stdout!r}")
    requests = requests_for(server)
    if len(requests) != 2:
        raise RuntimeError(f"{side} mcp: expected two provider requests, got {len(requests)}")
    bodies = [verify_request(request, label=f"{side} mcp request {index + 1}")
              for index, request in enumerate(requests)]
    if "mcp__bench__echo" not in tool_names(bodies[0]):
        raise RuntimeError(f"{side} mcp: direct MCP tool was not declared: {tool_names(bodies[0])!r}")
    normalized = [normalize_request_messages(body, f"{side} mcp request {index + 1}")
                  for index, body in enumerate(bodies)]
    expected = [
        [user_message(MCP_PROMPT)],
        [user_message(MCP_PROMPT), assistant_message([call]),
         tool_message("t0", "echo:mcp-bench")],
    ]
    for index, (wanted, actual) in enumerate(zip(expected, normalized), 1):
        verify_expected_messages(wanted, actual, f"{side} mcp request {index}")
    associations = verify_tool_call_associations(normalized[1], f"{side} mcp request 2")
    if len(associations) != 1 or associations[0]["name"] != "mcp__bench__echo":
        raise RuntimeError(f"{side} mcp: unexpected tool association {associations!r}")
    if not log_path.is_file():
        raise RuntimeError(f"{side} mcp: MCP fixture received no call")
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    no_secret(log_text)
    logged = []
    for number, line in enumerate(log_text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            logged.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise RuntimeError(f"{side} mcp: malformed fixture log line {number}: {error}") from None
    if logged != [{"method": "tools/call", "message": "mcp-bench"}]:
        raise RuntimeError(f"{side} mcp: unexpected MCP fixture log {logged!r}")
    verify_no_session_files(root, f"{side} mcp")
    return Sample(run.ms, run.peak_rss_bytes, run.cpu_ms, verification={
        "requests": normalized, "associations": associations, "mcp_log": logged, "session_files": 0,
    })


def sample_tui(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
               command: list[str], server, args) -> Sample:
    sessions = root / "sessions"
    sessions.mkdir()
    reset_fixture(server, default=answer(TUI_REPLY))
    argv = command + ["--agent-dir", str(agent), "--session-dir", str(sessions), "--session-id", "bench-tui",
                      "--offline", "--no-tools", "--no-mcp", "--no-context-files", "--tui-mode", "regular",
                      "--model", "fixture/echo"]
    daemon = EnvDaemon([str(ctx.env_daemon)], env=env, cwd=work, timeout=ctx.timeout)
    pty = None
    sampler = None
    exit_code = None
    ready_ms = 0.0
    turn_ms = 0.0
    started = time.perf_counter_ns()
    try:
        pty = daemon.open_pty(argv=argv, cwd=work, env={"TERM": "xterm-256color", "COLORTERM": "truecolor"},
                              cols=100, rows=26)
        pty.wait_started(ctx.timeout)
        sampler = ProcessSampler(pty.pid, 0.02).start()
        pty.wait_for(lambda visible: PI_VERSION in visible, ctx.timeout)
        ready_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        pty.write(TUI_PROMPT + "\r")
        pty.wait_for(lambda visible: TUI_REPLY in visible, ctx.timeout)
        turn_ms = (time.perf_counter_ns() - started) / 1_000_000.0 - ready_ms
        pty.write("/quit\r")
        exit_code = pty.wait_exit(ctx.timeout)
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000.0
    finally:
        if sampler is not None:
            sampler.stop()
        daemon.close()
    visible = pty.visible() if pty is not None else ""
    daemon_stderr = daemon.stderr_text()
    if exit_code != 0:
        raise RuntimeError(f"{side} tui: exited with {exit_code}: {daemon_stderr[-1000:]}")
    no_secret(visible, daemon_stderr)
    if TUI_REPLY not in visible:
        raise RuntimeError(f"{side} tui: reply was not visible: {visible[-1000:]}")
    requests = requests_for(server)
    if len(requests) != 1:
        raise RuntimeError(f"{side} tui: expected one provider request, got {len(requests)}")
    body = verify_request(requests[0], label=f"{side} tui")
    if body.get("tools"):
        raise RuntimeError(f"{side} tui: tools were offered with --no-tools")
    normalized = normalize_request_messages(body, f"{side} tui")
    verify_expected_messages([user_message(TUI_PROMPT)], normalized, f"{side} tui")
    files = verify_session_files(root, sessions, 1, f"{side} tui")
    entries = parse_jsonl(Path(files[0]), f"{side} tui")
    verify_session_chain(entries, f"{side} tui")
    session_messages = normalize_session_messages(entries, f"{side} tui")
    verify_expected_messages([user_message(TUI_PROMPT), session_assistant(TUI_REPLY)],
                             session_messages, f"{side} tui session")
    peak = sampler.peak_rss_bytes if sampler is not None else None
    cpu = sampler.max_cpu_ms if sampler is not None else None
    return Sample(elapsed_ms, peak, cpu, {"ready_ms": ready_ms, "turn_ms": turn_ms},
                  {"requests": [normalized], "session_messages": session_messages,
                   "exit": exit_code, "reply_visible": True})


def sample_roam_paths(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                      command: list[str], server, args) -> Sample:
    roam_dir = root / "roam"
    roam_dir.mkdir()
    run = run_process(command + ["paths", "--dir", str(roam_dir), "--json"], cwd=work, env=env,
                      timeout=ctx.timeout, label=f"{side} roam_paths")
    if run.returncode != 0:
        raise RuntimeError(f"{side} roam_paths failed ({run.returncode}): {run.stderr[-1200:]}")
    no_secret(run.stdout, run.stderr)
    try:
        data = json.loads(run.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{side} roam_paths: output is not JSON: {run.stdout[:500]!r}") from error
    normalized = normalize_roam_paths(data, roam_dir, f"{side} roam_paths")
    verify_expected_messages(expected_roam_paths(), normalized, f"{side} roam_paths")
    verify_no_session_files(root, f"{side} roam_paths")
    return Sample(run.ms, run.peak_rss_bytes, run.cpu_ms,
                  verification={"paths": normalized, "session_files": 0})


def _line_reader(stream, target: queue.Queue, key: str):
    try:
        for raw in stream:
            target.put((key, raw.decode("utf-8", "replace")))
    finally:
        target.put((key, None))


def sample_roam(ctx: Context, side: str, root: Path, agent: Path, work: Path, env: dict,
                command: list[str], server, args) -> Sample:
    roam_dir = root / "roam"
    roam_dir.mkdir()
    roam_env = {**env, "PI_ROAM_MODEL_CATALOG": "off"}
    if side == "blood":
        # This worktree's Blood Roam server exposes the trusted stdio transport with optional HTTP.
        cmd = command + ["server", "--stdio", "--http", "--port", "0", "--dir", str(roam_dir)]
    else:
        # The original server runs in the foreground on `server`.
        cmd = command + ["server", "--dir", str(roam_dir), "--port", "0"]
    started = time.perf_counter_ns()
    proc = spawn_process(cmd, cwd=work, env=roam_env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sampler = ProcessSampler(proc.pid, 0.05).start()
    lines = queue.Queue()
    threads = [
        threading.Thread(target=_line_reader, args=(proc.stdout, lines, "stdout"), daemon=True),
        threading.Thread(target=_line_reader, args=(proc.stderr, lines, "stderr"), daemon=True),
    ]
    for thread in threads:
        thread.start()
    collected = []
    port = None
    ready_ms = None
    try:
        deadline = time.monotonic() + ctx.timeout
        while port is None:
            if proc.poll() is not None:
                time.sleep(0.05)
                while not lines.empty():
                    stream, text = lines.get_nowait()
                    if text:
                        collected.append((stream, text))
                raise RuntimeError(f"{side} roam: server exited ({proc.returncode}): "
                                   f"{''.join(t for _, t in collected)[-1500:]}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"{side} roam: server did not become ready: "
                                   f"{''.join(t for _, t in collected)[-1500:]}")
            try:
                stream, text = lines.get(timeout=min(remaining, 0.1))
            except queue.Empty:
                continue
            if text is None:
                continue
            collected.append((stream, text))
            no_secret(text)
            match = re.search(r"listening http://127\.0\.0\.1:(\d+)", text)
            if match is None:
                match = re.search(r", port (\d+)", text)
            if match is not None:
                port = int(match.group(1))
                ready_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        status, status_line, body = http_probe(port, "/_pi-roam/signed-in", timeout=ctx.timeout)
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        no_secret(body, status_line)
        if status != 401:
            raise RuntimeError(f"{side} roam: signed-in probe returned {status} ({status_line})")
        if side == "blood":
            try:
                proc.stdin.close()
            except OSError:
                pass
        else:
            proc.terminate()
        returncode, cpu_ms, rss, _ = wait_process(proc, ctx.timeout, f"{side} roam")
    finally:
        sampler.stop()
        if proc.poll() is None:
            terminate_process_tree(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        release_process_tree(proc)
        for thread in threads:
            thread.join(timeout=2)
        while not lines.empty():
            stream, text = lines.get_nowait()
            if text:
                collected.append((stream, text))
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
    text_all = "".join(text for _, text in collected)
    no_secret(text_all)
    if os.name != "nt" and returncode != 0:
        raise RuntimeError(f"{side} roam: server exited with {returncode}: {text_all[-1200:]}")
    if side == "blood" and returncode != 0:
        raise RuntimeError(f"{side} roam: server exited with {returncode}: {text_all[-1200:]}")
    verify_no_session_files(root, f"{side} roam")
    return Sample(elapsed_ms, max_optional(rss, sampler.peak_rss_bytes),
                  max_optional(cpu_ms, sampler.max_cpu_ms),
                  {"ready_ms": ready_ms, "http_status": status},
                  {"http_status": status, "session_files": 0})


WORKLOADS = {
    "startup": sample_startup,
    "turn": sample_turn,
    "turns": sample_turns,
    "tools": sample_tools,
    "tui": sample_tui,
    "rpc": sample_rpc,
    "persistence": sample_persistence,
    "mcp": sample_mcp,
    "roam_paths": sample_roam_paths,
    "roam": sample_roam,
}
PI_METRICS = {"startup", "turn", "turns", "tools", "tui", "rpc", "persistence", "mcp"}
ROAM_METRICS = {"roam_paths", "roam"}


def one(ctx: Context, side: str, metric: str, cache: Path | None, args) -> Sample:
    with tempfile.TemporaryDirectory(prefix=f"pi-bench-{side}-{metric}-") as folder, fixture() as server:
        root = Path(folder)
        agent, work = configure(root, server)
        env = clean_env(root, cache if side == "reference" else None)
        reset_fixture(server)
        return WORKLOADS[metric](ctx, side, root, agent, work, env, ctx.commands[side]["pi"]
                                 if metric in PI_METRICS else ctx.commands[side]["roam"], server, args)


def preflight(command: list[str], *, cwd: Path, env: dict, timeout: float, label: str):
    run = run_process(command + ["--version"], cwd=cwd, env=env, timeout=timeout, label=label)
    if run.returncode != 0:
        raise RuntimeError(f"{label} --version failed ({run.returncode}): {run.stderr[-1000:]}")
    no_secret(run.stdout, run.stderr)
    if run.stdout.strip() != PI_VERSION:
        raise RuntimeError(f"{label} reported unexpected version {run.stdout!r}")


def resource_summary(samples: list[Sample], field_name: str):
    values = [getattr(sample, field_name) for sample in samples]
    measured = [value for value in values if value is not None]
    return {
        "samples": values,
        "measured": len(measured),
        "missing": len(values) - len(measured),
        "median": statistics.median(measured) if measured else None,
        "min": min(measured) if measured else None,
        "max": max(measured) if measured else None,
    }


def summarize_samples(samples: list[Sample]) -> dict:
    ms = [sample.ms for sample in samples]
    return {
        "samples_ms": ms,
        "median_ms": statistics.median(ms),
        "mean_ms": statistics.mean(ms),
        "min_ms": min(ms),
        "max_ms": max(ms),
        "p25_ms": _percentile(ms, 0.25),
        "p75_ms": _percentile(ms, 0.75),
        "stdev_ms": statistics.stdev(ms) if len(ms) > 1 else 0.0,
        "peak_rss_bytes": resource_summary(samples, "peak_rss_bytes"),
        "cpu_ms": resource_summary(samples, "cpu_ms"),
        "details": [sample.details for sample in samples],
    }


def _percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    at = (len(ordered) - 1) * p
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def ratio_summary(reference: list[Sample], blood: list[Sample], field_name: str):
    ratios = []
    skipped = 0
    for ref, side in zip(reference, blood):
        denominator = getattr(ref, field_name)
        numerator = getattr(side, field_name)
        if denominator is None or numerator is None or denominator <= 0:
            skipped += 1
            continue
        ratios.append(numerator / denominator)
    if not ratios:
        return {"median": None, "min": None, "max": None, "samples": [], "pairs": 0, "skipped": skipped}
    return {"median": statistics.median(ratios), "min": min(ratios), "max": max(ratios),
            "samples": ratios, "pairs": len(ratios), "skipped": skipped}


def compare_verifications(metric: str, reference: list[dict], blood: list[dict]):
    if len(reference) != len(blood):
        raise RuntimeError(f"{metric}: reference and Blood sample counts differ")
    for index, (ref, side) in enumerate(zip(reference, blood), 1):
        if ref != side:
            raise RuntimeError(
                f"{metric}: reference and Blood verified results differ on pair {index}:\n"
                f"reference={json.dumps(ref, ensure_ascii=False)[:1200]}\n"
                f"blood={json.dumps(side, ensure_ascii=False)[:1200]}"
            )


def _fmt_ms(value):
    return "n/a" if value is None else f"{value:.3f} ms"


def _fmt_mib(value):
    return "n/a" if value is None else f"{value / 1048576:.1f} MiB"


def _fmt_ratio(value):
    return "n/a" if value is None else f"{value:.3f}"


def _fmt_resource(stats, field_name, formatter):
    summary = stats[field_name]
    text = formatter(summary.get("median"))
    if summary.get("missing"):
        text += f" (missing {summary['missing']})"
    return text


def format_metric_summary(metric: str, summary: dict) -> str:
    ref = summary["reference"]
    blood = summary["blood"]
    ratio = summary["ratio_blood_over_reference"]
    lines = [f"\n{metric}:"]
    lines.append(
        f"  reference: median {_fmt_ms(ref['median_ms'])} "
        f"(p25 {_fmt_ms(ref['p25_ms'])}, p75 {_fmt_ms(ref['p75_ms'])}), "
        f"RSS {_fmt_resource(ref, 'peak_rss_bytes', _fmt_mib)}, "
        f"CPU {_fmt_resource(ref, 'cpu_ms', _fmt_ms)}"
    )
    lines.append(
        f"  blood:     median {_fmt_ms(blood['median_ms'])} "
        f"(p25 {_fmt_ms(blood['p25_ms'])}, p75 {_fmt_ms(blood['p75_ms'])}), "
        f"RSS {_fmt_resource(blood, 'peak_rss_bytes', _fmt_mib)}, "
        f"CPU {_fmt_resource(blood, 'cpu_ms', _fmt_ms)}"
    )
    lines.append(
        f"  paired ratio blood/reference (median): time {_fmt_ratio(ratio['ms'].get('median'))}, "
        f"RSS {_fmt_ratio(ratio['peak_rss_bytes'].get('median'))}, "
        f"CPU {_fmt_ratio(ratio['cpu_ms'].get('median'))}"
    )
    return "\n".join(lines)


def mcp_stdio():
    log_path = os.environ.get("PI_BENCH_MCP_LOG")
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "bench", "version": "1"}}
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            result = {"tools": [{
                "name": "echo", "description": "Echo a message",
                "inputSchema": {"type": "object", "properties": {"message": {"type": "string"}},
                                "required": ["message"]},
            }]}
        elif method == "tools/call":
            arguments = message.get("params", {}).get("arguments", {})
            text = "echo:" + str(arguments.get("message", ""))
            if log_path:
                with open(log_path, "a", encoding="utf-8") as log:
                    log.write(json.dumps({"method": method, "message": arguments.get("message")}) + "\n")
            result = {"content": [{"type": "text", "text": text}],
                      "structuredContent": {"text": text}, "isError": False}
        elif method == "ping":
            result = {}
        else:
            if request_id is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": request_id,
                                  "error": {"code": -32601, "message": f"Unknown method {method}"}}),
                      flush=True)
            continue
        if request_id is not None:
            print(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--blood", type=Path, default=DEFAULT_BLOOD)
    parser.add_argument("--reference-roam", type=Path, default=DEFAULT_REFERENCE_ROAM)
    parser.add_argument("--blood-roam", type=Path, default=DEFAULT_BLOOD_ROAM)
    parser.add_argument("--env-daemon", type=Path, default=DEFAULT_ENV_DAEMON,
                        help="pi-env executable used to allocate a PTY for the TUI benchmark")
    parser.add_argument("--node", default=shutil.which("node"))
    parser.add_argument("--metrics", default="all",
                        help=f"comma-separated metrics or all (default: all; choose from {', '.join(METRICS)})")
    parser.add_argument("--runs", type=int, default=10, help="paired measured runs per side (default: 10)")
    parser.add_argument("--warmup", type=int, default=2, help="warmup runs per side (default: 2)")
    parser.add_argument("--turns", type=int, default=6, help="sustained turns per session (default: 6)")
    parser.add_argument("--rpc-commands", type=int, default=40,
                        help="RPC command round trips per sample (default: 40)")
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds per process (default: 60)")
    parser.add_argument("--warm-cache", action="store_true",
                        help="share a temporary NODE_COMPILE_CACHE across reference processes")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG,
                        help="pinned model catalog to verify against nix/model-catalog.json")
    parser.add_argument("--skip-catalog-check", action="store_true",
                        help="skip verifying the pinned catalog and reference hydration (synthetic smoke only)")
    parser.add_argument("--json", type=Path, help="write the full result JSON here")
    args = parser.parse_args()

    if args.metrics.strip() == "all":
        selected = list(METRICS)
    else:
        selected = [name.strip() for name in args.metrics.split(",") if name.strip()]
        unknown = [name for name in selected if name not in METRICS]
        if unknown:
            parser.error(f"unknown metric(s): {', '.join(unknown)}")
        selected = [name for name in METRICS if name in selected]
    if not selected:
        parser.error("select at least one metric")
    if args.runs < 1 or args.warmup < int(args.warm_cache):
        parser.error("at least one run is required, plus at least one warmup with --warm-cache")
    if args.turns < 1 or args.rpc_commands < 1:
        parser.error("--turns and --rpc-commands must be at least 1")
    if args.node is None:
        parser.error("Node executable not found; pass --node")

    if not args.skip_catalog_check:
        try:
            verify_pinned_catalog(args.catalog, CATALOG_PIN)
            verify_reference_catalog(args.node, args.catalog)
        except (RuntimeError, OSError, ValueError) as error:
            parser.error(str(error))

    paths = {
        "reference": args.reference.resolve(),
        "blood": args.blood.resolve(),
        "reference_roam": args.reference_roam.resolve(),
        "blood_roam": args.blood_roam.resolve(),
        "env_daemon": args.env_daemon.resolve(),
    }
    if PI_METRICS.intersection(selected):
        for side, key in (("reference", "reference"), ("blood", "blood")):
            if not paths[key].is_file():
                parser.error(f"{side} CLI not found: {paths[key]}")
    if ROAM_METRICS.intersection(selected):
        for side, key in (("reference", "reference_roam"), ("blood", "blood_roam")):
            if not paths[key].is_file():
                parser.error(f"{side} Roam CLI not found: {paths[key]}")
    if "tui" in selected and not paths["env_daemon"].is_file():
        parser.error(f"pi-env daemon not found for TUI benchmark: {paths['env_daemon']}")

    commands = {
        "reference": {"pi": command_for(paths["reference"], args.node),
                      "roam": command_for(paths["reference_roam"], args.node)},
        "blood": {"pi": command_for(paths["blood"], args.node),
                  "roam": command_for(paths["blood_roam"], args.node)},
    }
    ctx = Context(commands=commands, node=args.node, env_daemon=paths["env_daemon"],
                  timeout=args.timeout, turns=args.turns, rpc_commands=args.rpc_commands,
                  script=Path(__file__).resolve())
    conditions = {
        **machine(args.node),
        "pi_version": PI_VERSION,
        "reference": str(paths["reference"]),
        "reference_command": commands["reference"]["pi"],
        "blood": str(paths["blood"]),
        "blood_command": commands["blood"]["pi"],
        "reference_roam": str(paths["reference_roam"]),
        "reference_roam_command": commands["reference"]["roam"],
        "blood_roam": str(paths["blood_roam"]),
        "blood_roam_command": commands["blood"]["roam"],
        "env_daemon": str(paths["env_daemon"]),
        "metrics": selected,
        "runs": args.runs,
        "warmup": args.warmup,
        "turns": args.turns,
        "rpc_commands": args.rpc_commands,
        "isolation": "fresh temp HOME, agent-dir, cwd, TMPDIR, XDG and Windows data dirs per sample; "
                     "deterministic system-only PATH; explicit PI_OFFLINE=1; no inherited provider/proxy env",
        "fixture_scope": "fresh loopback HTTP fixture server per sample",
        "node_compile_cache": "shared" if args.warm_cache else "default",
        "roam_offline_env": "PI_ROAM_MODEL_CATALOG=off",
        "catalog": str(args.catalog.resolve()),
        "catalog_checked": not args.skip_catalog_check,
        "catalog_hydration_checked": not args.skip_catalog_check,
        "order": "alternating reference/blood by round; warmups before measured rounds",
        "load_average_start": load_average(),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }

    # Preflight the binaries outside the timed samples so a missing or wrong build fails before the run.
    with tempfile.TemporaryDirectory(prefix="pi-bench-preflight-") as folder:
        root = Path(folder)
        env = clean_env(root)
        work = root / "work"
        work.mkdir()
        if PI_METRICS.intersection(selected):
            for side in ("reference", "blood"):
                preflight(commands[side]["pi"], cwd=work, env=env, timeout=args.timeout,
                          label=f"{side} pi")
        if ROAM_METRICS.intersection(selected):
            for side in ("reference", "blood"):
                preflight(commands[side]["roam"], cwd=work, env=env, timeout=args.timeout,
                          label=f"{side} pi-roam")

    results = {
        "fixture": {"kind": "loopback HTTP SSE, openai-completions", "model": "echo",
                    "prompts": {"turn": PROMPT, "tools": TOOL_PROMPT, "mcp": MCP_PROMPT,
                                "tui": TUI_PROMPT, "persistence": [PERSIST_FIRST, PERSIST_SECOND]}},
        "conditions": conditions,
        "metrics": {metric: {"reference": [], "blood": []} for metric in selected},
        "summary": {},
    }
    print(f"platform: {conditions['platform']} ({conditions['machine']})")
    print(f"cpu: {conditions['cpu']} ({conditions['cpu_count']} logical CPUs)")
    print(f"node: {conditions['node']}  python: {conditions['python']}")
    print(f"reference: {paths['reference']} (Pi {PI_VERSION}, compile cache: {conditions['node_compile_cache']})")
    print(f"blood: {paths['blood']} (Blood Pi {PI_VERSION})")
    if ROAM_METRICS.intersection(selected):
        print(f"reference roam: {paths['reference_roam']}  blood roam: {paths['blood_roam']}")
    print(f"metrics: {', '.join(selected)}; runs: {args.runs} paired; warmup: {args.warmup} per side; alternating order")
    print(f"load average: start {conditions['load_average_start']}")

    with tempfile.TemporaryDirectory(prefix="pi-bench-cache-") as cache_root:
        cache = Path(cache_root) if args.warm_cache else None
        for metric in selected:
            for _ in range(args.warmup):
                for side in ("reference", "blood"):
                    one(ctx, side, metric, cache, args)
            for round_index in range(args.runs):
                order = ("reference", "blood") if round_index % 2 == 0 else ("blood", "reference")
                for side in order:
                    sample = one(ctx, side, metric, cache, args)
                    results["metrics"][metric][side].append(sample.as_dict())
            compare_verifications(
                metric,
                [item["verification"] for item in results["metrics"][metric]["reference"]],
                [item["verification"] for item in results["metrics"][metric]["blood"]],
            )

    conditions["load_average_end"] = load_average()
    print(f"load average: end {conditions['load_average_end']}")
    for metric in selected:
        raw = {side: results["metrics"][metric][side] for side in ("reference", "blood")}
        reference_samples = [Sample(**item) for item in raw["reference"]]
        blood_samples = [Sample(**item) for item in raw["blood"]]
        summary = {
            "reference": summarize_samples(reference_samples),
            "blood": summarize_samples(blood_samples),
            "ratio_blood_over_reference": {
                "ms": ratio_summary(reference_samples, blood_samples, "ms"),
                "peak_rss_bytes": ratio_summary(reference_samples, blood_samples, "peak_rss_bytes"),
                "cpu_ms": ratio_summary(reference_samples, blood_samples, "cpu_ms"),
            },
        }
        results["summary"][metric] = summary
        print(format_metric_summary(metric, summary))

    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == [MCP_STDIO_FLAG]:
        mcp_stdio()
        raise SystemExit(0)
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.SubprocessError, OSError, KeyError, ValueError) as error:
        print(f"benchmarks: {error}", file=sys.stderr)
        raise SystemExit(1)
