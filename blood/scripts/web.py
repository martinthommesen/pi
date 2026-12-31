"""Build the Blood Roam browser client and stage its static assets in bin/pi-web/."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "apps" / "roam-web"
OUT = ROOT / "bin" / "pi-web"
ASSETS = ["index.html", "app.js", "styles.css", "blood-core.js", "LICENSE.blood-web.txt"]


def wasm_ld():
    found = os.environ.get("BLOOD_WASM_LD")
    if found:
        return found
    found = shutil.which("wasm-ld")
    if found:
        return found
    for candidate in sorted(Path.home().glob(".local/toolchains/wasi-sdk-*/bin/wasm-ld")):
        return str(candidate)
    for candidate in sorted(Path("/opt/homebrew/opt/llvm/bin").glob("wasm-ld")):
        return str(candidate)
    for candidate in sorted(Path("/usr/lib").glob("llvm-*/bin/wasm-ld")):
        return str(candidate)
    return None


def main():
    env = dict(os.environ)
    linker = wasm_ld()
    if not linker:
        raise SystemExit("wasm-ld not found; install LLVM lld or set BLOOD_WASM_LD")
    env["BLOOD_WASM_LD"] = linker
    OUT.mkdir(parents=True, exist_ok=True)
    wasm = OUT / "roam.wasm"
    subprocess.run(
        ["blood", "--frozen", "build", "roam.web.bw_call", "-o", str(wasm), "--emit", "cdylib",
         "--target", "wasm32-unknown-unknown", "--opt", "z", "--lto", "full"],
        cwd=ROOT, env=env, check=True, timeout=900,
    )
    for name in ASSETS:
        shutil.copyfile(APP / "web" / name, OUT / name)
    print(f"Built Pi Roam browser client in {OUT}")


if __name__ == "__main__":
    main()
