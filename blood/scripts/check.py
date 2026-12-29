"""Release builds and black-box checks shared by local runs and GitHub Actions."""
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
    with tempfile.TemporaryDirectory() as folder:
        version = subprocess.check_output([pi, "--version"], text=True, cwd=folder, timeout=10)
        if version.strip() != "1.12.0":
            raise RuntimeError(f"unexpected version {version!r}")


if __name__ == "__main__":
    main()
