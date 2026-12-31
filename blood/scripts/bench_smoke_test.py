"""Smoke and failure checks for the paired offline benchmarks.

Default run checks measurement helpers, zero-denominator/missing-measurement handling, catalog
hydration failure, process-tree timeout cleanup, synthetic CLI success/failure checks and the
cli_latency regression. With --real it also requires all 10 workloads (including Roam), runs one
paired sample of each, runs cli_latency, and checks pi-env PTY process cleanup.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bench_common  # noqa: E402
import benchmarks  # noqa: E402

BENCHMARKS = HERE / "benchmarks.py"
CLI_LATENCY = HERE / "cli_latency.py"
KEY = bench_common.KEY
PI_VERSION = bench_common.PI_VERSION
NODE = None


def node_command():
    node = NODE or shutil.which("node")
    if node is None:
        raise RuntimeError("Node is required for the smoke checks")
    return node


def fake_cli(folder: Path, name: str, mode: str) -> Path:
    path = folder / f"{name}.js"
    source = f"""#!/usr/bin/env node
const fs = require('fs');
const path = require('path');
const http = require('http');
const args = process.argv.slice(2);
const mode = {json.dumps(mode)};
if (args.includes('--version')) {{
  console.log(mode === 'wrong_version' ? '0.0.0' : {json.dumps(PI_VERSION)});
  process.exit(0);
}}
const agent = args[args.indexOf('--agent-dir') + 1];
const models = JSON.parse(fs.readFileSync(path.join(agent, 'models.json'), 'utf8'));
const provider = models.providers.fixture;
const prompt = args[args.length - 1];
if (mode === 'silent') {{ console.log('ok'); process.exit(0); }}
const body = JSON.stringify({{ model: 'echo', stream: true,
  messages: [{{ role: 'user', content: prompt }}] }});
