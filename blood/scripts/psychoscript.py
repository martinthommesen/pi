"""Stage the unmodified pure Blood VM from Anomaly's nested PsychoScript workspace."""
import hashlib
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent.parent
PS = ROOT / "psychoscript"
COMMIT = "aebf7d674d4c1467d543d125d1b00e3827797ac8"
SHA256 = "387515a00d579b8ace1d3096f99857185224ec4b37eb9f01a28ee06e75e6aaa7"


def stage():
    cache = ROOT / "bin"
    cache.mkdir(exist_ok=True)
    archive = cache / f"psychoscript-{COMMIT}.tar.gz"
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        url = f"https://codeload.github.com/anomalyco/psychoscript/tar.gz/{COMMIT}"
        with tempfile.TemporaryDirectory(dir=cache) as temp:
            download = Path(temp) / "source.tar.gz"
            subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "120",
                            "-o", download, url], check=True, timeout=510)
            if hashlib.sha256(download.read_bytes()).hexdigest() != SHA256:
                raise ValueError("PsychoScript source archive does not match the pinned digest")
            download.replace(archive)
    prefix = f"psychoscript-{COMMIT}/blood/psychoscript/src/"
    with tarfile.open(archive) as data:
        license_file = data.extractfile(f"psychoscript-{COMMIT}/LICENSE")
        (cache / "LICENSE-psychoscript").write_bytes(license_file.read())
        for member in data:
            if not member.isfile() or not member.name.startswith(prefix) or not member.name.endswith(".blood"):
                continue
            relative = Path(member.name[len(prefix):])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Invalid source path")
            path = PS / "vm" / "src" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            content = data.extractfile(member).read()
            if not path.exists() or path.read_bytes() != content:
                path.write_bytes(content)


def build():
    stage()
    subprocess.run(["blood", "pkg", "fetch"], cwd=PS, check=True, timeout=300)
    for args in (["check", "worker"], ["lint", "worker"]):
        subprocess.run(["blood", "--frozen", *args], cwd=PS, check=True, timeout=600)
    binary = ROOT / "bin" / ("pi-psychoscript.exe" if os.name == "nt" else "pi-psychoscript")
    subprocess.run(["blood", "--frozen", "build", "pi.worker.main", "-o", binary],
                   cwd=PS, check=True, timeout=1200)
    return binary


if __name__ == "__main__":
    print(build())
