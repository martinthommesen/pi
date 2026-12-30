"""Stage, install, verify and remove a standalone Blood release."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tempfile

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
MANIFEST = "manifest.json"
FORMAT = 1
PRODUCT = "pi-blood"
SHA256 = re.compile(r"[0-9a-f]{64}")
MODES = {"0755", "0644"}
LINK = "symbolic link, junction or reparse point"
REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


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


def safe_path(path, source=BIN):
    """Resolve a user path and refuse links, roots, the home folder and repository overlaps."""
    raw = Path(path).expanduser()
    if is_reparse(raw):
        raise InstallError(f"Refusing {LINK}: {raw}")
    path = raw.resolve()
    source = Path(source).resolve()
    repository = ROOT.resolve()
    home = Path.home().resolve()
    if path == Path(path.anchor):
        raise InstallError(f"Refusing filesystem root: {path}")
    if path == home:
        raise InstallError(f"Refusing the home directory: {path}")
    for protected in (source, repository):
        if path == protected or path.is_relative_to(protected) or protected.is_relative_to(path):
            raise InstallError(f"Refusing path overlapping {protected}: {path}")
    return path


def allowed_path(path):
    if path in {name + EXT for name in PROGRAMS} | set(DATA):
        return True
    if os.name == "nt" and path in {name for name, _ in WINDOWS_RUNTIME}:
        return True
    if not path.startswith(DOCS + "/"):
        return False
    relative = path[len(DOCS) + 1:]
    return (
        bool(relative)
        and "\\" not in relative
        and ":" not in relative
        and all(part not in ("", ".", "..") for part in relative.split("/"))
        and Path(relative).suffix in DOC_SUFFIXES
    )


def validate_path(path):
    if not isinstance(path, str) or not path or "\\" in path or ":" in path:
        raise InstallError(f"Invalid manifest path: {path!r}")
    if path.startswith("/") or any(part in ("", ".", "..") for part in path.split("/")):
        raise InstallError(f"Invalid manifest path: {path!r}")
    if not allowed_path(path):
        raise InstallError(f"Manifest names a file outside the Blood release: {path}")


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {"format", "product", "files"}:
        raise InstallError("Invalid manifest fields")
    if manifest["format"] != FORMAT or manifest["product"] != PRODUCT:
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
        if entry["mode"] not in MODES:
            raise InstallError(f"Invalid mode for {path}")
    required = {name + EXT for name in PROGRAMS} | set(DATA) | {DOCS + "/README.md"}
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


def docs_files(source):
    files = []

    def walk(folder, relative=""):
        for entry in sorted(os.scandir(folder), key=lambda item: item.name):
            found = entry.stat(follow_symlinks=False)
            path = f"{relative}/{entry.name}" if relative else entry.name
            if "\\" in path or ":" in path or any(part in ("", ".", "..") for part in path.split("/")):
                raise InstallError(f"Invalid documentation path: {path}")
            if is_reparse(Path(entry.path), found):
                raise InstallError(f"Refusing {LINK} in documentation: {entry.path}")
            if stat.S_ISDIR(found.st_mode):
                walk(Path(entry.path), path)
            elif stat.S_ISREG(found.st_mode):
                if Path(entry.name).suffix in DOC_SUFFIXES:
                    files.append((path, Path(entry.path)))
            else:
                raise InstallError(f"Unsupported documentation entry: {entry.path}")

    walk(Path(source))
    return files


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
    docs = source / DOCS
    found = lstat(docs)
    if found is None or is_reparse(docs, found) or not stat.S_ISDIR(found.st_mode):
        raise InstallError(f"Missing documentation directory: {docs}")
    files = {}
    for relative, origin in docs_files(docs):
        path = DOCS + "/" + relative
        validate_path(path)
        files[path] = origin
    if DOCS + "/README.md" not in files:
        raise InstallError(f"Missing {DOCS}/README.md in {source}")
    return files


def stage(folder, source=BIN):
    """Copy the explicit release set atomically and write a deterministic manifest."""
    folder = safe_path(folder, source)
    source = Path(source)
    docs = validate_source(source)
    found = lstat(folder)
    if found is not None:
        if is_reparse(folder, found) or not stat.S_ISDIR(found.st_mode):
            raise InstallError(f"Staging destination is not a directory: {folder}")
        if any(folder.iterdir()):
            raise InstallError(f"Staging destination is not empty: {folder}")

    folder.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{folder.name}.stage-", dir=folder.parent))
    backup = None
    try:
        copied = {}
        for name in PROGRAMS:
            filename = name + EXT
            copy_file(source / filename, temporary / filename, "0755")
            copied[filename] = "0755"
        for name in DATA:
            copy_file(source / name, temporary / name, "0644")
            copied[name] = "0644"
        if os.name == "nt":
            for name, mode in WINDOWS_RUNTIME:
                copy_file(source / name, temporary / name, mode)
                copied[name] = mode
        for path, origin in docs.items():
            copy_file(origin, temporary / path, "0644")
            copied[path] = "0644"

        entries = []
        for path, mode in copied.items():
            target = temporary / path
            entries.append({
                "path": path,
                "size": target.stat().st_size,
                "sha256": sha256(target),
                "mode": mode,
            })
        (temporary / MANIFEST).write_bytes(manifest_bytes(entries))
        (temporary / MANIFEST).chmod(0o644)
        for directory in [temporary, *(path for path in temporary.rglob("*") if path.is_dir())]:
            directory.chmod(0o755)
        verify(temporary)

        if found is not None:
            backup = unique_sibling(folder.parent, f".{folder.name}.old-")
            os.rename(folder, backup)
        try:
            os.rename(temporary, folder)
        except OSError:
            if backup is not None:
                os.rename(backup, folder)
                backup = None
            raise
        if backup is not None:
            shutil.rmtree(backup)
            backup = None
        return folder
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        if backup is not None and backup.exists() and not folder.exists():
            try:
                os.rename(backup, folder)
            except OSError:
                pass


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
    if MANIFEST not in files:
        raise InstallError(f"Missing {MANIFEST} in {folder}")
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
    return manifest


def install(destination, source=BIN):
    """Install or replace a managed Blood release; return whether anything changed."""
    path = safe_path(destination, source)
    existing = None
    found = lstat(path)
    if found is not None:
        if not stat.S_ISDIR(found.st_mode):
            raise InstallError(f"Refusing to replace non-directory: {path}")
        if any(path.iterdir()):
            try:
                existing = verify(path)
            except InstallError as error:
                raise InstallError(f"Refusing to replace {path}: {error}") from error
        else:
            existing = {}

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = unique_sibling(path.parent, f".{path.name}.stage-")
    backup = None
    try:
        stage(temporary, source)
        manifest = verify(temporary)
        if existing is not None and existing == manifest:
            return False
        if found is not None:
            backup = unique_sibling(path.parent, f".{path.name}.old-")
            os.rename(path, backup)
        try:
            os.rename(temporary, path)
        except OSError:
            if backup is not None:
                os.rename(backup, path)
                backup = None
            raise
        if backup is not None:
            shutil.rmtree(backup)
            backup = None
        return True
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        if backup is not None and backup.exists() and not path.exists():
            try:
                os.rename(backup, path)
            except OSError:
                pass


def uninstall(destination, source=BIN):
    """Remove only a complete, unmodified Blood installation; return whether it existed."""
    path = safe_path(destination, source)
    if lstat(path) is None:
        return False
    verify(path)
    shutil.rmtree(path)
    return True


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
        else:
            destination = args.dest if args.dest is not None else default_destination()
            removed = uninstall(destination)
            path = Path(destination).expanduser().resolve()
            print(f"Removed Blood from {path}" if removed else f"Blood is not installed in {path}")
    except (InstallError, OSError) as error:
        print(f"install.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
