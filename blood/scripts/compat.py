"""Drive the native daemon through Pi's existing client and Durable's conformance suite."""
from contextlib import closing
import json
import os
import subprocess
from pathlib import Path

from conversations import answer, calls, project, results
from compaction_test import checkpoint
from rpc_test import Client
from durable_test import client

ROOT = Path(__file__).resolve().parents[2]
VITEST = ROOT / "node_modules" / "vitest" / "dist" / "cli.js"
ENV_TESTS = [
    "conformance", "differential", "remote-abort", "remote", "file-search", "process", "http", "terminal",
    "kept-terminal",
]


def sessions():
    with project() as p:
        args = ["--tools", "+codemode", "--session-id", "interop"]
        p.send(calls(("codemode", {"code": "store('status', 'saved')"})), answer("ok"))
        p.cli(*args, "--name", "From Blood", "one")
        file, = (p.agent / "sessions").glob("*/*.jsonl")
        compact, expected = checkpoint(p)
        reference = p.root / "reference.json"
        reference.write_text(json.dumps(expected), encoding="utf-8")
        subprocess.run(
            ["node", VITEST, "--run", "test/session.test.ts"],
            cwd=ROOT / "blood",
            env={**os.environ, "PI_BLOOD_SESSION": str(file), "PI_OFFLINE": "1",
                 "PI_COMPACT_SESSION": str(compact), "PI_REFERENCE": str(reference)}, timeout=120, check=True,
        )
        with closing(Client(p)) as c:
            assert c.call("get_messages")["messages"] == json.loads(reference.read_text(encoding="utf-8"))
        p.send(calls(("codemode", {"code": "return [load('status'),load('version')]"})), answer("ok"))
        output = results(p.events(*args, "two"))
        assert any(m.get("content") == "Added by reference" for m in p.request()["messages"])
        assert '[null,"updated"]' in output[0][2]["content"][0]["text"], output


def harness():
    with project() as p:
        for backend in ("jsonl", "sqlite"):
            path = p.root / backend
            p.send(calls(("codemode", {"code": "store('value', 17); return await tools.ls({})"})), answer("ok"))
            with client(p, f"--{backend}", path, "--model", "fixture/echo", "--tools", "ls,codemode") as c:
                c.settled(c.submit("Use a nested tool"))
                fixture = {"docs": c.call("view")["docs"], "context": c.call("context")}
                path.with_suffix(".json").write_text(json.dumps(fixture), encoding="utf-8")
        subprocess.run(
            ["node", VITEST, "--run", "test/harness.test.ts"],
            cwd=ROOT / "blood", env={**os.environ, "PI_DURABLE_FIXTURES": str(p.root), "PI_OFFLINE": "1"},
            check=True, timeout=120,
        )
        for backend in ("jsonl", "sqlite"):
            path = p.root / backend
            fixture = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            with client(p, f"--{backend}", path) as c:
                assert c.call("context") == fixture["context"]
                assert c.call("context", conversationId=fixture["branch"]) == fixture["fork"]
                assert c.call("snapshot", kind="pi.agent")["maxTurns"] == 4
                p.send(calls(("codemode", {"code": "return load('value')"})), answer("A new answer"))
                c.settled(c.call("continue"))
                assert "17" in str(p.request()["messages"][-1])
                assert "From Pi" in str(p.request()) and "Written by the reference harness" in str(p.request())


def main():
    # Roam's public contracts import the provider catalog. A clean checkout has no generated data.
    ai = ROOT / "packages" / "ai"
    if not (ai / "src" / "providers" / "data").exists():
        subprocess.run(["node", ai / "scripts" / "hydrate-model-catalog.ts",
                        ROOT / "blood" / "bin" / "pi-models.json"], timeout=120, check=True)
    subprocess.run(["node", ROOT / "node_modules" / "typescript" / "bin" / "tsc", "-p", "test/tsconfig.json"],
                   cwd=ROOT / "blood", timeout=180, check=True)
    sessions()
    harness()
    # This differential suite runs the native fixture itself. Give it exclusive use of the compiler.
    subprocess.run(["node", VITEST, "--run", "test/telemetry.test.ts"], cwd=ROOT / "blood",
                   timeout=900, check=True)
    subprocess.run(["node", "--conditions=source", "--import", "./test/roam-source.ts",
                    "--test", "--test-concurrency=1", "test/roam.test.ts", "test/roam-commands.test.ts"],
                   cwd=ROOT / "blood", timeout=180, check=True)
    subprocess.run(["node", VITEST, "--run", "test/storage.test.ts", "test/evals.test.ts", "test/chord-link.test.ts",
                    "test/contracts.test.ts", "test/chord-store.test.ts"], cwd=ROOT / "blood", timeout=300, check=True)
    daemon = ROOT / "blood" / "bin" / ("pi-env.exe" if os.name == "nt" else "pi-env")
    if not daemon.is_file():
        raise FileNotFoundError(f"Build {daemon} with scripts/check.py first")
    subprocess.run(
        ["node", VITEST, "--run", "test/http.test.ts", "test/interactive.test.ts", "test/kept-terminal.test.ts"],
        cwd=ROOT / "blood",
        env={**os.environ, "PI_ENV_DAEMON": str(daemon)}, timeout=180, check=True,
    )
    # Git Bash subprocesses hold their working directories open on Windows.
    # Avoid overlapping teardown of the command and process suites there.
    options = ["--no-file-parallelism"] if os.name == "nt" else []
    subprocess.run(
        ["node", VITEST, "--run", *options, *(f"test/{name}.test.ts" for name in ENV_TESTS)],
        cwd=ROOT / "packages" / "env",
        env={**os.environ, "PI_ENV_DAEMON": str(daemon)}, timeout=600, check=True,
    )


if __name__ == "__main__":
    main()
