"""Install Anomaly's Blood search executables beside pi from pinned releases."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

BIN = Path(__file__).resolve().parents[1] / "bin"
# https://anoma.ly/release/{app}/cli/stable.json
PINS = {
    "bgrep": ("0.1.9", {
        "linux-x64-baseline": "5978cab207bc2549862cc77b6cad35e3d65152338894b054bedbbc08f52f4802",
        "linux-arm64": "ed2705dd278fcbf027e82de9860c0a25935fba0586cabb504ddf240d2f95bea4",
        "macos-arm64": "dee688d0274f37107aac96eafc5f37cba7df2dbac00aa06e11bc685c518c37d1",
        "windows-x64": "29273ae076bcbbf5a9d82dd2301fdd87c18a39e2429a71e727b3a8647c03f4d2",
    }),
    "bfd": ("0.1.5", {
        "linux-x64-baseline": "f53ac8f69e20baee2298f77331cf1f13ba5caaffb278b3732c4d122155bfc7bb",
        "linux-arm64": "99146f3c0df48f9dab98eb3eb916d80a097b4d121a2afd2196fccd64c022040d",
        "macos-arm64": "f9a70153ac93bd2ad71ae68bff830117fbd78c62e0a64cb697902459f2bd5ac7",
        "windows-x64": "a36bdab3f23c37924e2676656173fbf808bdf711563c05f5d661b62cf7c2bdef",
    }),
}


def target():
    system = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}[platform.system()]
    cpu = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    return "linux-x64-baseline" if (system, cpu) == ("linux", "x64") else f"{system}-{cpu}"


def install():
    BIN.mkdir(exist_ok=True)
    system = target()
    for name, (version, pins) in PINS.items():
        digest = pins[system]
        ext = "zip" if os.name == "nt" else "tar.gz"
        filename = f"{name}-{version}-{system}.{ext}"
        url = f"https://anoma.ly/release/{name}/files/{digest}/{filename}"
        binary = name + (".exe" if os.name == "nt" else "")
        archive = BIN / filename
        with tempfile.TemporaryDirectory(dir=BIN) as folder:
            if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                path = Path(folder) / filename
                subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "90",
                                "-o", path, url], check=True, timeout=390)
                if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Invalid checksum for {filename}")
                path.replace(archive)
            # Never extract arbitrary paths from archives.
            exe = Path(folder) / binary
            with exe.open("wb") as dst:
                if ext == "zip":
                    with zipfile.ZipFile(archive) as data:
                        member, = (n for n in data.namelist() if Path(n).name == binary)
                        with data.open(member) as src:
                            shutil.copyfileobj(src, dst)
                else:
                    with tarfile.open(archive) as data:
                        member, = (m for m in data if m.isfile() and Path(m.name).name == binary)
                        with data.extractfile(member) as src:
                            shutil.copyfileobj(src, dst)
            exe.chmod(0o755)
            exe.replace(BIN / binary)
        subprocess.run([BIN / binary, "--version"], check=True, timeout=10)


if __name__ == "__main__":
    install()
