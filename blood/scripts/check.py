"""Release builds and black-box checks shared by local runs and GitHub Actions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"


def build(entry, name):
    binary = BIN / (name + (".exe" if os.name == "nt" else ""))
    subprocess.run(["blood", "--frozen", "build", entry, "-o", binary],
                   cwd=ROOT, check=True, timeout=900)
    return binary


def main():
    BIN.mkdir(exist_ok=True)
    pi = build("pi.coding.main", "pi")
    daemon = build("pi.envd.main", "pi-env")
    with tempfile.TemporaryDirectory() as folder:
        version = subprocess.check_output([pi, "--version"], text=True, cwd=folder, timeout=10)
        if version.strip() != "1.12.0":
            raise RuntimeError(f"unexpected version {version!r}")
        paths = json.loads(subprocess.check_output(
            [daemon, "paths", "--state", folder, "--json"], cwd=folder, timeout=10))
        if paths["data"] != folder or paths["state"] != folder or Path(paths["tools"]).name != "tools":
            raise RuntimeError(f"unexpected pi-env paths {paths!r}")


if __name__ == "__main__":
    main()
