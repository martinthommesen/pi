"""Drive Pi with local, dual-revision MCP fixtures. The file doubles as a stdio server."""
import contextlib
import http.server
import json
import os
from pathlib import Path
import sys
import threading

from conversations import answer, calls, project, results
from rpc_test import Client

HERE = str(Path(__file__).resolve())
MODERN = "2026-07-28"
CHECK_KEY = "local-mcp-example"


def tool(name):
    return {"name": name, "description": f"Run {name}",
            "inputSchema": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}}


def respond(message, modern=False):
    method = message["method"]
    params = message.get("params", {})
    envelope = {"jsonrpc": "2.0", "id": message.get("id")}
    details = {"serverInfo": {"name": "fixture", "version": "1"}, "instructions": "Fixture instructions",
               "capabilities": {"tools": {"listChanged": True}, "resources": {}}}
    if method == "initialize" and modern:
        return dict(envelope, error={"code": -32601, "message": "Use server/discover"})
    if method == "initialize":
        value = dict(details, protocolVersion="2025-11-25")
    elif method == "server/discover":
        value = dict(details, supportedVersions=[MODERN])
    elif method == "tools/list":
        value = ({"tools": [tool("secret")]} if params.get("cursor") else
                 {"tools": [tool("echo-text"), tool("echo_text"), tool("echo")], "nextCursor": "page2"})
    elif method == "tools/call":
        text = params["name"] + ":" + params["arguments"]["message"]
        if text.endswith(":large"):
            text = "a" + "星" * 10000 + "z"
        value = {"content": [{"type": "text", "text": text}], "structuredContent": {"text": text},
                 "isError": text.endswith(":failed")}
    elif method == "resources/list":
        value = ({"resources": [{"uri": "memory://two", "name": "two"}]} if params.get("cursor") else
                 {"resources": [{"uri": "memory://one", "name": "one", "icons": []},
                                {"uri": "ui://app", "name": "hidden"}], "nextCursor": "more"})
    elif method == "resources/templates/list":
        value = {"resourceTemplates": [{"name": "item", "uriTemplate": "memory://{name}"}]}
    elif method == "resources/read":
        value = {"contents": [{"uri": params["uri"], "text": "resource text"}]}
    elif method.startswith("notifications/"):
        return None
    else:
        return dict(envelope, error={"code": -32601, "message": method})
    return dict(envelope, result=value)


