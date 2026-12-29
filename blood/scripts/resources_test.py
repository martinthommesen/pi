"""Use the same resources from native RPC, print, JSON and queued prompts."""
from contextlib import closing
import json

from conversations import answer, project
from rpc_test import Client


def main():
    with project() as p:
        prompt = p.agent / "prompts" / "compare.md"
        prompt.parent.mkdir()
        prompt.write_text('---\ndescription: "Compare inputs"\nargument-hint: "<from> [to]"\n---\n'
                          'From $1 to ${2:-HEAD}, extra ${@:3}', encoding="utf-8")
        skill = p.agent / "skills" / "tools" / "analyze" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: analyze\ndescription: >\n  Analyze <files>\n  on request\n---\n"
                         "Detailed instructions", encoding="utf-8")
        local = p.work / ".pi" / "prompts" / "local.md"
        local.parent.mkdir(parents=True)
        local.write_text("Project: $ARGUMENTS", encoding="utf-8")
        hidden = p.work / ".agents" / "skills" / "hidden" / "SKILL.md"
        hidden.parent.mkdir(parents=True)
        hidden.write_text("---\ndescription: Manual only\ndisable-model-invocation: true\n---\n"
                          "Explicit content", encoding="utf-8")
        with closing(Client(p)) as client:
            items = {e["name"]: e for e in client.call("get_commands")["commands"]}
            assert items["compare"]["description"] == "Compare inputs"
            assert items["compare"]["source"] == "prompt"
            assert items["skill:analyze"]["source"] == "skill"
            assert "local" not in items and "skill:hidden" not in items
            p.send(answer("ok"))
            client.call("prompt", message='/compare "feature branch" "" more $2')
            client.wait("agent_settled")
            body = p.request()["messages"]
            assert "From feature branch to HEAD, extra more $2" in json.dumps(body)
            assert "Analyze &lt;files&gt;" in json.dumps(body) and "Detailed instructions" not in json.dumps(body)

        for arg, expected, flags in [
            ("/skill:analyze this path", "Detailed instructions\\n</skill>\\n\\nthis path", []),
            ("/local untouched", "/local untouched", ["--no-approve"]),
            ("/local expanded", "Project: expanded", ["--approve"]),
            ("/skill:hidden", "Explicit content", ["--approve"]),
            ("/compare v1", "/compare v1", ["--no-prompt-templates"]),
            ("/compare v1", "From v1 to HEAD", ["--no-prompt-templates", "--prompt-template", prompt]),
            ("/skill:analyze", "/skill:analyze", ["--no-skills"]),
        ]:
            p.send(answer("ok"))
            p.cli("--no-session", "-p", *flags, arg)
            body = json.dumps(p.request()["messages"])
            assert expected in body, (arg, body[-400:])
            assert "Manual only" not in body
    print("Verified skill, template and RPC discovery, quoting, explicit paths and project trust")


if __name__ == "__main__":
    main()
