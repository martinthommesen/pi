"""Run the native pair against a scripted model on a Docker network without internet access."""
import json
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import uuid

from conversations import BIN, KEY, answer, calls
from evals_test import run
from eval_images import build, ROOT


def docker(*args, cwd=None):
    return subprocess.check_output(["docker", *args], cwd=cwd, timeout=90, text=True).strip()


def fixtures(temp):
    cases = json.loads((ROOT / "evals" / "docs.json").read_text(encoding="utf-8"))
    rows = []
    for case in cases:
        first = case["steps"][0]["content"]
        if "model" in case["inspect"]:
            model = {"id": "fixture-chat", "name": "Fixture Chat", "contextWindow": 32768, "maxTokens": 4096, "reasoning": True}
            text = json.dumps({"providers": {"openai": {"models": [model]}}})
            path = "/tmp/home/.pi/agent/models.json"
            follow = []
        else:
            text = case["expected"]["expanded"]
            root = ".pi" if case["expected"]["projectFile"] else "/tmp/home/.pi/agent"
            path = root + "/prompts/current-time.md"
            follow = [(text, answer("noon"))]
        write = calls(("write", {"path": path, "content": text}))
        for docs in (False, True):
            for user, response in [(first, write), (first, answer("created")), *follow]:
                rows.append({"user": user, "docs": docs, "response": response})
    (temp / "fixture.json").write_text(json.dumps(rows), encoding="utf-8")
    shutil.copyfile(BIN / "pi-eval-fixture", temp / "server")
    (temp / "Dockerfile").write_text(
        "FROM pi-blood-evals-without-docs:local\n"
        "COPY --chmod=0555 server /app/server\n"
        "COPY --chmod=0444 fixture.json /fixture.json\n"
        'ENTRYPOINT ["/app/server"]\n', encoding="utf-8",
    )


def paired(temp, container):
    network = "container:" + container
    provider = {"api": "openai-completions", "baseUrl": "http://127.0.0.1:8081/v1", "apiKey": KEY, "models": [{"id": "echo"}]}
    (temp / "models.json").write_text(json.dumps({"providers": {"fixture": provider}}), encoding="utf-8")
    artifacts = temp / "artifacts"
    value = run("run", "--agent-dir", temp, "--provider", "fixture", "--model", "echo", "--network", network,
                "--cases", ROOT / "evals" / "docs.json", "--artifact-dir", artifacts, "--json")
    assert len(value["comparisons"]) == 3
    for comparison in value["comparisons"]:
        assert comparison["controlPassRate"] == comparison["treatmentPassRate"] == 1, comparison
        assert comparison["toolCalls"]["controlMean"] == 1
        tokens = 21 if comparison["evalSet"].startswith("Add model") else 42
        assert comparison["totalTokens"]["controlMean"] == tokens
        assert comparison["estimatedCostUsd"]["eligiblePairs"] == 0
    assert len(list(artifacts.glob("*/sessions/*/session.jsonl"))) == 6
    assert len(list(artifacts.glob("tasks/*/vitest.json"))) == 6
    protocol = json.loads((artifacts / "protocol.json").read_bytes())
    assert protocol["protocolDigest"] == value["protocolDigest"]
    for path in artifacts.rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes()
    assert sorted(t["runNumber"] for t in protocol["tasks"]) == [1] * 6


def main():
    build()
    tag = "pi-eval-test-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        fixtures(temp)
        docker("build", "--network", "none", "--tag", tag, ".", cwd=temp)
        try:
            with subprocess.Popen(
                ["docker", "run", "--name", tag, "--rm", "--read-only", "--cap-drop", "ALL",
                 "--network", "none", tag],
                stdout=subprocess.PIPE, text=True,
            ) as model:
                try:
                    ready = queue.Queue()
                    threading.Thread(target=lambda: ready.put(model.stdout.readline()), daemon=True).start()
                    assert ready.get(timeout=30).strip() == "ready", "model fixture did not start"
                    paired(temp, tag)
                    assert model.wait(timeout=20) == 0 and model.stdout.read().count("verified") == 16
                finally:
                    if model.poll() is None:
                        subprocess.run(["docker", "stop", "--timeout", "1", tag], timeout=20, check=False)
        finally:
            docker("image", "rm", tag)
    print("Verified six isolated native eval workers on a private Docker network with no external access")


if __name__ == "__main__":
    main()
