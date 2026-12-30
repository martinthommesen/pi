"""Paired offline CLI latency benchmark: original Pi (Node) against native Blood Pi.

Both CLIs run against one loopback OpenAI-compatible fixture with a fresh temporary
HOME, agent directory, working directory and temp directory for every sample.
No user configuration or credentials are read, and no network service other
than the loopback fixture is contacted.

Metrics:
  startup  `--version` process startup to exit
  turn     `--offline --no-session --no-tools -p "Reply with exactly: ok"` through one
           streamed model answer, verified to return `ok` with no tools offered

Usage from the repository root (or any directory):
  python3 blood/scripts/cli_latency.py \
      --reference packages/coding-agent/dist/bundle/cli.js \
      --blood blood/bin/pi

The original reference is built from this checkout with:
  npm ci --ignore-scripts
  npm run hydrate:model-data   # or reuse packages/ai/src/providers/data
  npm run build:offline
The Blood executable is built with `python3 blood/scripts/check.py` using Blood 0.0.26.
"""
from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOOD = Path(__file__).resolve().parents[1]
DEFAULT_REFERENCE = ROOT / "packages" / "coding-agent" / "dist" / "bundle" / "cli.js"
DEFAULT_BLOOD = BLOOD / "bin" / ("pi.exe" if os.name == "nt" else "pi")
PI_VERSION = json.loads((ROOT / "packages/coding-agent/package.json").read_text(encoding="utf-8"))["version"]
KEY = "bench-local-only-credential"
PROMPT = "Reply with exactly: ok"
EXPECTED = "ok\n"


def event(delta=None, finish=None, **fields):
    data = {"id": "bench", "model": "echo", "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **fields}
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


def answer(text: str) -> str:
    return (event({"role": "assistant"}) + event({"content": text[:2]}) + event({"content": text[2:]}) +
            event(finish="stop", usage={"prompt_tokens": 14, "completion_tokens": 7, "total_tokens": 21}) +
            "data: [DONE]\n\n")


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
        payload = answer("ok").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            for i in range(0, len(payload), 61):
                self.wfile.write(payload[i:i + 61])
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


@contextlib.contextmanager
def fixture():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    server.requests = []
    server.lock = threading.Lock()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def configure(root: Path, server: http.server.ThreadingHTTPServer):
    agent = root / "agent"
    work = root / "work"
    agent.mkdir()
    work.mkdir()
    url = f"http://127.0.0.1:{server.server_port}/v1"
    (agent / "models.json").write_text(json.dumps({"providers": {"fixture": {
        "api": "openai-completions", "baseUrl": url, "apiKey": KEY,
        "models": [{"id": "echo", "input": ["text"]}],
    }}}), encoding="utf-8")
    (agent / "settings.json").write_text(json.dumps({
        "defaultProvider": "fixture", "defaultModel": "echo", "retry": {"maxRetries": 0},
    }), encoding="utf-8")
    return agent, work


def clean_env(root: Path, node_compile_cache: Path | None):
    home = root / "home"
    tmp = root / "tmp"
    xdg = root / "xdg"
    for path in (home, tmp, xdg / "config", xdg / "data", xdg / "state", xdg / "cache"):
        path.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "TMPDIR": str(tmp),
        "TMP": str(tmp),
        "TEMP": str(tmp),
        "XDG_CONFIG_HOME": str(xdg / "config"),
        "XDG_DATA_HOME": str(xdg / "data"),
        "XDG_STATE_HOME": str(xdg / "state"),
        "XDG_CACHE_HOME": str(xdg / "cache"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "NO_PROXY": "127.0.0.1,localhost,::1",
        "no_proxy": "127.0.0.1,localhost,::1",
    }
    for name in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "OS"):
        if name in os.environ:
            env[name] = os.environ[name]
    if node_compile_cache is not None:
        node_compile_cache.mkdir(exist_ok=True)
        env["NODE_COMPILE_CACHE"] = str(node_compile_cache)
    return env


def command_for(path: Path, node: str):
    if path.suffix in (".js", ".mjs", ".cjs"):
        return [node, str(path)]
    return [str(path)]


def version(command: list[str], env: dict[str, str], cwd: Path, timeout: float):
    started = time.perf_counter_ns()
    result = subprocess.run(command + ["--version"], cwd=cwd, env=env, capture_output=True,
                            text=True, timeout=timeout)
    elapsed = time.perf_counter_ns() - started
    if result.returncode != 0:
        raise RuntimeError(f"version failed ({result.returncode}): {result.stderr[-1000:]}")
    if result.stdout.strip() != PI_VERSION:
        raise RuntimeError(f"unexpected version output {result.stdout!r}")
    if KEY in result.stdout + result.stderr:
        raise RuntimeError("credential leaked in version output")
    return elapsed


