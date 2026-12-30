"""Offline black-box tests of the native CLI. All model calls go to a loopback fixture."""
import base64
import contextlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from collections import deque

BIN = Path(__file__).resolve().parents[1] / "bin"
PI = BIN / ("pi.exe" if os.name == "nt" else "pi")
KEY = "local-test-credential"


def event(delta=None, finish=None, **fields):
    data = {"id": "test", "model": "echo", "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **fields}
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


def answer(text):
    return event({"role": "assistant"}) + event({"content": text[:2]}) + event({"content": text[2:]}) + event(
        finish="stop", usage={"prompt_tokens": 14, "completion_tokens": 7, "total_tokens": 21}) + "data: [DONE]\n\n"


def calls(*tools):
    data = event({"role": "assistant"})
    for i, (name, args) in enumerate(tools):
        fields = json.dumps(args, ensure_ascii=False)
        data += event({"tool_calls": [{"id": f"t{i}", "type": "function", "index": i,
                                       "function": {"name": name, "arguments": fields[:3]}}]})
        data += event({"tool_calls": [{"index": i, "function": {"arguments": fields[3:]}}]})
    return data + event(finish="tool_calls") + "data: [DONE]\n\n"


class Model(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, dict(self.headers.items()), json.loads(body)))
        value = self.server.replies.popleft() if self.server.replies else (400, '{"error":{"message":"unexpected request"}}')
        if callable(value):
            value = value(self)
        if value is None:
            return
        code, body = value if isinstance(value, tuple) else (200, value)
        content_type = "application/json" if body.startswith("{") else "text/event-stream"
        payload = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            for i in range(0, len(payload), 61):
                self.wfile.write(payload[i:i + 61])
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


class Project:
    def __init__(self, root, server):
        self.root = root
        self.agent = root / "agent"
        self.work = root / "project"
        self.agent.mkdir()
        self.work.mkdir()
        self.server = server
        self.url = f"http://127.0.0.1:{server.server_port}/v1"
        self.models = {"providers": {"fixture": {
            "api": "openai-completions", "baseUrl": self.url, "apiKey": KEY,
            "models": [{"id": "echo", "input": ["text", "image"]}],
        }}}
        self.settings = {"defaultProvider": "fixture", "defaultModel": "echo",
                         "retry": {"maxRetries": 0}}
        self.configure()

    def configure(self):
        for name, data in (("models", self.models), ("settings", self.settings)):
            (self.agent / (name + ".json")).write_text(json.dumps(data), encoding="utf-8")

    def cli(self, *args, stdin="", code=0, timeout=30):
        cmd = [PI, "--agent-dir", self.agent, "--offline", *args]
        result = subprocess.run(cmd, cwd=self.work, input=stdin.encode(), capture_output=True, timeout=timeout)
        out, err = result.stdout.decode(), result.stderr.decode()
        assert KEY not in out + err, "API key appeared in CLI output"
        assert result.returncode == code, (args, result.returncode, err[-1500:], out[-1300:])
        return out

    def events(self, *args, **kwargs):
        return records(self.cli("--mode", "json", *args, **kwargs))

    def request(self, i=-1):
        return self.server.requests[i][2]

    def send(self, *replies):
        self.server.replies.extend(replies)


def records(text):
    return [json.loads(row) for row in text.split("\n") if row.strip()]


@contextlib.contextmanager
def project():
    with tempfile.TemporaryDirectory() as temp, http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        server.requests = []
        server.replies = deque()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield Project(Path(temp), server)
            assert not server.replies, f"{len(server.replies)} unused responses"
        finally:
            server.shutdown()
            thread.join()


def basic(p):
    p.send(answer("Hi 世界"))
    out = p.cli("-p", "--no-session", "hello")
    assert out == "Hi 世界\n", out
    path, headers, body = p.server.requests[-1]
    assert path == "/v1/chat/completions" and body["model"] == "echo", (path, body["model"])
    assert {k.lower(): v for k, v in headers.items()}.get("authorization") == f"Bearer {KEY}"
    assert [t["function"]["name"] for t in body["tools"]] == ["read", "bash", "edit", "write"]
    assert not (p.agent / "sessions").exists()
    (p.work / "notes.txt").write_text("a line\n", encoding="utf-8")
    p.send(answer("one"), answer("two"))
    events = p.events("--no-tools", "--session-id", "example", "--name", "demo",
                      "@notes.txt", "question", "second", stdin="contents\n")
    assert events[0]["id"] == "example" and events[0]["version"] == 3
    assert [e["type"] for e in events].count("agent_settled") == 2
    assert events[-1] == {"type": "agent_settled", "aborted": False}
    assert all("partial" not in e["assistantMessageEvent"] for e in events if e["type"] == "message_update")
    assert not p.request().get("tools")
    msg = json.dumps(p.request()["messages"])
    assert all(x in msg for x in ("contents", "notes.txt", "a line", "question", "one", "second")), msg
    file, = (p.agent / "sessions").glob("*/*.jsonl")
    session = records(file.read_text(encoding="utf-8"))
    assert session[0] == events[0]
    assert KEY not in file.read_text(encoding="utf-8")
    assert [e["message"]["role"] for e in session if e["type"] == "message"] == ["user", "assistant"] * 2
    assert [e["parentId"] for e in session[1:]] == [None, *(e["id"] for e in session[1:-1])]
    p.send(answer("resumed"), answer("forked"))
    assert p.cli("-c", "third") == "resumed\n"
    assert "second" in json.dumps(p.request())
    assert p.cli("--fork", "examp", "--session-id", "branch", "fourth") == "forked\n"
    assert "resumed" in json.dumps(p.request())
    assert "fourth" not in file.read_text(encoding="utf-8")
    assert len(list((p.agent / "sessions").glob("*/*.jsonl"))) == 2
    print("Verified text, JSONL, file and pipe input, session replay and forking", flush=True)


