"""Stage Pi's stable page fonts and design tokens beside the release executable."""
import base64
import hashlib
import http.client
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "blood" / "bin"
PAGES = BIN / "pi-web"
LOCK = ROOT / "package-lock.json"
PACKAGES = (
    {
        "name": "@earendil-works/elanor-fonts",
        "version": "0.3.0",
        "url": "https://registry.npmjs.org/@earendil-works/elanor-fonts/-/elanor-fonts-0.3.0.tgz",
        "integrity": "sha512-iEdWVUR07x2g/s5HYTw4rXa+rMAcBvFg539ke15BC4ud4cEcWUXyQw9pTj/mzLvMW5Y411T4vL2BjqB9XJyMTQ==",
    },
    {
        "name": "@earendil-works/design-tokens",
        "version": "0.2.3",
        "url": "https://registry.npmjs.org/@earendil-works/design-tokens/-/design-tokens-0.2.3.tgz",
        "integrity": "sha512-Arx9Et4NlM85lMQSXv1YcVlG/f6AltWx6neT1H5Q0cu4a73Lp91EyqnvbjA1cltHMhGuOmxBh4PUFqY74GHL1g==",
    },
)
ELANOR_CSS = ("niphra-sans.css", "niphra-serif.css", "niphra-mono.css")


def check_lock():
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    for package in PACKAGES:
        entry = lock["packages"].get("node_modules/" + package["name"], {})
        for field, key in (("version", "version"), ("resolved", "url"), ("integrity", "integrity")):
            if entry.get(field) != package[key]:
                raise ValueError(f"{package['name']} {field} does not match package-lock.json")


def matches(path, integrity):
    algorithm, encoded = integrity.split("-", 1)
    if algorithm != "sha512":
        raise ValueError(f"Unsupported archive digest {algorithm}")
    return base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode("ascii") == encoded


def fetch(package):
    BIN.mkdir(parents=True, exist_ok=True)
    filename = package["url"].rsplit("/", 1)[1]
    archive = BIN / filename
    if not archive.is_file() or not matches(archive, package["integrity"]):
        with tempfile.TemporaryDirectory(dir=BIN) as folder:
            download = Path(folder) / filename
            subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "90",
                            "-o", download, package["url"]], check=True, timeout=390)
            if not matches(download, package["integrity"]):
                raise ValueError(f"{filename} does not match the package-lock archive digest")
            download.replace(archive)
    return archive


def safe_parts(name):
    parts = PurePosixPath(name).parts
    if not parts or ".." in parts or "\\" in name or ":" in name or name.startswith("/"):
        raise ValueError(f"Unsafe archive path: {name}")
    return parts


def members(archive, package):
    with tarfile.open(archive) as data:
        if package["name"] == "@earendil-works/elanor-fonts":
            for member in data:
                if not member.isfile():
                    continue
                parts = safe_parts(member.name)
                if len(parts) == 2 and parts[0] == "package" and parts[1] in ELANOR_CSS:
                    yield f"fonts/elanor/{parts[1]}", data.extractfile(member).read()
                elif (len(parts) == 3 and parts[0] == "package" and parts[2].lower().startswith("niphra")
                      and (parts[1], PurePosixPath(parts[2]).suffix) in (("files", ".woff2"), ("licenses", ".txt"))):
                    yield f"fonts/elanor/{parts[1]}/{parts[2]}", data.extractfile(member).read()
        else:
            found = False
            for member in data:
                if not member.isfile() or member.name != "package/dist/pi/tokens.css":
                    continue
                safe_parts(member.name)
                found = True
                yield "tokens.css", data.extractfile(member).read()
            if not found:
                raise ValueError("The design-tokens archive does not contain dist/pi/tokens.css")


def install(destination=PAGES):
    check_lock()
    destination = Path(destination)
    assets = {}
    for package in PACKAGES:
        archive = fetch(package)
        for relative, content in members(archive, package):
            if not content or relative in assets:
                raise ValueError(f"Missing or duplicate page asset: {relative}")
            assets[relative] = content
    if not all(f"fonts/elanor/{css}" in assets for css in ELANOR_CSS):
        raise ValueError("Missing Niphra stylesheets")
    for relative, content in assets.items():
        path = destination / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != content:
            with tempfile.TemporaryDirectory(dir=path.parent) as folder:
                temp = Path(folder) / path.name
                temp.write_bytes(content)
                temp.replace(path)
    return destination


