"""Exercise actual session files and stream boundaries using only a loopback model."""
from contextlib import closing
import json
from pathlib import Path
import threading

from conversations import answer, calls, project
from rpc_test import Client


def prompt(client, text):
    assert client.call("prompt", message=text)["disposition"] == "started"
    assert not client.wait("agent_settled")["aborted"]


def checkpoint(p):
    p.settings["compaction"] = {"enabled": False, "keepRecentTokens": 6}
    p.configure()
    with closing(Client(p)) as c:
        c.call("compact", ok=False)
        p.send(calls(("write", {"path": "file.txt", "content": "note"})), answer("written"), answer("ok"),
               answer("checkpoint one"))
        prompt(c, "Write a note in file.txt")
        prompt(c, "Keep the recent request intact")
        result = c.call("compact", customInstructions="include changed paths")
        assert c.wait("compaction_start")["reason"] == "manual"
        assert c.wait("compaction_end")["result"] == result
        assert result["summary"] == "checkpoint one"
        assert result["details"] == {"modifiedFiles": ["file.txt"], "readFiles": []}
        assert result["usage"]["totalTokens"] == 21
        assert not p.request().get("tools")
        assert "include changed paths" in json.dumps(p.request())
        assert "Keep the recent" not in json.dumps(p.request())
        messages = c.call("get_messages")["messages"]
        assert [m["role"] for m in messages] == ["compactionSummary", "user", "assistant"]
        stats = c.call("get_session_stats")
        # The tool-call fixture reports no usage. Two assistant answers and a summary report 21 each.
        assert stats["tokens"]["total"] == 63 and stats["contextUsage"]["tokens"] is None, stats
        assert stats["userMessages"] == 2 and stats["toolResults"] == 1
        c.call("compact", ok=False)

        p.send(answer("yes"), answer("checkpoint two"))
        prompt(c, "Next request after checkpoint one")
        assert "checkpoint one" in json.dumps(p.request()["messages"])
        assert "Write a note" not in json.dumps(p.request()["messages"])
        result = c.call("compact")
        assert result["summary"] == "checkpoint two"
        assert result["details"]["modifiedFiles"] == ["file.txt"]
        assert "checkpoint one" in json.dumps(p.request()) and "Keep the recent" in json.dumps(p.request())
        assert c.call("get_session_stats")["tokens"]["total"] == 105
        file = Path(stats["sessionFile"])
        expected = c.call("get_messages")["messages"]
        assert expected[0]["summary"] == "checkpoint two"
    with closing(Client(p)) as c:
        assert c.call("get_messages")["messages"] == expected
    return file, expected


def abort():
    with project() as p:
        p.settings["compaction"] = {"keepRecentTokens": 1}
        p.configure()
        started, release = threading.Event(), threading.Event()

        def slow(_):
            started.set()
            release.wait(15)
            return answer("unused")

        with closing(Client(p)) as c:
            p.send(answer("ok"), slow)
            prompt(c, "one")
            old = c.call("get_messages")
            pending = c.send("compact")
            try:
                assert started.wait(10)
                assert c.call("get_state")["isCompacting"]
                c.call("abort")
                assert c.wait("compaction_end")["aborted"]
                assert not c.wait("response", pending)["success"]
                assert c.call("get_messages") == old
                assert not c.call("get_state")["isCompacting"]
            finally:
                release.set()


def recovery():
    with project() as p:
        overflow = (400, '{"error":{"message":"maximum context length exceeded"}}')
        p.send(overflow, answer("prior task"), answer("recovered"))
        events = p.events("--session-id", "recovered", "first request")
        reasons = [e["reason"] for e in events if e["type"] == "compaction_start"]
        assert reasons == ["overflow"], reasons
        ends = [e for e in events if e["type"] == "compaction_end"]
        assert ends[0]["willRetry"] and "prior task" in json.dumps(p.request())
        assert events[-1]["type"] == "agent_settled"
        file, = (p.agent / "sessions").glob("*/*.jsonl")
        entries = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
        edit, = [e for e in entries if e["type"] == "context_edit"]
        assert edit["replacement"] is None
        assert any(e["id"] == edit["targetId"] and e["message"]["stopReason"] == "error"
                   for e in entries)
        p.send(overflow, answer("retry once"), overflow)
        failed = p.events("--no-session", "too large", code=1)
        assert sum(e["type"] == "compaction_start" for e in failed) == 1
        assert failed[-1]["type"] == "agent_settled"


def threshold():
    with project() as p:
        p.models["providers"]["fixture"]["models"][0]["contextWindow"] = 4096
        p.settings["compaction"] = {"keepRecentTokens": 1, "reserveTokens": 4080}
        p.configure()
        p.send(answer("answer one"), answer("automatic summary"), answer("answer two"))
        events = p.events("--no-session", "first request", "second request")
        start, = [e for e in events if e["type"] == "compaction_start"]
        assert start["reason"] == "threshold"
        assert "automatic summary" in json.dumps(p.request()) and "second request" in json.dumps(p.request())
        assert sum(e["type"] == "agent_settled" for e in events) == 2


def main():
    with project() as p:
        checkpoint(p)
    abort()
    recovery()
    threshold()
    print("Verified repeated compaction, accounting, replay, cancellation, threshold and bounded overflow recovery")


if __name__ == "__main__":
    main()