def results(events):
    return [(e["toolName"], e["isError"], e["result"]) for e in events if e["type"] == "tool_execution_end"]


def tools(p):
    p.send(calls(
        ("write", {"path": "sub/a.txt", "content": "\ufeffabc\r\ndef\r\n"}),
        ("edit", {"path": "sub/a.txt", "oldText": "abc", "newText": "café"}),
        ("read", {"path": "sub/a.txt", "limit": 1}),
        ("ls", {"path": "sub"}),
        ("find", {"pattern": "sub/*.txt"}),
        ("grep", {"pattern": "CAFÉ", "ignoreCase": True, "context": 1, "glob": "*.txt"}),
        ("bash", {"command": "printf 'shell output'"})), answer("finished"))
    events = p.events("-t", "+ls,+find,+grep", "--no-session", "use tools")
    done = results(events)
    assert len(done) == 7 and not any(failed for _, failed, _ in done), str(done)[:2300]
    assert (p.work / "sub/a.txt").read_bytes() == "\ufeffcafé\r\ndef\r\n".encode()
    assert "offset=2" in done[2][2]["content"][0]["text"]
    assert done[3][2]["content"][0]["text"] == "a.txt"
    assert done[4][2]["content"][0]["text"] == "sub/a.txt", done[4]
    assert "sub/a.txt:1: café" in done[5][2]["content"][0]["text"], done[5]
    assert done[6][2]["structuredContent"]["output"] == "shell output"
    assert len([m for m in p.request()["messages"] if m["role"] == "tool"]) == 7
    p.send(calls(
        ("edit", {"path": "sub/a.txt", "edits": [{"oldText": "café", "newText": "oops"},
                                                  {"oldText": "absent", "newText": "oops"}]}),
        ("write", {"path": "missing"}),
        ("bash", {"command": "exit 7"}),
        ("read", {"path": "sub/a.txt", "offset": 15})), answer("reported"))
    errors = results(p.events("--no-session", "tool failures"))
    assert len(errors) == 4 and all(failed for _, failed, _ in errors), errors
    assert (p.work / "sub/a.txt").read_bytes() == "\ufeffcafé\r\ndef\r\n".encode()
    assert not (p.work / "missing").exists()
    print("Verified native tools, multi-step requests, validation and failure paths", flush=True)


def codemode(p):
    code = """
      const [a,b] = await Promise.all([tools.read({path:'notes.txt'}), tools.bash({command:'printf test'})])
      text(a)
      store('state', b.output)
      return [b.exit_code, typeof process, typeof fetch, typeof tools.write]
    """
    args = ["--session-id", "script", "--tools", "read,bash,codemode"]
    p.send(calls(("codemode", {"code": code})), answer("done"))
    done = results(p.events(*args, "script"))
    assert len(done) == 1 and not done[0][1], done
    item = done[0][2]
    assert len(item["calls"]) == 2 and all(c["status"] == "ok" for c in item["calls"]), item
    text = item["content"][0]["text"]
    assert "a line" in text and text.count("undefined") == 3, text
    p.send(calls(("codemode", {"code": "store('state','bad'); await tools.write({path:'no',content:'no'})"})),
           answer("error handled"))
    failed = results(p.events(*args, "forbidden"))
    assert failed[0][1] and not (p.work / "no").exists(), failed
    p.send(calls(("codemode", {"code": "return load('state')"})), answer("reloaded"))
    item = results(p.events(*args, "read back"))[0][2]
    assert "test" in item["content"][0]["text"], item
    p.send(calls(("codemode", {"code": '// @options: {"timeout_ms":250}\nwhile(true){}'})), answer("stopped"))
    failed = results(p.events(*args, "timeout"))
    assert failed[0][1] and "time" in str(failed).lower(), failed
    print("Verified PsychoScript calls, tool restrictions, timeout and transactional session store", flush=True)


