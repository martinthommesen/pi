"""Stage, install, verify and remove a standalone Blood release."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile

import web

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
EXT = ".exe" if os.name == "nt" else ""
PROGRAMS = (
    "pi", "pi-env", "pi-fetch", "pi-psychoscript", "bgrep", "bfd",
    "pi-roam", "pi-roam-desktop", "pi-chord", "pi-durable", "pi-store", "pi-evals",
)
DATA = ("pi-models.json",)
WINDOWS_RUNTIME = (("conpty.dll", "0644"), ("OpenConsole.exe", "0755"))
DOCS = "pi-docs"
DOC_SUFFIXES = {".md", ".blood", ".json"}
WEB = "pi-web"
WEB_SUFFIXES = {".css", ".woff2", ".txt"}
WEB_FONTS = (
    WEB + "/fonts/elanor/niphra-sans.css",
    WEB + "/fonts/elanor/niphra-serif.css",
    WEB + "/fonts/elanor/niphra-mono.css",
)
WEB_SHARED = (WEB + "/tokens.css", *WEB_FONTS)
WEB_CLIENT = tuple(f"{WEB}/{name}" for name in web.FILES)
WEB_REQUIRED = (*WEB_SHARED, *WEB_CLIENT)
MANIFEST = "manifest.json"
FORMAT = 2
PRODUCT = "pi-blood"
SHA256 = re.compile(r"[0-9a-f]{64}")
MODES = {"0755", "0644"}
LINK = "symbolic link, junction or reparse point"
REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
READONLY = getattr(stat, "FILE_ATTRIBUTE_READONLY", 0x1)


class InstallError(Exception):
    """A refused or invalid staging, installation or removal operation."""


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def lstat(path):
    try:
        return Path(path).lstat()
    except FileNotFoundError:
        return None


def is_reparse(path, found=None):
    if found is None:
        found = lstat(path)
    if found is None:
        return False
    if stat.S_ISLNK(found.st_mode):
        return True
    if os.name == "nt":
        if getattr(found, "st_file_attributes", 0) & REPARSE_POINT:
            return True
        if getattr(found, "st_reparse_tag", 0):
            return True
        is_junction = getattr(os.path, "isjunction", None)
        if is_junction is not None:
            try:
                if is_junction(path):
                    return True
            except OSError:
                pass
        is_junction = getattr(Path(path), "is_junction", None)
        if is_junction is not None:
            try:
                if is_junction():
                    return True
            except OSError:
                pass
    return False


def unique_sibling(parent, prefix):
    while True:
        candidate = Path(parent) / (prefix + secrets.token_hex(6))
        if lstat(candidate) is None:
            return candidate


def is_readonly(found):
    return os.name == "nt" and bool((getattr(found, "st_file_attributes", 0) or 0) & READONLY)


def safe_path(path, source=BIN):
    """Resolve a user path and refuse links, roots, the home folder and repository overlaps."""
    raw = Path(path).expanduser()
    if is_reparse(raw):
        raise InstallError(f"Refusing {LINK}: {raw}")
    path = raw.resolve()
    if is_reparse(path):
        raise InstallError(f"Refusing {LINK}: {path}")
    source = Path(source).resolve()
    repository = ROOT.resolve()
    repository_root = repository.parent
    home = Path.home().resolve()
    if path == Path(path.anchor):
        raise InstallError(f"Refusing filesystem root: {path}")
    if path == home:
        raise InstallError(f"Refusing the home directory: {path}")
    for protected in (source, repository, repository_root):
        if path == protected or path.is_relative_to(protected) or protected.is_relative_to(path):
            raise InstallError(f"Refusing path overlapping {protected}: {path}")
    return path


def relative_path(path):
    return (
        bool(path)
        and "\\" not in path
        and ":" not in path
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )


def allowed_path(path):
    if path in {name + EXT for name in PROGRAMS} | set(DATA):
        return True
    if os.name == "nt" and path in {name for name, _ in WINDOWS_RUNTIME}:
        return True
    if path in WEB_CLIENT:
        return True
    for root, suffixes in ((DOCS, DOC_SUFFIXES), (WEB, WEB_SUFFIXES)):
        if path.startswith(root + "/"):
            relative = path[len(root) + 1:]
            return relative_path(relative) and Path(relative).suffix in suffixes
    return False


def validate_path(path):
    if not isinstance(path, str) or not path or "\\" in path or ":" in path:
        raise InstallError(f"Invalid manifest path: {path!r}")
    if path.startswith("/") or any(part in ("", ".", "..") for part in path.split("/")):
        raise InstallError(f"Invalid manifest path: {path!r}")
    if not allowed_path(path):
        raise InstallError(f"Manifest names a file outside the Blood release: {path}")


def expected_mode(path):
    if path in {name + EXT for name in PROGRAMS}:
        return "0755"
    if os.name == "nt":
        for name, mode in WINDOWS_RUNTIME:
            if path == name:
                return mode
    return "0644"


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {"format", "product", "files"}:
        raise InstallError("Invalid manifest fields")
    if type(manifest["format"]) is not int or manifest["format"] not in (1, FORMAT) or manifest["product"] != PRODUCT:
        raise InstallError("Unsupported manifest format or product")
    files = manifest["files"]
    if not isinstance(files, list) or not files:
        raise InstallError("Manifest has no files")
    seen = set()
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != {"path", "size", "sha256", "mode"}:
            raise InstallError("Invalid manifest file entry")
        path = entry["path"]
        validate_path(path)
        if path in seen:
            raise InstallError(f"Duplicate manifest path: {path}")
        seen.add(path)
        if not isinstance(entry["size"], int) or isinstance(entry["size"], bool) or entry["size"] < 0:
            raise InstallError(f"Invalid size for {path}")
        if not isinstance(entry["sha256"], str) or SHA256.fullmatch(entry["sha256"]) is None:
            raise InstallError(f"Invalid SHA-256 for {path}")
        if not isinstance(entry["mode"], str) or entry["mode"] not in MODES or entry["mode"] != expected_mode(path):
            raise InstallError(f"Invalid mode for {path}")
    # Check the previous layout before replacing a pre-browser installation during an upgrade.
    required = {name + EXT for name in PROGRAMS} | set(DATA) | {DOCS + "/README.md"} | set(WEB_SHARED)
    if manifest["format"] == FORMAT:
        required.update(WEB_CLIENT)
    elif any(Path(path).suffix not in WEB_SUFFIXES for path in seen.intersection(WEB_CLIENT)):
        raise InstallError("Unexpected browser client in a format 1 installation")
    if os.name == "nt":
        required |= {name for name, _ in WINDOWS_RUNTIME}
    missing = sorted(required - seen)
    if missing:
        raise InstallError(f"Manifest is missing required files: {', '.join(missing)}")
    return manifest


def read_manifest(folder):
    path = Path(folder) / MANIFEST
    found = lstat(path)
    if found is None:
        raise InstallError(f"Missing {MANIFEST} in {folder}")
    if is_reparse(path, found):
        raise InstallError(f"Refusing {LINK}: {path}")
    if not stat.S_ISREG(found.st_mode):
        raise InstallError(f"{path} is not a regular file")
    if found.st_size > 16 * 1024 * 1024:
        raise InstallError(f"{path} is too large")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InstallError(f"Invalid JSON in {path}: {error}") from error
    return validate_manifest(manifest)


def manifest_bytes(entries):
    files = sorted(entries, key=lambda entry: entry["path"].encode("utf-8"))
    manifest = {"format": FORMAT, "product": PRODUCT, "files": files}
    return (json.dumps(manifest, indent=2, ensure_ascii=True) + "\n").encode("utf-8")


def require_regular(path):
    found = lstat(path)
    if found is None:
        raise InstallError(f"Missing release file: {path}")
    if is_reparse(path, found):
        raise InstallError(f"Refusing {LINK} in release: {path}")
    if not stat.S_ISREG(found.st_mode):
        raise InstallError(f"Release file is not regular: {path}")
    return found


def check_catalog(path):
    require_regular(path)
    pin = ROOT.parent / "nix" / "model-catalog.json"
    try:
        revision = json.loads(pin.read_text(encoding="utf-8"))["revision"]
    except (OSError, KeyError, json.JSONDecodeError) as error:
        raise InstallError(f"Cannot read the model catalog pin {pin}: {error}") from error
    if not isinstance(revision, str) or re.fullmatch(r"sha256-[0-9a-f]{64}", revision) is None:
        raise InstallError(f"Malformed catalog revision in {pin}")
    if "sha256-" + sha256(path) != revision:
        raise InstallError(f"{path} does not match the pinned model catalog")


def copy_file(source, target, mode):
    require_regular(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with Path(source).open("rb") as src, Path(target).open("wb") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    target.chmod(int(mode, 8))


def collect_tree(source, prefix, suffixes, label):
    files = {}

    def walk(folder, relative=""):
        for entry in sorted(os.scandir(folder), key=lambda item: item.name):
            found = entry.stat(follow_symlinks=False)
            path = f"{relative}/{entry.name}" if relative else entry.name
            if not relative_path(path):
                raise InstallError(f"Invalid {label} path: {path}")
            if is_reparse(Path(entry.path), found):
                raise InstallError(f"Refusing {LINK} in {label}: {entry.path}")
            if stat.S_ISDIR(found.st_mode):
                walk(Path(entry.path), path)
            elif stat.S_ISREG(found.st_mode):
                if Path(entry.name).suffix in suffixes or (prefix == WEB and path in web.FILES):
                    files[prefix + "/" + path] = Path(entry.path)
            else:
                raise InstallError(f"Unsupported {label} entry: {entry.path}")

    walk(Path(source))
    return files


def check_browser(folder):
    # Check each size before reading any module, including when verifying an unpacked archive.
    for name in WEB_REQUIRED:
        if not 0 < require_regular(folder / name).st_size <= web.MAX_ASSET:
            raise InstallError(f"{name} is empty or exceeds the Roam page asset limit")
    try:
        web.validate({name: (folder / WEB / name).read_bytes() for name in web.FILES})
    except ValueError as error:
        raise InstallError(str(error)) from error


def validate_source(source):
    source = Path(source)
    found = lstat(source)
    if found is None or is_reparse(source, found) or not stat.S_ISDIR(found.st_mode):
        raise InstallError(f"Release directory is not a directory: {source}")
    for name in PROGRAMS:
        require_regular(source / (name + EXT))
    for name in DATA:
        require_regular(source / name)
        if name == "pi-models.json":
            check_catalog(source / name)
    if os.name == "nt":
        for name, _ in WINDOWS_RUNTIME:
            require_regular(source / name)
    files = {}
    docs = source / DOCS
    found = lstat(docs)
    if found is None or is_reparse(docs, found) or not stat.S_ISDIR(found.st_mode):
        raise InstallError(f"Missing documentation directory: {docs}")
    for path, origin in collect_tree(docs, DOCS, DOC_SUFFIXES, "documentation").items():
        validate_path(path)
        files[path] = origin
    if DOCS + "/README.md" not in files:
        raise InstallError(f"Missing {DOCS}/README.md in {source}")
    web = source / WEB
    found = lstat(web)
    web_files = {}
    if found is not None:
        if is_reparse(web, found):
            raise InstallError(f"Refusing {LINK} in web assets: {web}")
        if not stat.S_ISDIR(found.st_mode):
            raise InstallError(f"Web asset directory is not a directory: {web}")
        web_files = collect_tree(web, WEB, WEB_SUFFIXES, "web assets")
    for required in WEB_REQUIRED:
        if required not in web_files:
            raise InstallError(f"Missing {required} in {source}")
    check_browser(source)
    for path, origin in web_files.items():
        validate_path(path)
        files[path] = origin
    return files


def make_parents(directory):
    missing = []
    current = Path(directory)
    while lstat(current) is None:
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    Path(directory).mkdir(parents=True, exist_ok=True)
    return missing


def remove_created_parents(created):
    for directory in created:
        try:
            directory.rmdir()
        except OSError:
            pass


def discard_tree(path):
    try:
        found = lstat(path)
        if found is None or is_reparse(path, found):
            return
        if stat.S_ISDIR(found.st_mode):
            shutil.rmtree(path)
        else:
            Path(path).unlink()
    except OSError:
        pass


def remove_tree(path):
    found = lstat(path)
    if found is None:
        return
    if is_reparse(path, found):
        raise InstallError(f"Refusing {LINK}: {path}")
    if stat.S_ISDIR(found.st_mode):
        shutil.rmtree(path)
    else:
        Path(path).unlink()


def write_release(folder, source, files):
    copied = {}
    for name in PROGRAMS:
        filename = name + EXT
        copy_file(source / filename, folder / filename, "0755")
        copied[filename] = "0755"
    for name in DATA:
        copy_file(source / name, folder / name, "0644")
        copied[name] = "0644"
    if os.name == "nt":
        for name, mode in WINDOWS_RUNTIME:
            copy_file(source / name, folder / name, mode)
            copied[name] = mode
    for path in sorted(files, key=lambda item: item.encode("utf-8")):
        copy_file(files[path], folder / path, "0644")
        copied[path] = "0644"
    entries = []
    for path, mode in copied.items():
        target = folder / path
        entries.append({
            "path": path,
            "size": target.stat().st_size,
            "sha256": sha256(target),
            "mode": mode,
        })
    (folder / MANIFEST).write_bytes(manifest_bytes(entries))
    (folder / MANIFEST).chmod(0o644)
    for root, directories, _ in os.walk(folder):
        Path(root).chmod(0o755)
        for name in directories:
            (Path(root) / name).chmod(0o755)
    verify(folder)


def stage(folder, source=BIN):
    """Copy the explicit release set atomically and write a deterministic manifest."""
    folder = safe_path(folder, source)
    source = Path(source)
    files = validate_source(source)
    found = lstat(folder)
    if found is not None:
        if is_reparse(folder, found) or not stat.S_ISDIR(found.st_mode):
            raise InstallError(f"Staging destination is not a directory: {folder}")
        if any(folder.iterdir()):
            raise InstallError(f"Staging destination is not empty: {folder}")

    created = make_parents(folder.parent)
    temporary = None
    backup = None
    try:
        temporary = Path(tempfile.mkdtemp(prefix=f".{folder.name}.stage-", dir=folder.parent))
        write_release(temporary, source, files)
        if found is not None:
            backup = unique_sibling(folder.parent, f".{folder.name}.old-")
            os.rename(folder, backup)
        try:
            os.rename(temporary, folder)
            temporary = None
        except OSError:
            if backup is not None:
                os.rename(backup, folder)
                backup = None
            raise
        if backup is not None:
            remove_tree(backup)
            backup = None
        return folder
    finally:
        if temporary is not None:
            discard_tree(temporary)
        if backup is not None and lstat(folder) is None:
            try:
                os.rename(backup, folder)
            except OSError:
                pass
        remove_created_parents(created)


def scan(folder):
    files = {}
    directories = {}

    def walk(current, relative=""):
        for entry in sorted(os.scandir(current), key=lambda item: item.name):
            path = f"{relative}/{entry.name}" if relative else entry.name
            found = entry.stat(follow_symlinks=False)
            if is_reparse(Path(entry.path), found):
                raise InstallError(f"Refusing {LINK} in installation: {path}")
            if stat.S_ISDIR(found.st_mode):
                directories[path] = found
                walk(Path(entry.path), path)
            elif stat.S_ISREG(found.st_mode):
                if is_readonly(found):
                    raise InstallError(f"Read-only file in installation: {path}")
                files[path] = found
            else:
                raise InstallError(f"Unsupported entry in installation: {path}")

    walk(Path(folder))
    return files, directories


def verify(folder):
    """Check the manifest, exact tree, sizes, hashes and POSIX modes."""
    folder = Path(folder)
    found = lstat(folder)
    if found is None:
        raise InstallError(f"Installation does not exist: {folder}")
    if is_reparse(folder, found):
        raise InstallError(f"Refusing {LINK}: {folder}")
    if not stat.S_ISDIR(found.st_mode):
        raise InstallError(f"Installation is not a directory: {folder}")
    manifest = read_manifest(folder)
    if os.name != "nt" and stat.S_IMODE(found.st_mode) != 0o755:
        raise InstallError(f"Mode mismatch for installation directory: {folder}")
    expected = {entry["path"]: entry for entry in manifest["files"]}
    files, directories = scan(folder)
    manifest_found = files.get(MANIFEST)
    if manifest_found is None:
        raise InstallError(f"Missing {MANIFEST} in {folder}")
    if os.name != "nt" and stat.S_IMODE(manifest_found.st_mode) != 0o644:
        raise InstallError(f"Mode mismatch for {MANIFEST}")
    del files[MANIFEST]
    missing = sorted(set(expected) - set(files))
    extra = sorted(set(files) - set(expected))
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {', '.join(missing[:5])}")
        if extra:
            details.append(f"extra {', '.join(extra[:5])}")
        raise InstallError(f"Installation files do not match the manifest: {'; '.join(details)}")
    expected_dirs = set()
    for path in expected:
        parts = path.split("/")[:-1]
        for index in range(1, len(parts) + 1):
            expected_dirs.add("/".join(parts[:index]))
    if set(directories) != expected_dirs:
        extra_dirs = sorted(set(directories) - expected_dirs)
        missing_dirs = sorted(expected_dirs - set(directories))
        details = []
        if missing_dirs:
            details.append(f"missing {', '.join(missing_dirs[:5])}")
        if extra_dirs:
            details.append(f"extra {', '.join(extra_dirs[:5])}")
        raise InstallError(f"Installation directories do not match the manifest: {'; '.join(details)}")
    if os.name != "nt":
        for path, directory in directories.items():
            if stat.S_IMODE(directory.st_mode) != 0o755:
                raise InstallError(f"Mode mismatch for directory {path}")
    for path, entry in expected.items():
        found = files[path]
        if found.st_size != entry["size"]:
            raise InstallError(f"Size mismatch for {path}")
        if sha256(folder / path) != entry["sha256"]:
            raise InstallError(f"SHA-256 mismatch for {path}")
        if os.name != "nt" and stat.S_IMODE(found.st_mode) != int(entry["mode"], 8):
            raise InstallError(f"Mode mismatch for {path}")
    if manifest["format"] == FORMAT:
        check_browser(folder)
    return manifest


def install(destination, source=BIN):
    """Install or replace a managed Blood release; return whether anything changed."""
    path = safe_path(destination, source)
    source = Path(source)
    files = validate_source(source)
    existing = None
    found = lstat(path)
    if found is not None:
        if is_reparse(path, found):
            raise InstallError(f"Refusing {LINK}: {path}")
        if not stat.S_ISDIR(found.st_mode):
            raise InstallError(f"Refusing to replace non-directory: {path}")
        if any(path.iterdir()):
            try:
                existing = verify(path)
            except InstallError as error:
                raise InstallError(f"Refusing to replace {path}: {error}") from error
        else:
            existing = {}

    created = make_parents(path.parent)
    temporary = None
    backup = None
    try:
        temporary = Path(tempfile.mkdtemp(prefix=f".{path.name}.stage-", dir=path.parent))
        write_release(temporary, source, files)
        manifest = read_manifest(temporary)
        if existing is not None and existing == manifest:
            return False
        if found is not None:
            backup = unique_sibling(path.parent, f".{path.name}.old-")
            os.rename(path, backup)
        try:
            os.rename(temporary, path)
            temporary = None
        except OSError:
            if backup is not None:
                os.rename(backup, path)
                backup = None
            raise
        if backup is not None:
            remove_tree(backup)
            backup = None
        return True
    finally:
        if temporary is not None:
            discard_tree(temporary)
        if backup is not None and lstat(path) is None:
            try:
                os.rename(backup, path)
            except OSError:
                pass
        remove_created_parents(created)


def uninstall(destination, source=BIN):
    """Remove only a complete, unmodified Blood installation; return whether it existed."""
    path = safe_path(destination, source)
    found = lstat(path)
    if found is None:
        return False
    if is_reparse(path, found):
        raise InstallError(f"Refusing {LINK}: {path}")
    verify(path)
    remove_tree(path)
    return True


def archive_items(folder, manifest):
    entries = {entry["path"]: entry for entry in manifest["files"]}
    directories = set()
    for path in entries:
        parts = path.split("/")[:-1]
        for index in range(1, len(parts) + 1):
            directories.add("/".join(parts[:index]))
    items = []
    for path in sorted(directories | set(entries) | {MANIFEST}, key=lambda item: item.encode("utf-8")):
        if path in directories:
            items.append((path, "dir", 0o755, None))
        elif path == MANIFEST:
            items.append((path, "file", 0o644, folder / path))
        else:
            items.append((path, "file", int(entries[path]["mode"], 8), folder / path))
    return items


def write_tar(path, folder, manifest, compress):
    items = archive_items(folder, manifest)
    with Path(path).open("wb") as raw:
        stream = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) if compress else raw
        try:
            with tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT) as archive:
                for relative, kind, mode, origin in items:
                    info = tarfile.TarInfo(relative)
                    info.mtime = 0
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mode = mode
                    if kind == "dir":
                        info.type = tarfile.DIRTYPE
                        archive.addfile(info)
                    else:
                        info.type = tarfile.REGTYPE
                        info.size = origin.stat().st_size
                        with origin.open("rb") as source_file:
                            archive.addfile(info, source_file)
        finally:
            if compress:
                stream.close()


def write_zip(path, folder, manifest):
    items = archive_items(folder, manifest)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for relative, kind, mode, origin in items:
            name = relative + "/" if kind == "dir" else relative
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (mode & 0xFFFF) << 16
            if kind == "dir":
                info.compress_type = zipfile.ZIP_STORED
                info.external_attr |= 0x10
                archive.writestr(info, b"")
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, origin.read_bytes())


def package(output, source=BIN):
    """Write a reproducible archive of a staged release; return the new archive path."""
    output = safe_path(output, source)
    source = Path(source)
    name = output.name.lower()
    if name.endswith((".tar.gz", ".tgz")):
        kind = "tar.gz"
    elif name.endswith(".tar"):
        kind = "tar"
    elif name.endswith(".zip"):
        kind = "zip"
    else:
        raise InstallError("Archive output must end in .tar.gz, .tgz, .tar or .zip")
    if lstat(output) is not None:
        raise InstallError(f"Output already exists: {output}")
    files = validate_source(source)
    created = make_parents(output.parent)
    staging = None
    temporary = None
    try:
        staging = Path(tempfile.mkdtemp(prefix=f".{output.name}.stage-", dir=output.parent))
        write_release(staging, source, files)
        manifest = read_manifest(staging)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.archive-", dir=output.parent)
        os.close(descriptor)
        temporary = Path(temporary_name)
        if kind == "zip":
            write_zip(temporary, staging, manifest)
        else:
            write_tar(temporary, staging, manifest, kind == "tar.gz")
        temporary.chmod(0o644)
        if lstat(output) is not None:
            raise InstallError(f"Output already exists: {output}")
        os.rename(temporary, output)
        temporary = None
        return output
    finally:
        if temporary is not None:
            discard_tree(temporary)
        if staging is not None:
            discard_tree(staging)
        remove_created_parents(created)


def default_destination():
    if os.name == "nt":
        home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())
        base = Path(os.environ.get("LOCALAPPDATA", ""))
        if not base.is_absolute():
            base = home / "AppData" / "Local"
        return base / "Pi" / "blood"
    home = Path(os.environ.get("HOME") or Path.home())
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Pi" / "blood"
    base = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not base.is_absolute():
        base = home / ".local" / "share"
    return base / "pi" / "blood"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage_parser = commands.add_parser("stage", help="create an isolated release directory")
    stage_parser.add_argument("--out", type=Path, required=True, help="new or empty output directory")
    stage_parser.add_argument("--bin", type=Path, default=BIN, help="built binaries directory")
    install_parser = commands.add_parser("install", help="install or update a Blood release")
    install_parser.add_argument("--dest", type=Path, default=None, help="installation directory")
    install_parser.add_argument("--bin", type=Path, default=BIN, help="built binaries directory")
    verify_parser = commands.add_parser("verify", help="verify an installed Blood release")
    verify_parser.add_argument("--dest", type=Path, default=None, help="installation directory")
    uninstall_parser = commands.add_parser("uninstall", help="remove a managed Blood release")
    uninstall_parser.add_argument("--dest", type=Path, default=None, help="installation directory")
    package_parser = commands.add_parser("package", help="write a reproducible release archive")
    package_parser.add_argument("--out", type=Path, required=True,
                                help="new archive path ending in .tar.gz, .tgz, .tar or .zip")
    package_parser.add_argument("--bin", type=Path, default=BIN, help="built binaries directory")
    args = parser.parse_args(argv)
    try:
        if args.command == "stage":
            path = stage(args.out, args.bin)
            manifest = read_manifest(path)
            print(f"Staged {len(manifest['files'])} files in {path}")
        elif args.command == "install":
            destination = args.dest if args.dest is not None else default_destination()
            changed = install(destination, args.bin)
            path = Path(destination).expanduser().resolve()
            print(f"Installed Blood in {path}" if changed else f"Blood in {path} is already up to date")
        elif args.command == "verify":
            destination = args.dest if args.dest is not None else default_destination()
            path = Path(destination).expanduser()
            manifest = verify(path)
            print(f"Verified {len(manifest['files'])} files in {path.resolve()}")
        elif args.command == "uninstall":
            destination = args.dest if args.dest is not None else default_destination()
            removed = uninstall(destination)
            path = Path(destination).expanduser().resolve()
            print(f"Removed Blood from {path}" if removed else f"Blood is not installed in {path}")
        elif args.command == "package":
            path = package(args.out, args.bin)
            print(f"Packaged Blood in {path}")
    except (InstallError, OSError) as error:
        print(f"install.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
