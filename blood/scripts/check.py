"""Release builds and black-box checks shared by local runs and GitHub Actions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from catalog import install
import codemode_test
import compaction_test
import conpty
import conversations
import documents
import durable_test
import evals_test
import mcp_test
import page_assets
import psychoscript
import resources_test
import rpc_test
import search_tools
import transport_test
import web

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"


def build(entry, name):
    binary = BIN / (name + (".exe" if os.name == "nt" else ""))
    subprocess.run(["blood", "--frozen", "build", entry, "-o", binary],
                   cwd=ROOT, check=True, timeout=900)
    return binary


def main():
    BIN.mkdir(exist_ok=True)
    conpty.configure()
    catalog = json.loads(install().read_bytes())
    documents.install()
    page_assets.install()
    web.main()
    search_tools.install()
    psychoscript.build()
    codemode_test.main()
    build("pi.transport.main", "pi-fetch")
    pi = build("pi.coding.main", "pi")
    daemon = build("pi.envd.main", "pi-env")
    build("pi.stored.main", "pi-store")
    build("pi.durabled.main", "pi-durable")
    build("pi.eval.main", "pi-evals")
    build("pi.chord_cli.main", "pi-chord")
    build("pi.roamd.main", "pi-roam")
    build("pi.desktop.main", "pi-roam-desktop")
    with tempfile.TemporaryDirectory() as folder:
        version = subprocess.check_output([pi, "--version"], text=True, cwd=folder, timeout=10)
        if version.strip() != "1.12.0":
            raise RuntimeError(f"unexpected version {version!r}")
        listing = json.loads(subprocess.check_output(
            [pi, "--agent-dir", folder, "--list-models", "--all", "--json"], cwd=folder, timeout=30))
        expected = {(provider, m["id"]) for provider, models in catalog.items()
                    for m in models if m["type"] == "chat"}
        actual = {(m["provider"], m["id"]) for m in listing}
        if actual != expected or len(listing) != len(expected):
            raise RuntimeError("Model list does not match the pinned catalog")
        print(f"Verified {len(listing)} chat models")
        (Path(folder) / "models.json").write_text(json.dumps({"providers": {"local": {
            "api": "openai-completions", "baseUrl": "http://127.0.0.1:12345/v1",
            "apiKey": "example-only", "models": [{"id": "demo"}],
        }}}), encoding="utf-8")
        result = subprocess.check_output(
            [pi, "--agent-dir", folder, "--list-models", "local", "--json"], cwd=folder, timeout=30)
        if b"example-only" in result or not any(m["id"] == "demo" for m in json.loads(result)):
            raise RuntimeError("Custom model lookup returned unexpected output")
        paths = json.loads(subprocess.check_output(
            [daemon, "paths", "--state", folder, "--json"], cwd=folder, timeout=10))
        if paths["data"] != folder or paths["state"] != folder or Path(paths["tools"]).name != "tools":
            raise RuntimeError(f"unexpected pi-env paths {paths!r}")
    conversations.main()
    rpc_test.main()
    durable_test.main()
    evals_test.main()
    mcp_test.main()
    resources_test.main()
    compaction_test.main()
    transport_test.main()


if __name__ == "__main__":
    main()
