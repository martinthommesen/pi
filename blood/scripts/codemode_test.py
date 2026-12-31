"""Exercise the built pi-psychoscript worker protocol without any credentials or network."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"


def worker_path():
    path = BIN / ("pi-psychoscript.exe" if os.name == "nt" else "pi-psychoscript")
    if not path.is_file():
        raise FileNotFoundError(f"Build {path} with scripts/psychoscript.py first")
    return path


def run(message, replies=None):
    replies = list(replies or [])
    proc = subprocess.Popen(
        [worker_path()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8",
    )
    try:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        calls = []
        while True:
            line = proc.stdout.readline()
            if not line:
                raise AssertionError(f"worker exited before a result: {proc.stderr.read()}")
            payload = json.loads(line)
            if "call" not in payload:
                return payload, calls
            calls.append(payload["call"])
            proc.stdin.write(json.dumps(replies.pop(0) if replies else {"value": {"reply": len(calls)}}) + "\n")
            proc.stdin.flush()
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def failed(message):
    result, _ = run(message)
    assert result["ok"] is False, result
    return result["error"]


def main():
    result, calls = run({"code": "console.log('hi'); return {answer: 6 * 7}"})
    assert result == {"ok": True, "value": {"answer": 42.0}, "logs": ["hi"]}, result
    assert calls == []

    result, calls = run(
        {"code": "const [a, b] = await Promise.all([attach(1, 2), attach(3)]); return [a, b]",
         "globals": [{"name": "attach", "spread": True}]},
        [{"value": "first"}, {"value": "second"}],
    )
    assert result["ok"] and result["value"] == ["first", "second"], result
    assert calls == [
        {"op": "global", "name": "attach", "spread": True, "args": [1, 2]},
        {"op": "global", "name": "attach", "spread": True, "args": [3]},
    ], calls

    result, calls = run(
        {"code": "const local = 1; const attach = local + 1; return [attach, await models.list('x'), typeof globalThis.attach]",
         "globals": [{"name": "attach"}, {"name": "models.list", "spread": True}]},
        [{"value": "listed"}],
    )
    assert result["ok"] and result["value"] == [2.0, "listed", "function"], result
    assert calls == [{"op": "global", "name": "models.list", "spread": True, "args": ["x"]}], calls

    result, _ = run(
        {"code": "const seen = []; try { models.extra = 1; } catch {} return [Object.keys(models), 'extra' in models, await models.first('a', 'ignored')]",
         "globals": [{"name": "models.list", "spread": True}, {"name": "models.first"}]},
        [{"value": "a"}],
    )
    assert result["ok"] and result["value"] == [["list", "first"], False, "a"], result

    result, calls = run({"code": "return await globalThis['class']()", "globals": [{"name": "class"}]})
    assert result["ok"] and result["value"] == {"reply": 1.0}, result
    assert calls == [{"op": "global", "name": "class", "spread": False}], calls

    for message, kind in [
        ({"code": "return 1", "globals": "bad"}, "InvalidGlobal"),
        ({"code": "return 1", "globals": [{"name": "tools"}]}, "InvalidGlobal"),
        ({"code": "return 1", "globals": [{"name": "a"}, {"name": "a"}]}, "InvalidGlobal"),
        ({"code": "return 1", "globals": [{"name": "a"}, {"name": "a.b"}]}, "InvalidGlobal"),
        ({"code": "return 1", "globals": [{"name": "a.b"}, {"name": "a"}]}, "InvalidGlobal"),
        ({"code": "return 1", "limits": []}, "InvalidLimit"),
        ({"code": "return 1", "limits": {"timeout_ms": -1}}, "InvalidLimit"),
        ({"code": "return 1", "limits": {"timeout_ms": "10"}}, "InvalidLimit"),
        ({"code": "return 1", "limits": {"timeout_ms": 0}}, "InvalidLimit"),
    ]:
        assert failed(message)["kind"] == kind, (message, failed(message))

    assert failed({"code": "while (true) {}", "timeout_ms": 100})["kind"] == "TimeoutExceeded"
    assert failed({"code": "let s = 0; while (true) s++", "limits": {"max_steps": 1000}})["kind"] == "StepExceeded"
    assert failed({"code": "const x = []; while (true) x.push('aaaaaaaaaa')", "limits": {"maxHeapBytes": 100000}})["kind"] == "MemoryLimitExceeded"
    assert failed({"code": "return new Array(20).length", "limits": {"max_array_length": 10}})["kind"] == "ExecutionFailure"
    assert failed({"code": "return 'x'.repeat(100)", "limits": {"maxSourceBytes": 10}})["kind"] == "ParseError"
    assert failed({"code": "return 'ok'", "limits": {"maxResultBytes": 2}})["kind"] == "ResultLimitExceeded"
    assert failed({"code": "return {a: {b: {c: 1}}}", "limits": {"max_value_depth": 2}})["kind"] == "ExecutionFailure"
    assert failed({"code": "const x = []; for (;;) x.push({})", "limits": {"maxObjects": 50}})["kind"] == "ObjectLimitExceeded"
    assert failed({"code": "const x = []; for (;;) x.push('a' + x.length)", "limits": {"max_strings": 20}})["kind"] == "StringLimitExceeded"

    result, _ = run({"code": "console.log('hidden'); return 1", "limits": {"max_output_bytes": 0}})
    assert result == {"ok": True, "value": 1.0, "logs": []}, result
    print("Verified pi-psychoscript globals, limits, host calls and failures")


if __name__ == "__main__":
    main()
