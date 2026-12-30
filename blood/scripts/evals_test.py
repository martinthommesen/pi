"""Exercise the native evaluation client locally, with no live model account."""
import json
import os
from pathlib import Path
import subprocess

from conversations import BIN, KEY, answer, project

CLI = BIN / ("pi-evals.exe" if os.name == "nt" else "pi-evals")


def run(*args, status=0, env=None):
    proc = subprocess.run([CLI, *args], capture_output=True, env=env, timeout=45)
    assert KEY.encode() not in proc.stdout + proc.stderr, "evaluation leaked the provider key"
    assert proc.returncode == status, (args, proc.returncode, proc.stderr.decode()[-600:], proc.stdout.decode()[-600:])
    if proc.stdout:
        return json.loads(proc.stdout)
    return None


def main():
    with project() as p:
        env = {**os.environ, "PI_PROVIDER": "fixture", "PI_MODEL": "echo"}
        cmd = ["smoke", "--agent-dir", p.agent]
        for text, status in [("Paris", 0), ("wrong", 1)]:
            p.send(answer(text))
            result = run(*cmd, status=status, env=env)
            assert result["output"]["response"] == text
            assert result["usage"]["totalTokens"] == 21 and "estimatedCostUsd" not in result["usage"]
            assert result["errors"] == []
            assert [e["role"] for e in result["session"]["events"]] == ["user", "assistant"]
            assert result["session"]["events"][-1]["content"] == text
            assert "tools" not in p.request() or not p.request()["tools"]
            lines = result["artifacts"]["piSessionJsonl"].splitlines()
            assert json.loads(lines[0])["type"] == "session"
            assert json.loads(lines[-1])["message"]["role"] == "assistant"
            assert not Path(json.loads(lines[0])["cwd"]).exists()
        cases = p.root / "cases.json"
        cases.write_text(json.dumps([{"name": "models > configure", "file": "settings"}]), encoding="utf-8")
        args = ["plan", "--cases", cases]
        run(*args, "--provider", "fixture", status=1, env=env)
        run(*args, "--runs-per-variant", "0", status=1, env=env)
        left, right = run(*args, env=env)
        assert left["variant"] == "without_docs" and right["variant"] == "with_docs"
        path = p.root / "one.json"
        path.write_text(json.dumps(left), encoding="utf-8")
        assert run("observe", "--task", path, "--report", p.root / "missing.json")["outcome"] == "errored"
    print("Verified isolated Blood eval smoke, model choice, usage, grading and report recovery")


if __name__ == "__main__":
    main()