def stdio():
    assert os.environ["PI_MCP_TEST"] == CHECK_KEY
    for line in sys.stdin.buffer:
        body = json.loads(line)
        if body["method"] == "tools/call" and body["params"]["arguments"]["message"] == "wait":
            token = body["params"]["_meta"]["progressToken"]
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                              "params": {"progressToken": token, "progress": 1, "total": 2, "message": "working"}}), flush=True)
            continue
        reply = respond(body)
        if reply:
            print(json.dumps(reply), flush=True)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["content-length"])))
        headers = {k.lower(): v for k, v in self.headers.items()}
        self.server.history.append((headers, msg))
        reply = respond(msg, self.path == "/modern")
        if not reply:
            self.send_response(202)
            self.end_headers()
            return
        sse = msg["method"] != "initialize"
        data = json.dumps(reply)
        data = (f": ping\r\nevent: message\r\ndata: {data}\r\n\r\n" if sse else data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.send_header("Content-Length", str(len(data)))
        if not sse and self.path == "/legacy":
            self.send_header("Mcp-Session-Id", "session-id")
        self.end_headers()
        self.wfile.write(data)


@contextlib.contextmanager
def remote():
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.history = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", server.history
        finally:
            server.shutdown()
            thread.join()


def local(p, access="codemode"):
    p.cli("mcp", "add", "dev-1", "--exposure", access, "--env", "PI_MCP_TEST=" + CHECK_KEY,
          "--timeout", "5", "--", sys.executable, HERE, "--stdio")
    config = p.agent / "mcp.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    entry = data["mcpServers"]["dev-1"]
    assert entry["command"] == sys.executable and entry["args"] == [HERE, "--stdio"]
    entry["toolExposure"] = {"secret": "hidden"}
    config.write_text(json.dumps(data), encoding="utf-8")


def connections():
    with project() as p, remote() as (url, history):
        local(p)
        p.cli("mcp", "add", "remote", "--url", url + "/legacy", "--header", "X-Example=" + CHECK_KEY, "--timeout", "5")
        p.cli("mcp", "add", "modern", "--url", url + "/modern", "--timeout", "5", "-l")
        output = p.cli("mcp", "list", "--json")
        data = json.loads(output)
        assert CHECK_KEY not in output and not data["problems"]
        assert len(data["servers"]) == 2 and all(s["state"] == "connected" for s in data["servers"]), data
        info = data["servers"][0]
        assert len(info["tools"]) == 4 and len({t["name"] for t in info["tools"]}) == 4
        assert info["summary"] == "Fixture instructions"
        assert [m["method"] for _, m in history] == ["initialize", "notifications/initialized", "tools/list", "tools/list"]
        assert history[-1][0]["mcp-session-id"] == "session-id" and history[-1][0]["x-example"] == CHECK_KEY
        data = json.loads(p.cli("mcp", "list", "--json", "--approve"))
        assert data["servers"][-1]["protocol"] == MODERN and not data["problems"], data
        assert any(m["method"] == "server/discover" for _, m in history)
        assert any(h.get("mcp-method") == "tools/list" and h.get("mcp-protocol-version") == MODERN for h, _ in history)
        p.cli("mcp", "remove", "remote")
        p.cli("mcp", "remove", "dev-1")
        assert "No MCP servers" in p.cli("mcp", "list")
        p.cli("mcp", "add", "missing", "--", "unknown-pi-fixture")
        assert "failed" in p.cli("mcp", "list", code=1)
    print("Verified MCP CLI edits, project trust, process transport, HTTP sessions, SSE, paging and revision fallback")


def declared(p, index=-1):
    return {x["function"]["name"] for x in p.request(index).get("tools", [])}


def direct():
    with project() as p:
        local(p, "direct")
        echo = "mcp__dev_1__echo"
        hidden = "mcp__dev_1__secret"
        p.send(calls((echo, {"message": "test"}), (echo, {"message": "failed"}),
                     (hidden, {"message": "must not run"}), ("list_mcp_resources", {}),
                     ("list_mcp_resource_templates", {"server": "dev-1"}),
                     ("read_mcp_resource", {"server": "dev-1", "uri": "memory://one"})),
               answer("done"))
        done = results(p.events("--no-session", "direct"))
        tools = declared(p, 0)
        assert echo in tools and hidden not in tools and "list_mcp_resources" in tools, tools
        assert "codemode" not in tools and "tool_search" not in tools
        assert [x[1] for x in done] == [False, True, True, False, False, False], done
        assert done[0][2]["content"][0]["text"] == "echo:test"
        resources = json.loads(done[3][2]["content"][0]["text"])["resources"]
        assert [r["name"] for r in resources] == ["one", "two"] and "icons" not in resources[0]
        assert all(r["server"] == "dev-1" for r in resources)
        assert "memory://{name}" in done[4][2]["content"][0]["text"]
        assert "resource text" == done[5][2]["content"][0]["text"]
        p.send(calls((echo, {"message": "large"})), answer("done"))
        large = results(p.events("--no-session", "limit"))[0][2]["content"][0]["text"]
        assert "chars truncated" in large and "\ufffd" not in large, large[-200:]
        file = Path(large.split("[Full output saved to ")[1].rstrip("]"))
        try:
            assert file.read_text(encoding="utf-8") == "a" + "星" * 10000 + "z"
        finally:
            file.unlink()
        for args in [("--no-mcp",), ("--exclude-tools", "mcp__*"), ("-ne",), ("-nt",),
                     ("--tools", "read,codemode,mcp__elsewhere__*")]:
            p.send(answer("done"))
            p.events("--no-session", *args, "disabled")
            assert not declared(p).intersection([echo, "read_mcp_resource"]), args
        p.send(answer("done"))
        p.events("--no-session", "-ne", "-e", "builtin:mcp", "enabled")
        assert echo in declared(p)
    print("Verified direct MCP tool use, errors, hidden tools, resource paging, templates, reads and flags")


def scripts():
    with project() as p, remote() as (url, history):
        local(p)
        p.cli("mcp", "add", "web", "--url", url + "/modern", "--timeout", "5")
        code = """
          const [a,b,c,d] = await Promise.all([
            tools.mcp__dev_1__echo({message:"first"}),
            tools.mcp__web__echo({message:"failed"}),
            tools.mcp__dev_1__echo({message:"third"}),
            tools.read_mcp_resource({server:"web",uri:"memory://one"})])
          const space = await describeNamespace("dev-1")
          const defs = await api("dev_1")
          const hits = await searchTools("echo", {namespace:"mcp__dev-1",limit:1})
          text([space.instructions,space.tools.length,defs.includes("mcp__dev_1__echo"),hits[0].name])
          return [a.structuredContent.text,b.isError,c.content[0].text,typeof tools.mcp__dev_1__secret,d.contents[0].text]
        """
        p.send(calls(("codemode", {"code": code})), answer("done"))
        done = results(p.events("--no-session", "compose"))
        tools = declared(p, 0)
        assert "codemode" in tools and not any(t.startswith("mcp__") for t in tools), tools
        assert len(done) == 1 and not done[0][1], done
        output = done[0][2]
        assert len(output["calls"]) == 4 and all(c["status"] == "ok" for c in output["calls"]), done
        text = " ".join(x["text"] for x in output["content"])
        assert "Fixture instructions" in text and "mcp__dev_1__echo" in text, text
        assert all(x in text for x in ('echo:first', 'true', 'echo:third', 'undefined', 'resource text')), text
        assert any(h.get("mcp-name") == "echo" and m["method"] == "tools/call" for h, m in history), history
    print("Verified concurrent local and stateless HTTP MCP tool calls from PsychoScript")


def deferred():
    with project() as p:
        local(p, "deferred")
        tool_name = "mcp__dev_1__echo"
        p.send(calls(("tool_search", {"query": tool_name, "limit": 1})),
               calls((tool_name, {"message": "loaded"})), answer("done"))
        done = results(p.events("--session-id", "deferred", "search"))
        assert "tool_search" in declared(p, 0) and tool_name not in declared(p, 0)
        assert not any(d[1] for d in done) and tool_name in declared(p, 1), done
        assert done[0][2]["details"]["loaded"] == [tool_name]
        assert done[1][2]["content"][0]["text"] == "echo:loaded"
        p.send(answer("done"))
        p.events("--session-id", "deferred", "continue")
        assert tool_name in declared(p)
    print("Verified tool_search declarations and branch-local replay")


def interruption():
    with project() as p:
        local(p, "direct")
        c = Client(p)
        try:
            p.send(calls(("mcp__dev_1__echo", {"message": "wait"})))
            c.call("prompt", message="hold")
            progress = c.wait("tool_execution_update")
            assert "working" in str(progress), progress
            c.call("abort")
            assert c.wait("agent_settled")["aborted"]
            assert c.wait("tool_execution_end")["isError"]
            p.send(calls(("mcp__dev_1__echo", {"message": "again"})), answer("done"))
            c.call("prompt", message="retry")
            assert not c.wait("agent_settled")["aborted"]
            assert "echo:again" in str(c.wait("tool_execution_end"))
        finally:
            c.close()
    print("Verified progress, interruption and continued use of the MCP session")


def main():
    connections()
    interruption()
    direct()
    scripts()
    deferred()


if __name__ == "__main__":
    if sys.argv[1:] == ["--stdio"]:
        stdio()
    else:
        main()
