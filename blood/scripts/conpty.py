"""Install Pi's pinned Microsoft console host and import library on Windows."""
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import zipfile

# Same Microsoft.Windows.Console.ConPTY release as packages/env/daemon/build.rs.
VERSION = "1.25.261109001"
SHA256 = "3d77f535df848e44225c2a8912ac844fecb23f3057732b639f3034b587496f09"
URL = (f"https://api.nuget.org/v3-flatcontainer/microsoft.windows.console.conpty/{VERSION}/"
       f"microsoft.windows.console.conpty.{VERSION}.nupkg")
BIN = Path(__file__).resolve().parents[1] / "bin"


def install(folder=BIN):
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}[machine]
    folder.mkdir(exist_ok=True, parents=True)
    local = os.environ.get("PI_ENV_CONPTY_PACKAGE")
    file = Path(local) if local else folder / f"conpty-{VERSION}.nupkg"
    if not local and not file.exists():
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            download = Path(temp) / "conpty.nupkg"
            subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "3",
                            "--max-time", "120", "-o", download, URL], check=True, timeout=510)
            if hashlib.sha256(download.read_bytes()).hexdigest() != SHA256:
                raise ValueError("ConPTY package checksum mismatch")
            download.replace(file)
    if hashlib.sha256(file.read_bytes()).hexdigest() != SHA256:
        raise ValueError("ConPTY package checksum mismatch")
    with zipfile.ZipFile(file) as package:
        for entry in (f"runtimes/win-{arch}/native/conpty.dll",
                      f"runtimes/win-{arch}/lib/uap10.0/conpty.lib",
                      f"build/native/runtimes/{arch}/OpenConsole.exe"):
            out = folder / Path(entry).name
            data = package.read(entry)
            if not out.exists() or out.read_bytes() != data:
                out.write_bytes(data)
    return folder


def configure():
    if os.name == "nt":
        folder = install()
        os.environ["LIB"] = str(folder) + os.pathsep + os.environ.get("LIB", "")


if __name__ == "__main__":
    print(install())
