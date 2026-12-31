"""Build the Blood Roam browser client and stage its static assets in bin/pi-web/."""
import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "apps" / "roam-web" / "web"
PUBLIC = ROOT.parent / "apps" / "roam" / "src" / "web" / "public"
OUT = ROOT / "bin" / "pi-web"
ASSETS = ("index.html", "app.js", "styles.css", "blood-core.js", "LICENSE.blood-web.txt")
INSTALLABLE = ("manifest.webmanifest", "sw.js", "icons/favicon.svg", "icons/apple-touch-icon.png",
               "icons/icon-192.png", "icons/icon-512.png")
FILES = (*ASSETS, *INSTALLABLE, "roam.wasm", "base.txt")
MAX_ASSET = 4 * 1024 * 1024
PLACEHOLDER = b"__PI_ROAM_BUNDLE_REVISION__"
WASM_HEADER = b"\0asm\x01\0\0\0"


def mac_toolchain(folder):
    """Install the WebAssembly compiler and linker from a verified SDK into this build's scratch directory."""
    name = "wasi-sdk-35.0-arm64-macos"
    digest = "257b6c4cf1fa06006418c59e7c53a5ccf7d7020a8f18698ddef5550c17db3109"
    archive = OUT.parent / f"{name}.tar.gz"
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        url = f"https://github.com/WebAssembly/wasi-sdk/releases/download/wasi-sdk-35/{archive.name}"
        path = folder / archive.name
        subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "300",
                        "-o", path, url], check=True, timeout=1230)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("WASI SDK archive does not match the pinned digest")
        path.replace(archive)
    # lld selects its driver by argv[0]. Preserve the paths relative to bin/ for dylibs and Clang's headers.
    tools = {"bin/lld": "bin/wasm-ld", "bin/clang-23": "bin/clang"}
    libraries = {"lib/libLLVM.23.1-wasi-sdk.dylib", "lib/libedit.0.dylib", "lib/libclang-cpp.23.1-wasi-sdk.dylib"}
    with tarfile.open(archive, "r|gz") as sdk:
        for member in sdk:
            if not member.isfile() or not member.name.startswith(name + "/"):
                continue
            file = member.name[len(name) + 1:]
            if file not in tools and file not in libraries and not file.startswith("lib/clang/23/include/"):
                continue
            if ".." in Path(file).parts:
                raise ValueError("Invalid WASI SDK path")
            target = folder / tools.get(file, file)
            target.parent.mkdir(parents=True, exist_ok=True)
            with sdk.extractfile(member) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            if file in tools:
                target.chmod(0o755)
    return folder / "bin"


def wasm_compiler(path):
    if not path or not os.access(path, os.X_OK):
        return False
    targets = subprocess.run([path, "--print-targets"], capture_output=True, timeout=15)
    return targets.returncode == 0 and re.search(rb"(?m)^\s*wasm32\s", targets.stdout) is not None


def wasm_env(folder):
    """Select tools for the browser build only. Some versions of Apple Clang lack the wasm32 backend."""
    env = os.environ.copy()
    linker = env.get("BLOOD_WASM_LD") or shutil.which("wasm-ld")
    if sys.platform == "darwin" and platform.machine() == "arm64":
        local = Path.home() / ".local/toolchains/wasi-sdk-35.0-arm64-macos/bin"
        llvm = Path("/opt/homebrew/opt/llvm/bin")
        compiler = env.get("BLOOD_CC") or next((path for path in (
            shutil.which("clang"), local / "clang", llvm / "clang") if wasm_compiler(path)), None)
        linker = linker or next((path for path in (
            local / "wasm-ld", Path("/opt/homebrew/opt/lld/bin/wasm-ld"), llvm / "wasm-ld") if path.is_file()), None)
        if not compiler or not linker:
            sdk = mac_toolchain(folder)
            compiler = compiler or sdk / "clang"
            linker = linker or sdk / "wasm-ld"
        env["BLOOD_CC"] = str(compiler)
    elif not linker and Path("/usr/lib/llvm-19/bin/wasm-ld").is_file():
        linker = "/usr/lib/llvm-19/bin/wasm-ld"
    if not linker:
        raise SystemExit("wasm-ld not found; install LLVM lld or set BLOOD_WASM_LD")
    env["BLOOD_WASM_LD"] = str(linker)
    return env


