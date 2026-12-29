"""Install the exact typed model catalog used by the Pi Nix package beside the executable."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PIN = ROOT / "nix" / "model-catalog.json"
CATALOG = ROOT / "blood" / "bin" / "pi-models.json"


def install():
    revision = json.loads(PIN.read_text(encoding="utf-8"))["revision"]
    if not re.fullmatch(r"sha256-[0-9a-f]{64}", revision):
        raise ValueError(f"Malformed catalog revision in {PIN}")

    def verified(path):
        return path.is_file() and "sha256-" + hashlib.sha256(path.read_bytes()).hexdigest() == revision

    if not verified(CATALOG):
        CATALOG.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CATALOG.parent) as folder:
            target = Path(folder) / "catalog.json"
            url = f"https://pi.dev/api/models/revisions/{revision}?types=chat,image,classifier"
            subprocess.run(["curl", "-q", "-fsSL", "--retry", "3", "--max-time", "90",
                            "--proto", "=https", "-o", target, url], check=True, timeout=390)
            if not verified(target):
                raise ValueError("Downloaded model catalog does not match the repository pin")
            target.replace(CATALOG)
    return CATALOG


if __name__ == "__main__":
    print(install())