def settings(p):
    (p.work / ".pi").mkdir()
    (p.work / ".pi" / "settings.json").write_text('{"defaultTools":["read"]}', encoding="utf-8")
    (p.work / ".pi" / "SYSTEM.md").write_text("project system", encoding="utf-8")
    (p.work / "AGENTS.md").write_text("project instructions", encoding="utf-8")
    (p.agent / "SYSTEM.md").write_text("agent system", encoding="utf-8")
    p.send(answer("trusted"), answer("untrusted"))
    p.cli("--no-session", "--approve", "local")
    assert [t["function"]["name"] for t in p.request()["tools"]] == ["read"]
    prompt = p.request()["messages"][0]["content"]
    assert "project system" in prompt and "project instructions" in prompt
    p.cli("--no-session", "--no-approve", "--no-context-files", "global")
    prompt = p.request()["messages"][0]["content"]
    assert "agent system" in prompt and "project system" not in prompt and "project instructions" not in prompt
    assert len(p.request()["tools"]) == 4
    print("Verified trust decisions and local configuration precedence", flush=True)


def attachments(p):
    image = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    (p.work / "tiny.png").write_bytes(base64.b64decode(image))
    (p.work / "lines").write_bytes(b"line\n" * 2001)
    (p.work / "wide").write_bytes(b"wide" * 16000)
    p.send(calls(("read", {"path": "tiny.png"}), ("read", {"path": "lines"}),
                 ("read", {"path": "wide"})), answer("seen"))
    done = results(p.events("--no-session", "@tiny.png", "image"))
    assert image in json.dumps(p.request(-2))
    assert done[0][2]["structuredContent"]["data"] == image
    assert done[1][2]["details"]["truncation"]["outputLines"] == 2000
    assert "offset=2001" in done[1][2]["content"][0]["text"]
    assert done[2][2]["details"]["truncation"]["firstLineExceedsLimit"]
    print("Verified image attachments, large reads and line offsets", flush=True)


def model_tools(p):
    provider = p.models["providers"]["fixture"]
    provider["models"].extend([
        {"type": "classifier", "id": "judge", "api": "pi-decision", "input": ["text"],
         "headers": {"X-Fixture": "host-only"}},
        {"type": "image", "id": "draw", "api": "pi-image", "input": ["text"], "output": ["image"]},
    ])
    p.configure()
    code = """
        text((await api("models")).includes("models.generateImages(model: Model"))
        const available = await models.getAvailableOfType("classifier","fixture")
        const m = available[0]
        const painter = await models.getModelOfType("image","fixture","draw")
        const missing = await models.getModelOfType("image","fixture","missing")
        text([m.id, painter.id, available.length, typeof m.headers, typeof missing])
        m.baseUrl = "http://127.0.0.1:1"
        m.headers = {"X-Fixture":"guest"}
        const ctx = {state:{answer:"ok"}, questions:{q:{
          type:"bool", instructions:"ok?", criteria:{true:"yes",false:"no"}
        }}}
        const verdict = await models.classify(m,ctx)
        text(verdict.answers.q.probability)
        const result = await models.generateImages(painter,{input:[{type:"text",text:"a point"}]},{size:"2K"})
        text(result.output[0].mimeType)
        const declined = await models.classify(m,ctx)
        text([declined.stopReason,declined.errorMessage])
    """
    reply = {"answers": {"q": {"type": "bool", "probability": 0.75}}, "usage": {"input": 3, "output": 2}}
    generated = {"output": [{"type": "image", "mimeType": "image/png", "data": "YQ=="}], "usage": {"input": 4}}
    p.send(calls(("codemode", {"code": code})), json.dumps(reply), json.dumps(generated),
           (400, '{"error":{"message":"declined"}}'), answer("complete"))
    done = results(p.events("--no-session", "--tools", "codemode", "Exercise model methods."))
    assert len(done) == 1 and not done[0][1], done
    data = done[0][2]
    text = data["content"][0]["text"]
    assert '["judge","draw",1,"undefined","undefined"]' in text, text
    assert "true" in text and "image(block)" in text, text
    assert "0.75" in text and "image/png" in text and '["error","declined"]' in text, text
    assert [req[0] for req in p.server.requests[-4:-1]] == ["/v1/decision", "/v1/image", "/v1/decision"]
    assert p.server.requests[-4][1]["X-Fixture"] == "host-only"
    assert p.request(-3)["options"]["size"] == "2K"
    assert p.request(-4)["options"]["sessionId"] == p.request(-3)["options"]["sessionId"]
    assert data["usage"]["input"] == 7 and data["usage"]["output"] == 2
    assert data["calls"][-1]["status"] == "error"
    assert "host-only" not in json.dumps(done)
    print("Verified PsychoScript classifier and image tools, usage and host-owned destinations", flush=True)


def main():
    with project() as p:
        basic(p)
        tools(p)
        codemode(p)
        attachments(p)
        settings(p)
    with project() as p:
        model_tools(p)


if __name__ == "__main__":
    main()