def check_served(folder, port):
    """Check the staged server from a different working directory, without Node or a source tree."""
    def request(method, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    types = {".css": "text/css; charset=utf-8", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}
    web = folder / "pi-web"
    files = [web / "tokens.css", *(web / "fonts" / "elanor").rglob("*")]
    for file in files:
        if file.is_dir():
            continue
        path = file.relative_to(web).as_posix()
        expected = file.read_bytes()
        for prefix in ("/", "/_pi-roam/invite/", "/_p4/invite/"):
            status, headers, data = request("GET", prefix + path)
            assert status == 200 and data == expected, (path, status)
            assert headers["Content-Type"] == types[file.suffix], path
            assert headers["Cache-Control"] == "public, max-age=86400", path
            assert headers.get_all("X-Content-Type-Options") == ["nosniff"], path
    status, headers, data = request("HEAD", "/_p4/invite/tokens.css?theme=dark")
    assert status == 200 and not data and int(headers["Content-Length"]) == (web / "tokens.css").stat().st_size
    assert request("GET", "/tokens.css", {"Host": "other.invalid"})[0] == 403
    assert request("GET", "/_pi-roam/invite/../tokens.css")[0] != 200
    assert request("GET", "/fonts/elanor/files/DepartureMono-Regular.woff2")[0] != 200

    status, headers, page = request("GET", "/")
    assert status == 200 and page == (web / "index.html").read_bytes()
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    policy = headers.get_all("Content-Security-Policy")
    assert len(policy) == 1 and "'wasm-unsafe-eval'" in policy[0]
    assert "'unsafe-eval'" not in policy[0] and "sandbox" not in policy[0]
    for path in ("/?app=pi.coding", "/-/home", "/w/pi/session?view=pi.test", "/at/w/pi"):
        assert request("GET", path)[2] == page
    for path in ("/w/", "/at/w/", "/other", "/app.js", "/roam.wasm"):
        assert request("GET", path)[0] != 200, path
    # One segment after invite/ is the reference client's token route, even for a filename.
    for prefix in ("/_p4/invite/", "/_pi-roam/invite/"):
        status, headers, body = request("GET", prefix + "app.js")
        assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
        assert b"location.hash" in body and b"/_chord/web/" not in body
    assert request("POST", "/")[0] != 200
    assert request("GET", "/", {"Host": "other.invalid"})[0] == 403

    revision = (web / "base.txt").read_text(encoding="ascii")
    assert len(revision) == 64 and int(revision, 16)
    assert request("GET", "/_chord/web/base")[2] == revision.encode("ascii")
    for name, stem, mime in (("app.js", "base", "text/javascript; charset=utf-8"),
                             ("blood-core.js", "blood-core", "text/javascript; charset=utf-8"),
                             ("styles.css", "styles", types[".css"]),
                             ("roam.wasm", "roam", "application/wasm")):
        path = f"/_chord/web/{stem}.{revision}{Path(name).suffix}"
        assert f'"{path}"'.encode() in page
        status, headers, body = request("GET", path)
        assert status == 200 and body == (web / name).read_bytes(), path
        assert headers["Content-Type"] == mime and headers["X-Content-Type-Options"] == "nosniff"
        assert "immutable" in headers["Cache-Control"]
        status, head, empty = request("HEAD", path)
        assert status == 200 and not empty and int(head["Content-Length"]) == len(body)
        assert request("GET", path.replace(revision, "a" * 64))[0] != 200
        assert request("GET", "/_pi-roam/invite" + path)[0] != 200
    assert (web / "roam.wasm").read_bytes().startswith(b"\0asm\x01\0\0\0")
    assert f'"./blood-core.{revision}.js"' in (web / "app.js").read_text(encoding="utf-8")
    for path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/icons/apple-touch-icon.png"):
        assert request("GET", path)[2] == (web / "icons/apple-touch-icon.png").read_bytes()
    assert request("GET", "/manifest.webmanifest?v=3")[1]["Content-Type"] == "application/manifest+json"
    status, headers, body = request("GET", "/sw.js")
    assert status == 200 and body == (web / "sw.js").read_bytes()
    assert headers["Content-Disposition"] == "attachment" and headers["Cache-Control"] == "no-cache"
    assert "sandbox" not in headers["Content-Security-Policy"]


if __name__ == "__main__":
    print(install())