const req = http.request(provider.baseUrl + '/chat/completions', {{
  method: 'POST',
  headers: {{ 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + provider.apiKey }},
}}, (res) => {{
  res.resume();
  res.on('end', () => {{
    if (mode === 'wrong') console.log('WRONG');
    else if (mode === 'leak') console.log('ok ' + provider.apiKey);
    else console.log('ok');
  }});
}});
req.on('error', (error) => {{ console.error(error.message); process.exit(1); }});
req.end(body);
"""
    path.write_text(source, encoding="utf-8")
    return path


def run_bench(folder: Path, *args, expect_success=True, timeout=120):
    node = node_command()
    command = [sys.executable, str(BENCHMARKS), "--node", node, "--skip-catalog-check",
               "--runs", "1", "--warmup", "0", "--timeout", "30", *args]
    result = subprocess.run(command, cwd=str(folder), capture_output=True, text=True, timeout=timeout)
    if expect_success and result.returncode != 0:
        raise AssertionError(f"benchmark failed unexpectedly ({result.returncode}):\n"
                             f"{result.stdout[-1500:]}\n{result.stderr[-1500:]}")
    if not expect_success and result.returncode == 0:
        raise AssertionError(f"benchmark succeeded unexpectedly:\n{result.stdout[-1500:]}")
    return result


def wait_pid_dead(pid: int, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not bench_common.pid_alive(pid):
            return
        time.sleep(0.05)
    raise AssertionError(f"process {pid} is still alive after {timeout}s")


def synthetic(folder: Path):
    ok = fake_cli(folder, "ok", "ok")
    wrong = fake_cli(folder, "wrong", "wrong")
    leak = fake_cli(folder, "leak", "leak")
    silent = fake_cli(folder, "silent", "silent")
    wrong_version = fake_cli(folder, "wrong-version", "wrong_version")

    output = folder / "result.json"
    result = run_bench(folder, "--metrics", "startup,turn", "--reference", str(ok),
                       "--blood", str(ok), "--json", str(output))
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["conditions"]["metrics"] == ["startup", "turn"], data["conditions"]["metrics"]
    for metric in ("startup", "turn"):
        assert len(data["metrics"][metric]["reference"]) == 1
        assert len(data["metrics"][metric]["blood"]) == 1
        assert data["summary"][metric]["reference"]["median_ms"] > 0
        assert data["summary"][metric]["blood"]["median_ms"] > 0
        assert data["summary"][metric]["reference"]["peak_rss_bytes"]["median"] > 0
    assert KEY not in result.stdout + result.stderr + output.read_text(encoding="utf-8")

    failure = run_bench(folder, "--metrics", "turn", "--reference", str(wrong),
                        "--blood", str(ok), expect_success=False)
    assert "unexpected output" in failure.stderr, failure.stderr
    failure = run_bench(folder, "--metrics", "turn", "--reference", str(ok),
                        "--blood", str(leak), expect_success=False)
    assert "credential leaked" in failure.stderr, failure.stderr
    failure = run_bench(folder, "--metrics", "turn", "--reference", str(ok),
                        "--blood", str(silent), expect_success=False)
    assert "expected one provider request" in failure.stderr, failure.stderr
    failure = run_bench(folder, "--metrics", "startup", "--reference", str(wrong_version),
                        "--blood", str(ok), expect_success=False)
    assert "unexpected version" in failure.stderr, failure.stderr
    failure = run_bench(folder, "--metrics", "turn", "--reference", str(ok),
                        "--blood", str(ok), "--metrics", "nope", expect_success=False)
    assert "unknown metric" in failure.stderr, failure.stderr

    # cli_latency regression: same synthetic CLI, original JSON keys, and a failure check.
    latency_output = folder / "latency.json"
    latency = subprocess.run(
        [sys.executable, str(CLI_LATENCY), "--node", node_command(), "--skip-catalog-check",
         "--runs", "1", "--warmup", "0", "--reference", str(ok), "--blood", str(ok),
         "--json", str(latency_output)],
        cwd=str(folder), capture_output=True, text=True, timeout=120,
    )
    assert latency.returncode == 0, latency.stdout[-1500:] + latency.stderr[-1500:]
    latency_data = json.loads(latency_output.read_text(encoding="utf-8"))
    for metric in ("startup", "turn"):
        assert len(latency_data["metrics"][metric]["reference"]["samples_ms"]) == 1
        assert len(latency_data["metrics"][metric]["blood"]["samples_ms"]) == 1
        assert "ratio_blood_over_reference" in latency_data["metrics"][metric]
    assert KEY not in latency.stdout + latency.stderr + latency_output.read_text(encoding="utf-8")
    latency_failure = subprocess.run(
        [sys.executable, str(CLI_LATENCY), "--node", node_command(), "--skip-catalog-check",
         "--runs", "1", "--warmup", "0", "--reference", str(wrong), "--blood", str(ok)],
        cwd=str(folder), capture_output=True, text=True, timeout=120,
    )
    assert latency_failure.returncode != 0, latency_failure.stdout
    assert "unexpected turn output" in latency_failure.stderr, latency_failure.stderr
    print("Verified synthetic paired startup/turn, cli_latency and failure checks", flush=True)


def helpers(folder: Path):
    missing = folder / "missing.json"
    try:
        bench_common.verify_pinned_catalog(missing, bench_common.CATALOG_PIN)
    except RuntimeError as error:
        assert "Pinned model catalog not found" in str(error)
    else:
        raise AssertionError("missing catalog was accepted")
    fake_catalog = folder / "catalog.json"
    fake_catalog.write_text("{}\n", encoding="utf-8")
    try:
        bench_common.verify_pinned_catalog(fake_catalog, bench_common.CATALOG_PIN)
    except RuntimeError as error:
        assert "does not match the repository pin" in str(error)
    else:
        raise AssertionError("mismatched catalog was accepted")
    try:
        bench_common.verify_reference_catalog(node_command(), fake_catalog)
    except RuntimeError as error:
        assert "Reference model data does not match the pinned catalog hydration" in str(error)
    else:
        raise AssertionError("invalid reference hydration was accepted")

    work = folder / "work"
    work.mkdir(exist_ok=True)
    env = bench_common.clean_env(folder / "envroot")
    run = bench_common.run_process([sys.executable, "-c", "print('ok')"], cwd=work, env=env, timeout=10)
    assert run.returncode == 0 and run.stdout.strip() == "ok", run
    assert run.ms > 0 and run.peak_rss_bytes is not None and run.peak_rss_bytes > 0, run
    assert run.cpu_ms is not None and run.cpu_ms >= 0, run
    try:
        bench_common.run_process([sys.executable, "-c", "import time; time.sleep(5)"],
                                 cwd=work, env=env, timeout=0.2, label="sleep")
    except RuntimeError as error:
        assert "timed out" in str(error)
    else:
        raise AssertionError("timeout was not reported")

    # Timeout must kill the process tree, not only the direct child.
    child_script = folder / "spawn_child.py"
    child_script.write_text(
        "import subprocess, sys, time\n"
        "pidfile = sys.argv[1]\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open(pidfile, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    pidfile = folder / "child.pid"
    try:
        bench_common.run_process([sys.executable, str(child_script), str(pidfile)],
                                 cwd=work, env=env, timeout=5.0, label="child timeout")
    except RuntimeError as error:
        assert "timed out" in str(error)
    else:
        raise AssertionError("child timeout was not reported")
    assert pidfile.is_file(), "child pid was not written"
    wait_pid_dead(int(pidfile.read_text(encoding="utf-8")))

    # RpcClient timeout must clean up the whole process group/job.
    rpc_script = folder / "hang_rpc.py"
    rpc_script.write_text(
        "import subprocess, sys, time\n"
        "pidfile = sys.argv[1]\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open(pidfile, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    rpc_pidfile = folder / "rpc-child.pid"
    client = benchmarks.RpcClient([sys.executable, str(rpc_script), str(rpc_pidfile)],
                                  cwd=work, env=env, label="hang rpc")
    try:
        deadline = time.monotonic() + 10
        while not rpc_pidfile.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert rpc_pidfile.is_file(), "RPC child pid was not written"
        key = client.send("get_state")
        try:
            client.wait_response(key, 0.5)
        except RuntimeError as error:
            assert "timed out" in str(error), error
        else:
            raise AssertionError("RpcClient timeout was not reported")
    finally:
        client.kill()
    wait_pid_dead(int(rpc_pidfile.read_text(encoding="utf-8")))

    # sample_roam timeout must clean up the fake server's process tree too.
    roam_pidfile = folder / "roam-child.pid"
    fake_roam = folder / "hang_roam.js"
    fake_roam.write_text(
        f"""#!/usr/bin/env node
