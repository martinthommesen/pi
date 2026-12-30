"""Drive a long-lived native Pi over OS pipes, with real backpressure and interruption."""
import json
from pathlib import Path
import queue
import subprocess
import threading
import time

from conversations import PI, KEY, answer, calls, project


class Client:
    def __init__(self, p, *extra):
        self.proc = subprocess.Popen([PI, "--mode", "rpc", "--agent-dir", p.agent, "--name", "rpc-test",
                                      "--offline", "--session-id", "rpc-fixture", *extra], cwd=p.work,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.incoming = queue.Queue()
        self.events = []
        self.serial = 0
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        for line in self.proc.stdout:
            self.incoming.put(line)
        self.incoming.put(None)

    def close(self):
        self.proc.stdin.close()
        try:
            code = self.proc.wait(timeout=10)
            assert code == 0, (code, self.proc.stderr.read().decode())
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            self.thread.join(timeout=5)

    def send(self, kind, **fields):
        self.serial += 1
        key = f"turn-{self.serial}"
        raw = json.dumps(dict(id=key, type=kind, **fields), ensure_ascii=False).encode()
        self.proc.stdin.write(raw + b"\r\n")
        self.proc.stdin.flush()
        return key

    def wait(self, kind, key=None, timeout=15):
        deadline = time.monotonic() + timeout
        while True:
            for i, event in enumerate(self.events):
                if event.get("type") == kind and (key is None or key == event.get("id")):
                    return self.events.pop(i)
            try:
                raw = self.incoming.get(timeout=max(0.001, deadline - time.monotonic()))
            except queue.Empty:
                raise AssertionError(f"Timeout waiting for {kind} {key}, pending {str(self.events)[-600:]}") from None
            if raw is None:
                raise AssertionError(f"Unexpected EOF: {self.proc.stderr.read().decode()}")
            assert KEY.encode() not in raw
            event = json.loads(raw)
            assert event["type"] != "session"
            self.events.append(event)

    def call(self, kind, ok=True, **fields):
        result = self.wait("response", self.send(kind, **fields))
        assert result["command"] == kind and result["success"] == ok, result
        return result.get("data") if ok else result["error"]


def run(c, p):
    state = c.call("get_state")
    assert not state["isStreaming"] and state["sessionName"] == "rpc-test"
    assert state["model"]["id"] == "echo"
    assert c.call("get_available_models")["models"][0]["id"] == "echo"
    assert c.call("set_model", provider="fixture", modelId="reason")["reasoning"]
    assert "high" in c.call("get_available_thinking_levels")["levels"]
    c.call("set_thinking_level", level="low")
    assert c.call("cycle_thinking_level") == {"level": "medium"}
    assert c.call("cycle_model")["model"]["id"] == "echo"
    c.call("set_model", provider="fixture", modelId="missing", ok=False)
    c.proc.stdin.write(b"{invalid json}\n")
    c.proc.stdin.flush()
    assert c.wait("response")["command"] == "parse"
    c.call("set_auto_retry", enabled=False)
    c.call("set_auto_compaction", enabled=False)
    c.call("set_steering_mode", mode="all")
    c.call("set_follow_up_mode", mode="all")

    ready = threading.Event()
    release = threading.Event()

    def hold(_handler):
        ready.set()
        release.wait(20)
        return answer("late")

    p.send(hold)
    try:
        assert c.call("prompt", message="slow") == {"disposition": "started"}
        assert ready.wait(10)
        assert c.call("get_state")["isStreaming"]
        c.call("prompt", message="busy", ok=False)
        assert c.call("steer", message="next") == {"disposition": "queued"}
        c.call("follow_up", message="later")
        assert c.call("get_state")["pendingMessageCount"] == 2
        assert c.call("clear_queue") == {"steering": ["next"], "followUp": ["later"]}
        c.call("abort")
        assert c.wait("agent_settled")["aborted"]
    finally:
        release.set()
    shell = c.send("bash", command="printf 'RPC shell'")
    assert c.wait("bash_execution_update", shell)["delta"] == "RPC shell"
    assert c.wait("response", shell)["data"]["exitCode"] == 0
    shell = c.send("bash", command="printf ready; sleep 60")
    c.wait("bash_execution_update", shell)
    c.call("abort_bash")
    assert c.wait("response", shell)["data"]["cancelled"]
    p.send(answer("response text"))
    c.call("prompt", message="one\u2028two\u2029three")
    assert not c.wait("agent_settled")["aborted"]
    assert "RPC shell" in json.dumps(p.request()["messages"])
    assert c.call("get_last_assistant_text")["text"] == "response text"
    assert len(c.call("get_messages")["messages"]) >= 6
    info = c.call("get_session_stats")
    assert info["userMessages"] == 2 and info["tokens"]["total"] == 21, info
    entries = c.call("get_entries")
    assert c.call("get_entries", since=entries["leafId"])["entries"] == []
    c.call("get_entries", since="invalid", ok=False)
    assert c.call("get_tree")["leafId"] == entries["leafId"]
    prompts = c.call("get_fork_messages")["messages"]
    assert prompts[-1]["text"] == "one\u2028two\u2029three"
    c.call("set_session_name", name="updated")
    path = c.call("export_html", outputPath="conversation.html")["path"]
    html = Path(path).read_text(encoding="utf-8")
    assert "updated" in html and "response text" in html and KEY not in html
    assert not c.call("clone")["cancelled"]
    assert c.call("get_state")["sessionId"] != state["sessionId"]
    assert c.call("fork", entryId=prompts[-1]["entryId"])["text"] == prompts[-1]["text"]
    assert c.call("get_state")["messageCount"] < info["totalMessages"]
    assert not c.call("new_session")["cancelled"]
    assert c.call("get_messages") == {"messages": []}
    c.call("switch_session", sessionPath=info["sessionFile"])
    assert c.call("get_state")["sessionName"] == "updated"


def cancel_models():
    with project() as p:
        p.models["providers"]["fixture"]["models"].append({"type": "classifier", "id": "judge", "api": "pi-decision"})
        p.configure()
        c = Client(p, "--tools", "codemode")
        ready = threading.Event()
        release = threading.Event()
        count = 0
        lock = threading.Lock()

        def hold(_handler):
            nonlocal count
            with lock:
                count += 1
                if count == 4:
                    ready.set()
            release.wait(25)
            return '{"answers":{"q":{"type":"bool","probability":1}}}'

        script = """
            const model = await models.getModelOfType("classifier","fixture","judge")
            const ctx = {state:{},questions:{q:{type:"bool",instructions:"ok?",criteria:{true:"yes",false:"no"}}}}
            return Promise.all([0,1,2,3,4,5].map(i=>models.classify(model,ctx)))
        """
        try:
            p.send(calls(("codemode", {"code": script})), hold, hold, hold, hold)
            c.call("prompt", message="model queue")
            assert ready.wait(15), [r[0] for r in p.server.requests]
            c.call("abort")
            assert c.wait("agent_settled")["aborted"]
            assert len(p.server.requests) == 5
            release.set()
            p.send(answer("next prompt"))
            c.call("prompt", message="continue")
            assert not c.wait("agent_settled")["aborted"]
            assert [r[0] for r in p.server.requests].count("/v1/decision") == 4
        finally:
            release.set()
            c.close()
    print("Verified bounded PsychoScript calls and cancellation before queued models start")


def main():
    cancel_models()
    with project() as p:
        p.models["providers"]["fixture"]["models"].append({"id": "reason", "reasoning": True})
        p.configure()
        client = Client(p)
        try:
            run(client, p)
        finally:
            client.close()
    print("Verified RPC lifecycle, interrupted HTTP and shell commands, queues, model control and session trees")


if __name__ == "__main__":
    main()