def bundle_revision(files):
    """Hash the served bytes, with the bundle's own name still a placeholder."""
    digest = hashlib.sha256()
    for name in sorted(files):
        if name != "base.txt":
            digest.update(name.encode("ascii") + b"\0")
            digest.update(hashlib.sha256(files[name]).digest())
    return digest.hexdigest().encode("ascii")


def bundle(wasm):
    """Give the page and its service worker a single content revision for all four interdependent files."""
    files = {name: (APP / name).read_bytes() for name in ASSETS}
    files["roam.wasm"] = wasm
    for name in INSTALLABLE:
        files[name] = (PUBLIC / name).read_bytes()
    if any(PLACEHOLDER in files[name] for name in ("index.html", "app.js")):
        raise ValueError("Reserved bundle placeholder in page source")
    revision = PLACEHOLDER.decode("ascii")
    base = "/_chord/web/"
    core = f"blood-core.{revision}.js"
    module = f"roam.{revision}.wasm"
    script = files["app.js"].decode("utf-8")
    html = files["index.html"].decode("utf-8")
    if script.count('"./blood-core.js"') != 1:
        raise ValueError("Missing Blood Web import")
    files["app.js"] = script.replace('"./blood-core.js"', f'"./{core}"').encode("utf-8")
    for local, remote in (("app.js", f"base.{revision}.js"), ("styles.css", f"styles.{revision}.css"),
                          ("roam.wasm", module)):
        if html.count(f'"./{local}"') != 1:
            raise ValueError(f"Missing page reference to {local}")
        html = html.replace(f'"./{local}"', f'"{base}{remote}"')
    # The browser and the offline worker discover all files from the page, including the imported module.
    preload = (f'<link rel="modulepreload" href="{base}{core}">\n'
               f'  <link rel="preload" as="fetch" href="{base}{module}" crossorigin>\n')
    files["index.html"] = html.replace("</head>", f"  {preload}</head>").encode("utf-8")
    files["base.txt"] = bundle_revision(files)
    for name in ("index.html", "app.js"):
        files[name] = files[name].replace(PLACEHOLDER, files["base.txt"])
    return files


def validate(files):
    """Enforce the same bounds as the native host and reject mixed revisions before installation."""
    for name in FILES:
        if not 0 < len(files[name]) <= MAX_ASSET:
            raise ValueError(f"{name} is empty or exceeds the Roam page asset limit")
    revision = files["base.txt"]
    if not re.fullmatch(b"[0-9a-f]{64}", revision):
        raise ValueError("Invalid pi-web/base.txt revision")
    if not files["roam.wasm"].startswith(WASM_HEADER):
        raise ValueError("Invalid pi-web/roam.wasm header")
    canonical = files.copy()
    for name in ("index.html", "app.js"):
        canonical[name] = files[name].replace(revision, PLACEHOLDER)
    if bundle_revision(canonical) != revision:
        raise ValueError("Roam browser files do not match the pi-web/base.txt revision")


def publish(files, destination):
    """Stage a complete version beside the previous one, retaining shared fonts and tokens."""
    validate(files)
    destination = Path(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".pi-web-") as folder:
        pending = Path(folder) / "new"
        backup = Path(folder + ".old")
        existing = os.path.lexists(destination)
        if existing:
            # A link anywhere in the old output must never direct a write outside the build directory.
            for root, dirs, names in os.walk(destination, followlinks=False):
                for path in [Path(root), *(Path(root) / name for name in dirs + names)]:
                    info = path.lstat()
                    if (not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
                            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        raise ValueError(f"Unexpected link or special file in browser output: {path}")
            shutil.copytree(destination, pending, symlinks=True)
        for name, data in files.items():
            target = pending / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if existing:
            os.rename(destination, backup)
        try:
            os.rename(pending, destination)
        except OSError:
            if existing:
                os.rename(backup, destination)
            raise
        if existing:
            shutil.rmtree(backup)


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as temp:
        folder = Path(temp)
        wasm = folder / "roam.wasm"
        subprocess.run(
            ["blood", "--frozen", "build", "roam.web.bw_call", "-o", str(wasm), "--emit", "cdylib",
             "--target", "wasm32-unknown-unknown", "--opt", "z", "--lto", "full"],
            cwd=ROOT, env=wasm_env(folder), check=True, timeout=900,
        )
        publish(bundle(wasm.read_bytes()), OUT)
    print(f"Built Pi Roam browser client in {OUT}")


if __name__ == "__main__":
    main()
