"""Restart a real Blood harness between Durable requests. Only the model is a loopback fixture."""
import contextlib
import json
import os
import queue
import subprocess
import threading
import time

import mcp_test
from conversations import BIN, KEY, answer, calls, event, project

DURABLE = BIN / ("pi-durable.exe" if os.name == "nt" else "pi-durable")


class Client:
    def __init__(self, p, *args):
        command = [DURABLE, "--agent-dir", p.agent, "--settings", p.agent / "settings.json", *args]
        self.proc = subprocess.Popen(command, cwd=p.work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.serial = 0
        self.incoming = queue.Queue()
        self.replies = {}
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        for raw in self.proc.stdout:
            self.incoming.put(raw)
        self.incoming.put(None)

    def send(self, method, **fields):
        self.serial += 1
        line = json.dumps(dict(id=self.serial, method=method, **fields), ensure_ascii=False)
        self.proc.stdin.write(line.encode() + b"\r\n")
        self.proc.stdin.flush()
        return self.serial

    def receive(self, key, error="", timeout=30):
        deadline = time.monotonic() + timeout
        while key not in self.replies:
            try:
                raw = self.incoming.get(timeout=max(0.001, deadline - time.monotonic()))
            except queue.Empty:
                raise AssertionError(f"Durable request {key} timed out") from None
            if raw is None:
                raise AssertionError(f"Unexpected EOF, {self.proc.poll()}: {self.proc.stderr.read().decode()}")
            assert KEY.encode() not in raw
            reply = json.loads(raw)
            self.replies[reply["id"]] = reply
        reply = self.replies.pop(key)
        if error:
            assert reply.get("code") == error, reply
            return reply["error"]
        assert "value" in reply, reply
        return reply["value"]

    def call(self, method, error="", **fields):
        return self.receive(self.send(method, **fields), error)

    def submit(self, content, conversation=1, **opts):
        return self.call("submit", draft=dict(type="input", content=content, **opts), conversationId=conversation)

    def settled(self, record, status="done"):
        self.call("waitForIdle")
        final = self.call("storage", read="submission", args=[record["id"]])
        assert final["status"] == status, final
        return final

    def terminate(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)


@contextlib.contextmanager
def client(p, *args):
    c = Client(p, *args)
    try:
        yield c
        if c.proc.poll() is None:
            c.call("close")
            assert c.proc.wait(timeout=10) == 0, c.proc.stderr.read().decode()
    finally:
        c.terminate()
        c.reader.join(timeout=10)
        for stream in (c.proc.stdin, c.proc.stdout, c.proc.stderr):
            stream.close()


def configuration(c):
    assert [m["id"] for m in c.call("listModels", query="fixture")] == ["echo"]
    for agent in ({"tools": "read"}, {"modelTools": {"add": "bad"}}, {"maxTurns": -1},
                  {"compaction": {"keepRecentTokens": -1}}, {"model": {"id": "unknown"}}):
        c.call("configure", agent=agent, error="HarnessError")
    assert c.call("view")["entries"] == []
    c.call("submit", draft={"type": "input"}, error="HarnessError")
    record = c.submit("missing")
    assert c.settled(record, "unanswered")["reason"] == "no_model"
    assert c.call("snapshot", kind="pi.live")["runFailure"]["reason"] == "no_model"
    c.call("reset")
    assert c.call("context")["messages"] == []


def tools(c, p):
    (p.work / "source.txt").write_text("reports", encoding="utf-8")
    c.call("configure", agent={"instructions": "Always check input.", "modelTools": ["codemode", "ls"]})
    watch = c.call("watch")
    baseline = c.call("next", watchId=watch)
    assert not baseline["value"]["entries"]
    commits = c.call("watch", subject="commits")
    code = """
        const [content, status] = await Promise.all([
            tools.read({path:"source.txt"}), tools.bash({command:"printf side"})
        ])
        text(content)
        store("check", status.output)
        return [typeof process, typeof fetch, typeof tools.write, status.exit_code]
    """
    p.send(calls(("codemode", {"code": code}), ("ls", {})), answer("tested"))
    initial = c.submit("first request", requestId="hello")
    assert initial["status"] == "placed"
    assert c.submit("duplicate", requestId="hello")["id"] == initial["id"]
    final = c.settled(initial)
    assert c.submit("duplicate", requestId="hello") == final
    messages = p.request()["messages"]
    assert "duplicate" not in str(messages) and "Always check input." in str(messages)
    assert [t["function"]["name"] for t in p.request()["tools"]] == ["codemode", "ls"]
    returned = [m["content"] for m in messages if m["role"] == "tool"]
    assert len(returned) == 2 and "reports" in str(returned[0]) and "source.txt" in str(returned[1]), returned
    assert "undefined" in str(returned[0]) and c.call("snapshot", kind="pi.codemode.store")["values"] == {"check": "side"}
    update = c.call("next", watchId=watch)
    assert update["seq"] > baseline["seq"] and update["ops"]
    assert update["value"] == c.call("view")
    assert c.call("next", watchId=watch) is None
    c.call("unwatch", watchId=watch)
    c.call("next", watchId=watch, error="InvalidOperation")
    receipts = []
    while (next_commit := c.call("next", watchId=commits)) is not None:
        receipts.append(next_commit)
    assert [r["seq"] for r in receipts] == list(range(baseline["seq"] + 1, update["seq"] + 1))
    assert "nestedTools" in str(receipts)
    c.call("unwatch", watchId=commits)
    usage = c.call("snapshot", kind="pi.usage")
    assert usage["models"]["fixture/echo"]["output"] == 7, usage
    p.send(calls(("read", {"path": "source.txt"}), ("write", {"path": "denied", "content": "bad"})),
           answer("refused"))
    c.settled(c.submit("unoffered"))
    results = [m for m in c.call("context")["messages"] if m["role"] == "toolResult"]
    assert len(results) == 4 and all(m["isError"] for m in results[-2:]), results
    assert not (p.work / "denied").exists()
    return final["answer"]


def queues(c, p):
    ready = threading.Event()
    release = threading.Event()

    def hold(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        handler.wfile.write(event({"role": "assistant", "content": "partial"}).encode())
        handler.wfile.flush()
        ready.set()
        release.wait(20)

    p.send(hold)
    try:
        first = c.submit("slow")
        assert ready.wait(10)
        wait = c.send("waitForIdle")
        c.call("submit", draft=dict(type="input", content="bad", whenBusy="reject"), error="ConversationBusy")
        steer = c.submit("steering", whenBusy="steer")
        follow = c.submit("later", whenBusy="followUp", onAbort="keep")
        assert steer["status"] == follow["status"] == "queued"
        live = await_state(c, "pi.live", lambda row: "partial" in str(row))
        assert live["run"]["inputs"] == [first["id"]]
        assert [r["id"] for r in c.call("abort")["withdrawn"]] == [steer["id"]]
        c.receive(wait)
        assert c.settled(first, "unanswered")["reason"] == "aborted"
        assert c.settled(steer, "unanswered")["reason"] == "aborted"
        kept = c.call("snapshot", kind="pi.inbox")["items"]
        assert [row["id"] for row in kept] == [follow["id"]]
        c.call("withdraw", submissionId=follow["id"])
        assert c.settled(follow, "unanswered")["reason"] == "aborted"
        assert c.call("view")["entries"][-1]["model"][0]["stopReason"] == "aborted"
    finally:
        release.set()
    p.send(answer("resumed"))
    c.settled(c.call("continue"))
    p.send((503, '{"error":{"message":"temporarily unavailable"}}'), answer("recovered"))
    c.settled(c.submit("retry"))
    assert c.call("view")["entries"][-2]["model"][0]["stopReason"] == "error"
    assert "temporarily unavailable" not in str(p.request())


def await_state(c, kind, predicate):
    deadline = time.monotonic() + 12
    while True:
        data = c.call("snapshot", kind=kind)
        if predicate(data):
            return data
        if time.monotonic() > deadline:
            raise AssertionError((kind, data))


def filesystem(p, kind):
    path = p.root / f"data-{kind}"
    options = [f"--{kind}", path]
    if kind == "jsonl":
        options.append("--fsync")
    with client(p, *options, "--model", "fixture/echo", "--tools", "codemode,read,bash,ls") as c:
        cut = tools(c, p)
        c.call("configure", agent={"instructions": "new", "compaction": {"keepRecentTokens": 1, "enabled": False}})
        branch = c.call("fork", at=cut)
        fork = c.call("view", conversationId=branch)
        assert fork["entries"][-1]["id"] == cut
        assert fork["docs"]["pi.agent"]["instructions"] == "Always check input."
        assert c.call("snapshot", kind="pi.codemode.store", conversationId=branch)["values"] == {"check": "side"}
        assert fork["docs"]["pi.provider"] != c.call("snapshot", kind="pi.provider")
        p.send(answer("summary contents"))
        task = c.call("compact", instructions="focus on tools")
        c.call("waitForIdle")
        outcome = c.call("storage", read="task", args=[task])["state"]["outcome"]
        assert outcome["status"] == "completed" and "submissionId" in outcome["result"], outcome
        assert "focus on tools" in str(p.request())
        ctx = c.call("context")
        assert ctx["head"]["kind"] == "pi.compaction" and "summary contents" in str(ctx["messages"][0])
        p.send(answer("reopened"))
        c.settled(c.submit("after summary"))
        assert "summary contents" in str(p.request()) and "first request" not in str(p.request())
        assert "new" in str(p.request()) and "Always check input." not in str(p.request())
        before = c.call("view")
    with client(p, *options, "--read-only") as c:
        assert c.call("view") == before and c.call("view", conversationId=branch) == fork
        c.call("submit", draft={"type": "input", "content": "never"}, error="ReadOnlySession")
        c.call("reset", error="ReadOnlySession")
    with client(p, *options) as c:
        assert c.call("view") == before
        p.send(calls(("codemode", {"code": "return load('check')"})), answer("from fork"))
        c.settled(c.submit("forked", branch))
        assert "side" in str(p.request()["messages"][-1])
        assert c.call("view") == before
        assert c.call("reset")["status"] == "done"
        assert c.call("context")["messages"] == []
        assert c.call("status")["live"] == 0
    files = list(path.glob("*.jsonl")) if path.is_dir() else [path]
    assert files and all(KEY.encode() not in f.read_bytes() for f in files)
    print(f"Verified {kind} compaction, rewindable state, forks, read-only inspection and recovery", flush=True)


def restart(p, kind):
    path = p.root / f"crash-{kind}"
    opts = [f"--{kind}", path]
    ready = threading.Event()
    release = threading.Event()

    def hold(_handler):
        ready.set()
        release.wait(20)
        return answer("must not be committed")

    p.send(hold)
    try:
        with client(p, *opts, "--model", "fixture/echo", "--tools", "codemode,bash") as c:
            record = c.submit("recover request", requestId="key")
            assert ready.wait(10)
            c.terminate()
    finally:
        release.set()
    p.send(answer("resumed"))
    with client(p, *opts) as c:
        final = c.settled(record)
        assert c.submit("duplicate", requestId="key") == final
        assert "must not be committed" not in str(c.call("view"))
        assert "resumed" in str(c.call("view"))
        marker = p.work / f"ran-{kind}.txt"
        command = f"printf b >> {marker.name}; printf waiting; while (( SECONDS < 12 )); do :; done"
        code = f"""
            await tools.bash({{ command: "printf a >> {marker.name}" }})
            try {{ await tools.bash({{ command: {json.dumps(command)} }}) }}
            catch (e) {{ text(String(e)) }}
        """
        p.send(calls(("codemode", {"code": code})))
        interrupted = c.submit("stop during an irreversible nested action")
        live = await_state(c, "pi.live", lambda row: any(
            "waiting" in tool.get("output", "") for tool in row.get("nestedTools", [])))
        assert [row["status"] for row in live["nestedTools"]] == ["done", "running"]
        assert marker.read_bytes() == b"ab"
        # Close the effect handles while the invocation is still at its durable execute checkpoint.
    p.send(answer("checked"))
    with client(p, *opts) as c:
        c.settled(interrupted)
        assert marker.read_bytes() == b"ab"
        assert "Interrupted during bash" in str(p.request()["messages"][-1]), p.request()["messages"][-1]
        assert c.call("status")["live"] == 0
    print(f"Verified {kind} mid-stream restart and exactly one invocation of each nested shell command", flush=True)


def mcp():
    with project() as p:
        mcp_test.local(p, "deferred")
        echo = "mcp__dev_1__echo"
        hidden = "mcp__dev_1__secret"
        code = """
            const value = await tools.mcp__dev_1__echo({message:"nested"})
            const ns = await describeNamespace("dev-1")
            return [ns.instructions, value.structuredContent.text, typeof tools.mcp__dev_1__secret]
        """
        p.send(calls(("tool_search", {"query": echo, "limit": 1})),
               calls((echo, {"message": "direct"}), ("codemode", {"code": code})), answer("done"))
        with client(p, "--model", "fixture/echo", "--mcp") as c:
            c.settled(c.submit("search"))
            assert echo not in mcp_test.declared(p, 0)
            assert echo in mcp_test.declared(p, 1) and hidden not in mcp_test.declared(p)
            results = [row for row in p.request()["messages"] if row["role"] == "tool"]
            assert "echo:direct" in str(results[-2]), results
            nested = str(results[-1]["content"])
            assert "Fixture instructions" in nested and "echo:nested" in nested and "undefined" in nested, nested
            c.call("configure", agent={"extensions": {"remove": ["mcp"]}})
            disabled = c.call("agent")
            assert all(t["name"] != echo for k in ("tools", "callable") for t in disabled[k])
    print("Verified deferred MCP loading and nested protocol results in Durable", flush=True)


def decisions():
    with project() as p:
        p.models["providers"]["fixture"]["models"].append({"type": "classifier", "id": "judge", "api": "pi-decision"})
        p.configure()
        code = """
            const m = await models.getModelOfType("classifier","fixture","judge")
            const v = await models.classify(m,{state:{},questions:{q:{
              type:"bool",instructions:"ok?",criteria:{true:"yes",false:"no"}
            }}})
            return v.answers.q.probability
        """
        result = {"answers": {"q": {"type": "bool", "probability": 0.625}}, "usage": {"input": 11, "output": 3}}
        opts = ("--sqlite", p.root / "classifier.sqlite", "--model", "fixture/echo")
        with client(p, *opts) as c:
            p.send(calls(("codemode", {"code": code})), json.dumps(result), answer("decision stored"))
            c.settled(c.submit("classify"))
            assert "0.625" in str(p.request()["messages"][-1]), p.request()["messages"][-1]
            assert p.server.requests[-2][0] == "/v1/decision"
            usage = c.call("snapshot", kind="pi.usage")
            assert usage["tools"]["models.classify"]["input"] == 11, usage
        with client(p, *opts) as c:
            assert c.call("snapshot", kind="pi.usage") == usage
            assert len(p.server.requests) == 3
        print("Verified durable model calls and single-entry billing after a restart", flush=True)


def main():
    decisions()
    with project() as p:
        with client(p) as c:
            configuration(c)
        with client(p, "--model", "fixture/echo", "--tools", "codemode,read,bash,ls") as c:
            tools(c, p)
        print("Verified durable tool calls, agent visibility, PsychoScript, observers and usage", flush=True)

        p.settings["retry"] = {"baseDelayMs": 1, "maxRetries": 2}
        p.configure()
        with client(p, "--model", "fixture/echo", "--tools", "read") as c:
            queues(c, p)
        print("Verified live progress, steering, withdrawal, abort, retry and continue", flush=True)
        for kind in ("jsonl", "sqlite"):
            filesystem(p, kind)
            restart(p, kind)
    mcp()


if __name__ == "__main__":
    main()