def turn(command: list[str], env: dict[str, str], cwd: Path, agent: Path, server, timeout: float):
    args = command + ["--agent-dir", str(agent), "--offline", "--no-session", "--no-tools", "-p", PROMPT]
    started = time.perf_counter_ns()
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    elapsed = time.perf_counter_ns() - started
    if result.returncode != 0:
        raise RuntimeError(f"turn failed ({result.returncode}): {result.stderr[-1500:]}\n{result.stdout[-500:]}")
    if result.stdout != EXPECTED:
        raise RuntimeError(f"unexpected turn output {result.stdout!r}")
    if KEY in result.stdout + result.stderr:
        raise RuntimeError("credential leaked in turn output")
    with server.lock:
        requests = list(server.requests)
    if len(requests) != 1:
        raise RuntimeError(f"expected one provider request, got {len(requests)}")
    request = requests[0]
    if request["path"] != "/v1/chat/completions":
        raise RuntimeError(f"unexpected provider path {request['path']!r}")
    body = request["body"]
    if not isinstance(body, dict) or body.get("model") != "echo":
        raise RuntimeError(f"unexpected provider model in {body!r}")
    if body.get("tools"):
        raise RuntimeError("tools were offered with --no-tools")
    if request["headers"].get("authorization") != f"Bearer {KEY}":
        raise RuntimeError("provider request did not use the loopback fixture credential")
    users = [message.get("content") for message in body.get("messages", []) if message.get("role") == "user"]
    if users != [PROMPT] and users != [[{"type": "text", "text": PROMPT}]]:
        raise RuntimeError(f"unexpected user message from {command}: {users!r}")
    return elapsed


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
        "samples_ms": samples,
        "median_ms": statistics.median(samples),
        "mean_ms": statistics.mean(samples),
        "min_ms": min(samples),
        "max_ms": max(samples),
        "p25_ms": percentile(samples, 0.25),
        "p75_ms": percentile(samples, 0.75),
        "stdev_ms": statistics.stdev(samples) if len(samples) > 1 else 0.0,
    }


def one(side: str, metric: str, command: list[str], server, timeout: float, cache: Path | None) -> float:
    with tempfile.TemporaryDirectory(prefix=f"pi-cli-bench-{side}-{metric}-") as folder:
        root = Path(folder)
        agent, work = configure(root, server)
        env = clean_env(root, cache if side == "reference" else None)
        with server.lock:
            server.requests.clear()
        if metric == "startup":
            elapsed = version(command, env, work, timeout)
            with server.lock:
                if server.requests:
                    raise RuntimeError("startup contacted the provider")
        else:
            elapsed = turn(command, env, work, agent, server, timeout)
            if list((root / "agent").rglob("*.jsonl")):
                raise RuntimeError("--no-session wrote a session file")
        return elapsed / 1_000_000


def machine(node: str) -> dict:
    cpu = platform.processor() or ""
    try:
        if sys.platform == "darwin":
            cpu = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu or platform.machine(),
        "cpu_count": os.cpu_count(),
        "python": sys.version.split()[0],
        "node": subprocess.check_output([node, "--version"], text=True, timeout=5).strip(),
    }


