"""Prove that the shipped runtime works in a fresh directory without a source checkout or JS runtime."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

import conversations

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
EXT = ".exe" if os.name == "nt" else ""


def check_sources():
    # Check dependency provenance, not model catalog strings (Pi supports many providers).
    for lock in (ROOT / "package.lock", ROOT / "psychoscript" / "package.lock"):
        text = lock.read_text(encoding="utf-8")
        sources = re.findall(r'^\s*url:\s*"([^"]+)"', text, re.MULTILINE)
        if not sources or len(sources) != text.count("LockedDep {"):
            raise ValueError(f"Cannot check {lock}")
        for url in sources:
            if url != "https://github.com/anomalyco/blood.git":
                raise ValueError(f"Unexpected package source in {lock}: {url}")
    for folder in ("apps", "packages", "psychoscript/worker"):
        for source in (ROOT / folder).rglob("*"):
            if source.is_file() and source.suffix in {".js", ".ts", ".tsx", ".mjs", ".cjs", ".node", ".wasm"}:
                raise ValueError(f"Non-Blood implementation inside {folder}: {source}")


def stage(folder):
    folder.mkdir()
    for name in ("pi", "pi-env", "pi-fetch", "pi-psychoscript", "bgrep", "bfd", "pi-roam", "pi-roam-desktop"):
        shutil.copy2(BIN / (name + EXT), folder)
    shutil.copy2(BIN / "pi-models.json", folder)
    if os.name == "nt":
        for name in ("conpty.dll", "OpenConsole.exe"):
            shutil.copy2(BIN / name, folder)


def check_writer(args, cwd, env):
    # The listener starts after migrations. A second process must be refused until the first closes.
    with subprocess.Popen([*args, "--http"], cwd=cwd, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first:
        deadline = threading.Timer(60, first.kill)
        deadline.start()
        try:
            ready = first.stderr.readline()
            assert b"listening http://127.0.0.1:" in ready, ready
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
    with tempfile.TemporaryDirectory() as tmp, conversations.project() as p:
        folder = Path(tmp) / "native binaries"
        stage(folder)
        # Use a new profile and only staged programs, preserving the Windows loader's system paths.
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
        }}
        env.update(PATH=str(folder), HOME=str(p.root), USERPROFILE=str(p.root), LOCALAPPDATA=str(p.root))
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
        usage = subprocess.check_output([desktop, "--help"], cwd=p.work, env=env, timeout=10)
        assert b"Usage: pi-roam-desktop" in usage, usage
        refused = subprocess.run([desktop, "--pi", "../outside"], cwd=p.work, env=env, capture_output=True, timeout=10)
        assert refused.returncode == 1 and b"Invalid Pi name" in refused.stderr, refused
    print("Verified standalone Pi, PsychoScript, bfd, bgrep, Roam and desktop startup options")


if __name__ == "__main__":
    main()