const fs = require('fs');
const {{ spawn }} = require('child_process');
if (process.argv.includes('--version')) {{ console.log({json.dumps(PI_VERSION)}); process.exit(0); }}
const child = spawn(process.execPath, ['-e', 'setInterval(() => {{}}, 1000)'], {{ stdio: 'ignore' }});
fs.writeFileSync({json.dumps(str(roam_pidfile))}, String(child.pid));
setInterval(() => {{}}, 1000);
""",
        encoding="utf-8",
    )
    failure = run_bench(folder, "--metrics", "roam", "--reference-roam", str(fake_roam),
                        "--blood-roam", str(fake_roam), "--timeout", "5", expect_success=False)
    assert "did not become ready" in failure.stderr or "timed out" in failure.stderr, failure.stderr
    assert roam_pidfile.is_file(), "Roam child pid was not written"
    wait_pid_dead(int(roam_pidfile.read_text(encoding="utf-8")))

    sampler = bench_common.ProcessSampler(os.getpid(), 0.02).start()
    try:
        time.sleep(0.08)
    finally:
        sampler.stop()
    assert sampler.peak_rss_bytes is not None and sampler.peak_rss_bytes > 0, sampler.__dict__
    assert sampler.max_cpu_ms is not None and sampler.max_cpu_ms >= 0, sampler.__dict__
    missing_sampler = bench_common.ProcessSampler(2_000_000_000, 0.02).start()
    try:
        time.sleep(0.04)
    finally:
        missing_sampler.stop()
    assert missing_sampler.peak_rss_bytes is None and missing_sampler.max_cpu_ms is None, missing_sampler.__dict__

    session_dir = folder / "sessions"
    session_dir.mkdir(exist_ok=True)
    (session_dir / "unexpected.jsonl").write_text("{}\n", encoding="utf-8")
    try:
        benchmarks.verify_no_session_files(session_dir, "smoke")
    except RuntimeError as error:
        assert "unexpected session files" in str(error)
    else:
        raise AssertionError("unexpected session file was accepted")
    good_request = {"path": "/v1/chat/completions",
                    "headers": {"authorization": f"Bearer {KEY}"},
                    "body": {"model": "echo", "messages": []}}
    benchmarks.verify_request(good_request, label="smoke")
    for field, value in (("path", "/wrong"), ("headers", {}),
                         ("body", {"model": "other", "messages": []})):
        broken = dict(good_request)
        broken[field] = value
        try:
            benchmarks.verify_request(broken, label="smoke")
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"bad request {field} was accepted")

    # Missing measurements are null, not zero; zero denominators are skipped; formatting never crashes.
    missing_sample = benchmarks.Sample(10.0, None, None, details={}, verification={})
    missing_summary = benchmarks.summarize_samples([missing_sample])
    assert missing_summary["peak_rss_bytes"]["median"] is None
    assert missing_summary["peak_rss_bytes"]["missing"] == 1
    assert missing_summary["peak_rss_bytes"]["measured"] == 0
    assert missing_summary["cpu_ms"]["median"] is None
    zero_ratio = benchmarks.ratio_summary([benchmarks.Sample(1.0, 0, 0)],
                                          [benchmarks.Sample(1.0, 5, 5)], "peak_rss_bytes")
    assert zero_ratio["median"] is None and zero_ratio["pairs"] == 0 and zero_ratio["skipped"] == 1
    mixed_ratio = benchmarks.ratio_summary(
        [benchmarks.Sample(1.0, 100, 10), benchmarks.Sample(1.0, 0, 0), benchmarks.Sample(1.0, None, None)],
        [benchmarks.Sample(1.0, 50, 5), benchmarks.Sample(1.0, 20, 2), benchmarks.Sample(1.0, 30, 3)],
        "peak_rss_bytes",
    )
    assert mixed_ratio["pairs"] == 1 and mixed_ratio["skipped"] == 2 and mixed_ratio["median"] == 0.5
    formatted = benchmarks.format_metric_summary("missing", {
        "reference": missing_summary,
        "blood": missing_summary,
        "ratio_blood_over_reference": {
            "ms": benchmarks.ratio_summary([missing_sample], [missing_sample], "ms"),
            "peak_rss_bytes": zero_ratio,
            "cpu_ms": zero_ratio,
        },
    })
    assert "n/a" in formatted and "missing 1" in formatted, formatted

    # Negative cases for session parsing/order, tool-call association and path comparison.
    malformed = folder / "malformed.jsonl"
    malformed.write_text("{not json}\n", encoding="utf-8")
    try:
        benchmarks.parse_jsonl(malformed, "smoke")
    except RuntimeError as error:
        assert "malformed JSONL" in str(error)
    else:
        raise AssertionError("malformed JSONL was accepted")
    try:
        benchmarks.verify_session_chain([
            {"type": "session", "version": 3, "id": "x"},
            {"type": "message", "id": "a", "parentId": None},
            {"type": "message", "id": "b", "parentId": None},
        ], "smoke")
    except RuntimeError as error:
        assert "does not follow" in str(error)
    else:
        raise AssertionError("broken session order was accepted")
    swapped = [
        benchmarks.user_message("use"),
        benchmarks.assistant_message([("t0", "write", {"path": "a"})]),
        benchmarks.tool_message("t1", "Successfully wrote a"),
    ]
    try:
        benchmarks.verify_tool_call_associations(swapped, "smoke")
    except RuntimeError as error:
        assert "does not match call" in str(error)
    else:
        raise AssertionError("swapped tool-call association was accepted")
    wrong_paths = benchmarks.expected_roam_paths()
    wrong_paths["cache"] = "<ROAM>/wrong"
    try:
        benchmarks.verify_expected_messages(benchmarks.expected_roam_paths(), wrong_paths, "smoke")
    except RuntimeError:
        pass
    else:
        raise AssertionError("wrong Roam paths were accepted")
    try:
        benchmarks.compare_verifications("smoke", [{"ok": True}], [{"ok": False}])
    except RuntimeError as error:
        assert "verified results differ" in str(error)
    else:
        raise AssertionError("cross-side verification mismatch was accepted")
    print("Verified catalog pin/hydration, measurement, cleanup, zero/missing and negative checks", flush=True)


def pty_cleanup(folder: Path):
    daemon = bench_common.DEFAULT_ENV_DAEMON
    if not daemon.is_file():
        raise AssertionError(f"pi-env daemon not found: {daemon}")
    folder.mkdir(parents=True, exist_ok=True)
    work = folder / "work"
    work.mkdir()
    env = bench_common.clean_env(folder / "env")
    pidfile = folder / "pty-child.pid"
    script = (
        "import subprocess, sys, time\n"
        "pidfile = sys.argv[1]\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open(pidfile, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    server = bench_common.EnvDaemon([str(daemon)], env=env, cwd=work, timeout=15)
    try:
        pty = server.open_pty(argv=[sys.executable, "-c", script, str(pidfile)],
                              cwd=work, env={"TERM": "xterm-256color"}, cols=80, rows=24)
        pty.wait_started(15)
        deadline = time.monotonic() + 10
        while not pidfile.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pidfile.is_file(), "PTY child pid was not written"
    finally:
        server.close()
    wait_pid_dead(int(pidfile.read_text(encoding="utf-8")))
    print("Verified pi-env PTY process-tree cleanup", flush=True)


def real(folder: Path):
    node = node_command()
    reference = bench_common.DEFAULT_REFERENCE
    blood = bench_common.DEFAULT_BLOOD
    daemon = bench_common.DEFAULT_ENV_DAEMON
    catalog = bench_common.DEFAULT_CATALOG
    reference_roam = bench_common.DEFAULT_REFERENCE_ROAM
    blood_roam = bench_common.DEFAULT_BLOOD_ROAM
    required = {
        "reference CLI": reference, "Blood CLI": blood, "pi-env": daemon,
        "pinned catalog": catalog, "reference Roam": reference_roam, "Blood Roam": blood_roam,
    }
    missing = [f"{label} ({path})" for label, path in required.items() if not path.is_file()]
    if missing:
        raise AssertionError("--real needs all built binaries and the pinned catalog; missing: " +
                             ", ".join(missing))
    metrics = list(benchmarks.METRICS)
    assert len(metrics) == 10
    output = folder / "real.json"
    command = [sys.executable, str(BENCHMARKS), "--node", node, "--metrics", ",".join(metrics),
               "--runs", "1", "--warmup", "0", "--timeout", "60", "--json", str(output)]
    result = subprocess.run(command, cwd=str(folder), capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise AssertionError(f"real benchmark smoke failed ({result.returncode}):\n"
                             f"{result.stdout[-2000:]}\n{result.stderr[-2000:]}")
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["conditions"]["metrics"] == metrics
    assert data["conditions"]["catalog_checked"] and data["conditions"]["catalog_hydration_checked"]
    for metric in metrics:
        assert len(data["metrics"][metric]["reference"]) == 1, metric
        assert len(data["metrics"][metric]["blood"]) == 1, metric
        assert data["summary"][metric]["reference"]["median_ms"] > 0, metric
        assert data["summary"][metric]["blood"]["median_ms"] > 0, metric
    assert KEY not in result.stdout + result.stderr + output.read_text(encoding="utf-8")

    latency_output = folder / "latency.json"
    latency = subprocess.run(
        [sys.executable, str(CLI_LATENCY), "--node", node, "--runs", "1", "--warmup", "0",
         "--json", str(latency_output)],
        cwd=str(folder), capture_output=True, text=True, timeout=300,
    )
    if latency.returncode != 0:
        raise AssertionError(f"real cli_latency regression failed ({latency.returncode}):\n"
                             f"{latency.stdout[-1500:]}\n{latency.stderr[-1500:]}")
    latency_data = json.loads(latency_output.read_text(encoding="utf-8"))
    assert latency_data["conditions"]["catalog_checked"]
    assert latency_data["conditions"]["catalog_hydration_checked"]
    for metric in ("startup", "turn"):
        assert len(latency_data["metrics"][metric]["reference"]["samples_ms"]) == 1
        assert len(latency_data["metrics"][metric]["blood"]["samples_ms"]) == 1
        assert "ratio_blood_over_reference" in latency_data["metrics"][metric]
    assert KEY not in latency.stdout + latency.stderr + latency_output.read_text(encoding="utf-8")
    pty_cleanup(folder / "pty")
    print(f"Verified real paired smoke for all 10 metrics and cli_latency: {', '.join(metrics)}", flush=True)


def main():
    global NODE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real", action="store_true", help="also run one paired sample against built binaries")
    parser.add_argument("--node", default=None, help="Node executable (original Roam needs Node 26.15.1 or newer)")
    args = parser.parse_args()
    if args.node is not None:
        NODE = args.node
    with tempfile.TemporaryDirectory(prefix="pi-bench-smoke-") as folder:
        root = Path(folder)
        for name in ("helpers", "synthetic", "real", "pty"):
            (root / name).mkdir()
        helpers(root / "helpers")
        synthetic(root / "synthetic")
        if args.real:
            real(root / "real")
    print("bench_smoke_test: ok")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (AssertionError, RuntimeError, subprocess.SubprocessError, OSError) as error:
        print(f"bench_smoke_test: {error}", file=sys.stderr)
        raise SystemExit(1)
