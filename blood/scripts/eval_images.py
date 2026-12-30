"""Build the two Linux eval images with identical, locally compiled runtimes."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import documents

ROOT = Path(__file__).resolve().parents[1]
PROGRAMS = ("pi-evals", "pi-fetch", "bgrep", "bfd")


def stage(folder):
    runtime = folder / "runtime"
    app = runtime / "app"
    app.mkdir(parents=True)
    (runtime / "tmp").mkdir()
    shared = {Path("/etc/ssl/certs/ca-certificates.crt")}
    for program in PROGRAMS:
        src = ROOT / "bin" / program
        dst = (folder if program == "pi-evals" else app) / program
        shutil.copyfile(src, dst)
        dst.chmod(0o555)
        result = subprocess.run(["ldd", src], capture_output=True, text=True, check=True, timeout=15)
        if "not found" in result.stdout:
            raise RuntimeError(f"Missing a dynamic library for {program}")
        for path in re.findall(r"(?:^|\s)(/\S+)\s+\(0x", result.stdout):
            if not path.startswith(("/lib/", "/lib64/", "/usr/lib/")):
                raise ValueError(f"Unexpected system library location for {program}")
            shared.add(Path(path))
    for src in shared:
        dst = runtime / src.relative_to("/")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    shutil.copyfile(ROOT / "bin" / "pi-models.json", app / "pi-models.json")
    # No source tree, eval definitions, tests, credential files or host mounts.
    documents.install(folder / "docs")
    shutil.copyfile(ROOT / "evals" / "Dockerfile", folder / "Dockerfile")
    for path in folder.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        elif path.parent != app or path.name not in PROGRAMS:
            path.chmod(0o555 if path.name.startswith("ld-linux") else 0o444)


def build():
    if sys.platform != "linux":
        raise RuntimeError("Build the Linux evaluation images on a Linux host with its native binaries.")
    with tempfile.TemporaryDirectory() as temp:
        stage(Path(temp))
        for target in ("without_docs", "with_docs"):
            name = f"pi-blood-evals-{target.replace('_', '-')}:local"
            subprocess.run(["docker", "build", "--network", "none", "--target", target, "-t", name, "."],
                           cwd=temp, check=True, timeout=180)


if __name__ == "__main__":
    build()
