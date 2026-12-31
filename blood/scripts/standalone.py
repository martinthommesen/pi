"""Prove that the shipped runtime works in a fresh directory without a source checkout or JS runtime."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

import conversations
import install
from install_test import check_commands, verify_release
import page_assets
import web

ROOT = Path(__file__).resolve().parents[1]
EXT = install.EXT
WEB_REV = "7455e0ebf55a8fe4691380ed100dc1eef2054687"
# The only scripts in the browser are the platform bridge, Blood Web and Pi's offline service worker.
BROWSER_SOURCES = {
    ROOT / "apps/roam-web/web/app.js": "fcd98c6a51f1c69a58ba7653be8834bf1a3f17830ad0690f5d83146fc8010685",
    ROOT / "apps/roam-web/web/blood-core.js": "2964ce8feaf1e0918691257090e187887b61615537004525b0a8c48c2e377790",
    web.PUBLIC / "sw.js": "5587a85ebd8560a92773ddb1b18d3347de434bea0dbbbed5a891d182aa06c496",
}


def check_sources():
    # Check dependency provenance, not model catalog strings (Pi supports many providers).
    for lock in (ROOT / "package.lock", ROOT / "psychoscript" / "package.lock"):
        text = lock.read_text(encoding="utf-8")
        sources = re.findall(r'LockedDep \{([^{}]*)\}', text)
        if not sources or len(sources) != text.count("LockedDep {"):
            raise ValueError(f"Cannot check {lock}")
        for source in sources:
            url, = re.findall(r'^\s*url:\s*"([^"]+)"', source, re.MULTILINE)
            if lock == ROOT / "package.lock" and url == "https://github.com/anomalyco/blood-web.git":
                if 'name: "web"' in source and f'commit: "{WEB_REV}"' in source and 'path: "pkg/web"' in source:
                    continue
            if url != "https://github.com/anomalyco/blood.git":
                raise ValueError(f"Unexpected package source in {lock}: {url}")
    for source, digest in BROWSER_SOURCES.items():
        if source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected browser bridge contents: {source}")
    for folder in ("apps", "packages", "psychoscript/worker"):
        for source in (ROOT / folder).rglob("*"):
            if source in BROWSER_SOURCES:
                continue
            if source.is_file() and source.suffix in {".js", ".ts", ".tsx", ".mjs", ".cjs", ".node", ".wasm"}:
                raise ValueError(f"Non-Blood implementation inside {folder}: {source}")


def check_writer(args, cwd, env):
    # The listener starts after migrations. A second process must be refused until the first closes.
    with subprocess.Popen([*args, "--http"], cwd=cwd, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first:
        deadline = threading.Timer(60, first.kill)
        deadline.start()
        try:
            ready = first.stderr.readline()
            assert b"listening http://127.0.0.1:" in ready, ready
            page_assets.check_served(args[0].parent, int(ready.rsplit(b":", 1)[1]))
            busy = subprocess.run(args, cwd=cwd, env=env, input=b"", capture_output=True, timeout=20)
            assert busy.returncode == 1 and b"already open" in busy.stderr, busy
            _, error = first.communicate(timeout=20)
            assert first.returncode == 0, error
        finally:
            deadline.cancel()
            if first.poll() is None:
                first.kill()
    subprocess.run(args, cwd=cwd, env=env, input=b"", stdout=subprocess.PIPE, check=True, timeout=30)


def main():
    check_sources()
    for name, data in web.bundle((web.OUT / "roam.wasm").read_bytes()).items():
        if (web.OUT / name).read_bytes() != data:
            raise ValueError(f"Stale or modified Roam browser asset: {name}")
    verify_release(install.BIN)
    with tempfile.TemporaryDirectory() as tmp, conversations.project() as p:
        folder = install.stage(Path(tmp) / "native binaries")
        install.verify(folder)
        # Use a new profile and only staged programs, preserving the Windows loader's system paths.
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
        }}
        env.update(PATH=str(folder), HOME=str(p.root), USERPROFILE=str(p.root), LOCALAPPDATA=str(p.root))
        check_commands(folder, env, p.work)
        (p.work / "isolation.txt").write_text("native-sentinel\n", encoding="utf-8")
        code = """
            text(await tools.find({pattern:"*.txt"}))
            text(await tools.grep({pattern:"native-sentinel"}))
            text([typeof process,typeof Bun,typeof Deno,typeof fetch])
        """
        p.send(conversations.calls(("codemode", {"code": code})), conversations.answer("ok"))
        args = [folder / ("pi" + EXT), "--agent-dir", p.agent, "--offline", "--mode", "json", "--no-session",
                "--tools", "find,grep,codemode", "Exercise the native tools."]
        run = subprocess.run(args, cwd=p.work, env=env, input=b"", capture_output=True, timeout=40, check=True)
        done = conversations.results(conversations.records(run.stdout.decode()))
        assert len(done) == 1 and not done[0][1], done
        item = done[0][2]
        output = item["content"][0]["text"]
        assert "isolation.txt" in output and "native-sentinel" in output, output
        assert '["undefined","undefined","undefined","undefined"]' in output, output
        assert len(item["calls"]) == 2 and all(c["status"] == "ok" for c in item["calls"]), item
        args = [folder / ("pi-roam" + EXT), "server", "--stdio", "--dir", p.root / "roam"]
        check_writer(args, p.work, env)
        desktop = folder / ("pi-roam-desktop" + EXT)
        refused = subprocess.run([desktop, "--pi", "../outside"], cwd=p.work, env=env, stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=10)
        assert refused.returncode == 1 and b"Invalid Pi name" in refused.stderr, refused
    print("Verified standalone Pi, PsychoScript, bfd, bgrep, Roam and desktop startup options")


if __name__ == "__main__":
    main()
