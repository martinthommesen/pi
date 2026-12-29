"""Drive the native daemon through Pi's existing client and Durable's conformance suite."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VITEST = ROOT / "node_modules" / "vitest" / "dist" / "cli.js"
ENV_TESTS = [
    "conformance", "differential", "remote-abort", "remote", "file-search", "process", "http",
]


def main():
    daemon = ROOT / "blood" / "bin" / ("pi-env.exe" if os.name == "nt" else "pi-env")
    if not daemon.is_file():
        raise FileNotFoundError(f"Build {daemon} with scripts/check.py first")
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
