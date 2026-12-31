"""Paired offline CLI latency benchmark: original Pi (Node) against native Blood Pi.

Both CLIs run against one loopback OpenAI-compatible fixture with a fresh temporary
HOME, agent directory, working directory and temp directory for every sample.
No user configuration or credentials are read, and no network service other
than the loopback fixture is contacted.

Metrics:
  startup  `--version` process startup to exit
  turn     `--offline --no-session --no-tools -p "Reply with exactly: ok"` through one
           streamed model answer, verified to return `ok` with no tools offered

This is the minimal startup/turn pair; `benchmarks.py` extends it with sustained turns,
tools, TUI, RPC, persistence, MCP, Roam and per-sample memory/CPU measurements.

Usage from the repository root (or any directory):
  python3 blood/scripts/cli_latency.py \
      --reference packages/coding-agent/dist/bundle/cli.js \
      --blood blood/bin/pi

The original reference is built from this checkout with the pinned catalog:
  npm ci --ignore-scripts
  python3 blood/scripts/catalog.py
  node packages/ai/scripts/hydrate-model-catalog.ts blood/bin/pi-models.json
  npm run build:offline
The Blood executable is built with `python3 blood/scripts/check.py` using Blood 0.0.26.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from bench_common import (CATALOG_PIN, DEFAULT_BLOOD, DEFAULT_CATALOG, DEFAULT_REFERENCE, KEY, PI_VERSION,
                          clean_env, command_for, configure, fixture, load_average, machine, percentile,
                          verify_pinned_catalog, verify_reference_catalog)

PROMPT = "Reply with exactly: ok"
EXPECTED = "ok\n"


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
    if KEY in result.stdout + result.stderr:
        raise RuntimeError("credential leaked in turn output")
    if result.stdout != EXPECTED:
        raise RuntimeError(f"unexpected turn output {result.stdout!r}")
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


def one(side: str, metric: str, command: list[str], timeout: float, cache: Path | None) -> float:
    with tempfile.TemporaryDirectory(prefix=f"pi-cli-bench-{side}-{metric}-") as folder, fixture() as server:
        root = Path(folder)
        agent, work = configure(root, server)
        env = clean_env(root, cache if side == "reference" else None)
        if metric == "startup":
            elapsed = version(command, env, work, timeout)
            if list(server.requests):
                raise RuntimeError("startup contacted the provider")
        else:
            elapsed = turn(command, env, work, agent, server, timeout)
            if list(root.rglob("*.jsonl")):
                raise RuntimeError("--no-session wrote a session file")
        return elapsed / 1_000_000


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
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG,
                        help="pinned model catalog to verify against nix/model-catalog.json")
    parser.add_argument("--skip-catalog-check", action="store_true",
                        help="skip verifying the pinned catalog and reference hydration (synthetic smoke only)")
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
    if not args.skip_catalog_check:
        try:
            verify_pinned_catalog(args.catalog, CATALOG_PIN)
            verify_reference_catalog(args.node, args.catalog)
        except (RuntimeError, OSError, ValueError) as error:
            parser.error(str(error))

    commands = {"reference": command_for(reference, args.node), "blood": command_for(blood, args.node)}
    results = {
        "fixture": {"kind": "loopback HTTP SSE, openai-completions", "model": "echo", "prompt": PROMPT},
        "conditions": {
            **machine(args.node),
            "pi_version": PI_VERSION,
            "reference": str(reference),
            "reference_command": commands["reference"],
            "blood": str(blood),
            "blood_command": commands["blood"],
            "catalog": str(args.catalog.resolve()),
            "catalog_checked": not args.skip_catalog_check,
            "catalog_hydration_checked": not args.skip_catalog_check,
            "runs": args.runs,
            "warmup": args.warmup,
            "isolation": "fresh temp HOME, agent-dir, cwd, TMPDIR, XDG and Windows data dirs per sample; "
                         "deterministic system-only PATH; explicit PI_OFFLINE=1; no inherited provider/proxy env",
            "fixture_scope": "fresh loopback HTTP fixture server per sample",
            "node_compile_cache": "shared" if args.warm_cache else "default",
            "order": "alternating reference/blood by round; warmups before measured rounds",
            "load_average_start": load_average(),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        },
        "metrics": {"startup": {"reference": [], "blood": []}, "turn": {"reference": [], "blood": []}},
    }

    with tempfile.TemporaryDirectory(prefix="pi-cli-cache-") as cache_root:
        cache = Path(cache_root) if args.warm_cache else None
        for metric in ("startup", "turn"):
            for _ in range(args.warmup):
                for side in ("reference", "blood"):
                    one(side, metric, commands[side], args.timeout, cache)
            for round_index in range(args.runs):
                order = ("reference", "blood") if round_index % 2 == 0 else ("blood", "reference")
                for side in order:
                    results["metrics"][metric][side].append(
                        one(side, metric, commands[side], args.timeout, cache)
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
    def latency_summary(samples):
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

    for metric in ("startup", "turn"):
        stats = {side: latency_summary(results["metrics"][metric][side]) for side in ("reference", "blood")}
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