def load_average():
    try:
        return list(os.getloadavg())
    except (AttributeError, OSError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE,
                        help="reference CLI executable or built dist bundle (default: packages/coding-agent/dist/bundle/cli.js)")
    parser.add_argument("--blood", type=Path, default=DEFAULT_BLOOD, help="Blood pi executable (default: blood/bin/pi)")
    parser.add_argument("--node", default=shutil.which("node"), help="Node executable for a .js reference CLI")
    parser.add_argument("--warm-cache", action="store_true",
                        help="share a temporary NODE_COMPILE_CACHE across the reference processes")
    parser.add_argument("--runs", type=int, default=20, help="paired measured runs per side (default: 20)")
    parser.add_argument("--warmup", type=int, default=3, help="warmup runs per side (default: 3)")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds per CLI process (default: 30)")
    parser.add_argument("--json", type=Path, help="write the full result JSON here")
    args = parser.parse_args()

    reference = args.reference.resolve()
    blood = args.blood.resolve()
    if not reference.is_file():
        parser.error(f"reference CLI not found: {reference}")
    if not blood.is_file():
        parser.error(f"Blood CLI not found: {blood}")
    if args.node is None:
        parser.error("Node executable not found; pass --node")
    if args.runs < 1 or args.warmup < int(args.warm_cache):
        parser.error("at least one run is required, plus at least one warmup with --warm-cache")

    commands = {"reference": command_for(reference, args.node), "blood": [str(blood)]}
    results = {
        "fixture": {"kind": "loopback HTTP SSE, openai-completions", "model": "echo", "prompt": PROMPT},
        "conditions": {
            **machine(args.node),
            "pi_version": PI_VERSION,
            "reference": str(reference),
            "reference_command": commands["reference"],
            "blood": str(blood),
            "blood_command": commands["blood"],
            "runs": args.runs,
            "warmup": args.warmup,
            "isolation": "fresh temp HOME, agent-dir, cwd, TMPDIR and XDG dirs per sample; no inherited PI_*/provider/proxy env",
            "node_compile_cache": "shared" if args.warm_cache else "default",
            "order": "alternating reference/blood by round; warmups before measured rounds",
            "load_average_start": load_average(),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        },
        "metrics": {"startup": {"reference": [], "blood": []}, "turn": {"reference": [], "blood": []}},
    }

    with fixture() as server, tempfile.TemporaryDirectory(prefix="pi-cli-cache-") as cache_root:
        cache = Path(cache_root) if args.warm_cache else None
        for metric in ("startup", "turn"):
            for _ in range(args.warmup):
                for side in ("reference", "blood"):
                    one(side, metric, commands[side], server, args.timeout, cache)
            for round_index in range(args.runs):
                order = ("reference", "blood") if round_index % 2 == 0 else ("blood", "reference")
                for side in order:
                    results["metrics"][metric][side].append(
                        one(side, metric, commands[side], server, args.timeout, cache)
                    )

    results["conditions"]["load_average_end"] = load_average()
    summary = {"conditions": results["conditions"], "fixture": results["fixture"], "metrics": {}}
    print(f"platform: {results['conditions']['platform']} ({results['conditions']['machine']})")
    print(f"cpu: {results['conditions']['cpu']} ({results['conditions']['cpu_count']} logical CPUs)")
    print(f"node: {results['conditions']['node']}  python: {results['conditions']['python']}")
    print(f"reference: {reference} (Pi {PI_VERSION}, compile cache: {results['conditions']['node_compile_cache']})")
    print(f"blood: {blood} (Blood Pi {PI_VERSION})")
    print(f"fixture: {results['fixture']['kind']}; model {results['fixture']['model']}; prompt {PROMPT!r}")
    print(f"runs: {args.runs} paired per metric; warmup: {args.warmup} per side; alternating order")
    print(f"load average: start {results['conditions']['load_average_start']}, end {results['conditions']['load_average_end']}")
    for metric in ("startup", "turn"):
        stats = {side: summarize(results["metrics"][metric][side]) for side in ("reference", "blood")}
        ratios = [b / r for r, b in zip(results["metrics"][metric]["reference"], results["metrics"][metric]["blood"])]
        summary["metrics"][metric] = {
            "reference": stats["reference"],
            "blood": stats["blood"],
            "ratio_blood_over_reference": {
                "median": statistics.median(ratios),
                "min": min(ratios),
                "max": max(ratios),
                "samples": ratios,
            },
        }
        print(f"\n{metric} (ms):")
        print(f"  reference: median {stats['reference']['median_ms']:.3f}, "
              f"min {stats['reference']['min_ms']:.3f}, max {stats['reference']['max_ms']:.3f}, "
              f"p25 {stats['reference']['p25_ms']:.3f}, p75 {stats['reference']['p75_ms']:.3f}, "
              f"stdev {stats['reference']['stdev_ms']:.3f}")
        print(f"  blood:     median {stats['blood']['median_ms']:.3f}, "
              f"min {stats['blood']['min_ms']:.3f}, max {stats['blood']['max_ms']:.3f}, "
              f"p25 {stats['blood']['p25_ms']:.3f}, p75 {stats['blood']['p75_ms']:.3f}, "
              f"stdev {stats['blood']['stdev_ms']:.3f}")
        print(f"  paired ratio blood/reference: median {statistics.median(ratios):.3f}, "
              f"min {min(ratios):.3f}, max {max(ratios):.3f}")
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.SubprocessError, OSError) as error:
        print(f"cli_latency: {error}", file=sys.stderr)
        raise SystemExit(1)
