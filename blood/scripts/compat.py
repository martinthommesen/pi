"""Drive the native daemon through Pi's existing client and Durable's conformance suite."""
import os
import subprocess
from pathlib import Path

from conversations import answer, calls, project, results

ROOT = Path(__file__).resolve().parents[2]
VITEST = ROOT / "node_modules" / "vitest" / "dist" / "cli.js"
ENV_TESTS = [
    "conformance", "differential", "remote-abort", "remote", "file-search", "process", "http",
]


def sessions():
    with project() as p:
        args = ["--tools", "+codemode", "--session-id", "interop"]
        p.send(calls(("codemode", {"code": "store('status', 'saved')"})), answer("ok"))
        p.cli(*args, "--name", "From Blood", "one")
        file, = (p.agent / "sessions").glob("*/*.jsonl")
        subprocess.run(
            ["node", VITEST, "--run", "test/session.test.ts"],
            cwd=ROOT / "blood",
            env={**os.environ, "PI_BLOOD_SESSION": str(file), "PI_OFFLINE": "1"}, timeout=120, check=True,
        )
        p.send(calls(("codemode", {"code": "return [load('status'),load('version')]"})), answer("ok"))
        output = results(p.events(*args, "two"))
        assert any(m.get("content") == "Added by reference" for m in p.request()["messages"])
        assert '[null,"updated"]' in output[0][2]["content"][0]["text"], output


def main():
    sessions()
    daemon = ROOT / "blood" / "bin" / ("pi-env.exe" if os.name == "nt" else "pi-env")
    if not daemon.is_file():
        raise FileNotFoundError(f"Build {daemon} with scripts/check.py first")
    subprocess.run(
        ["node", VITEST, "--run", "test/http.test.ts"], cwd=ROOT / "blood",
        env={**os.environ, "PI_ENV_DAEMON": str(daemon)}, timeout=90, check=True,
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
