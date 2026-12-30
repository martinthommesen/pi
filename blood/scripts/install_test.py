"""Verify Blood release staging, installation, updates, hashes and safe removal."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from unittest import mock

import install

ROOT = Path(__file__).resolve().parents[1]
EXT = install.EXT


def expect_error(action, fragment):
    try:
        action()
    except install.InstallError as error:
        assert fragment in str(error), (fragment, str(error))
    else:
        raise AssertionError(f"Expected an error containing {fragment!r}")


def snapshot(folder, times=True):
    found = {}
    for path in sorted(Path(folder).rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if path.is_symlink():
            found[relative] = ("link", os.readlink(path))
        elif path.is_dir():
            found[relative] = ("dir", stat.S_IMODE(path.stat().st_mode))
        else:
            stat_result = path.stat()
            found[relative] = (
                "file", stat_result.st_size, stat_result.st_mtime_ns if times else None,
                stat.S_IMODE(stat_result.st_mode),
            )
    return found


def make_directory_link(link, target):
    if os.name == "nt":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr or result.stdout)
    else:
        os.symlink(target, link)


def remove_directory_link(link):
    if os.name == "nt":
        try:
            os.rmdir(link)
        except OSError:
            os.unlink(link)
    else:
        os.unlink(link)


def synthetic_source(folder, models, docs="Synthetic Blood documentation\n"):
    folder.mkdir()
    for program in install.PROGRAMS:
        path = folder / (program + EXT)
        path.write_bytes(b"Synthetic program: " + program.encode("utf-8") + b"\n")
    shutil.copyfile(models, folder / "pi-models.json")
    if os.name == "nt":
        for name, _ in install.WINDOWS_RUNTIME:
            (folder / name).write_bytes(b"Synthetic runtime: " + name.encode("utf-8") + b"\n")
    docs_folder = folder / install.DOCS
    docs_folder.mkdir()
    (docs_folder / "README.md").write_text(docs, encoding="utf-8")
    (docs_folder / "unrelated.txt").write_text("Omitted documentation data\n", encoding="utf-8")
    (folder / "pi-roam-next").write_bytes(b"Extra executable\n")
    (folder / "bgrep-0.1.9-macos-arm64.tar.gz").write_bytes(b"Archive\n")
    (folder / "LICENSE-psychoscript").write_text("License\n", encoding="utf-8")
    return folder


def isolated_env(destination, home):
    keep = {
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in keep}
    path = str(destination)
    if os.name == "nt":
        path += os.pathsep + str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
    else:
        path += os.pathsep + "/usr/bin:/bin:/usr/sbin:/sbin"
    home.mkdir(parents=True, exist_ok=True)
    env.update({
        "PATH": path,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
    })
    return env


def run(command, env, cwd, timeout=30):
    return subprocess.check_output([str(part) for part in command], cwd=cwd, env=env, timeout=timeout)


def check_commands(destination, env, root):
    version = run([destination / ("pi" + EXT), "--version"], env, root).decode().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version
    for program in ("pi-env", "pi-roam", "pi-durable"):
        output = run([destination / (program + EXT), "--version"], env, root).decode().strip()
        assert re.fullmatch(r"\d+\.\d+\.\d+", output), (program, output)
    agent = root / "agent"
    agent.mkdir()
    catalog = json.loads(run([
        destination / ("pi" + EXT), "--agent-dir", agent, "--list-models", "--all", "--json",
    ], env, root))
    assert isinstance(catalog, list) and catalog, "Installed pi could not read its model catalog"
    paths = json.loads(run([
        destination / ("pi-roam" + EXT), "paths", "--pi", "default", "--json",
    ], env, root))
    assert {"data", "config", "log"} <= set(paths), paths
    for program in ("pi-roam-desktop", "pi-chord", "pi-evals"):
        output = run([destination / (program + EXT), "--help"], env, root).decode()
        assert "Usage:" in output, (program, output)
    store = subprocess.run(
        [str(destination / ("pi-store" + EXT))], cwd=root, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=True,
    )
    assert store.stdout == b"", store.stdout
    assert run([destination / ("bgrep" + EXT), "--version"], env, root).startswith(b"bgrep ")
    assert run([destination / ("bfd" + EXT), "--version"], env, root).startswith(b"bfd ")


def test_stage(source, root):
    first = root / "stage one"
    second = root / "stage two"
    install.stage(first, source)
    install.stage(second, source)
    manifest_bytes = (first / "manifest.json").read_bytes()
    assert manifest_bytes == (second / "manifest.json").read_bytes(), "Manifest is not reproducible"
    assert snapshot(first, times=False) == snapshot(second, times=False), "Staged trees differ"
    manifest = install.verify(first)
    names = {entry["path"] for entry in manifest["files"]}
    by_path = {entry["path"]: entry for entry in manifest["files"]}
    assert "pi-models.json" in names and "pi-docs/README.md" in names
    assert by_path["pi" + EXT]["mode"] == "0755"
    assert by_path["pi-models.json"]["mode"] == "0644"
    assert by_path["pi-docs/README.md"]["mode"] == "0644"
    if os.name == "nt":
        assert by_path["conpty.dll"]["mode"] == "0644"
        assert by_path["OpenConsole.exe"]["mode"] == "0755"
    assert not any(name in names for name in ("pi-roam-next", "LICENSE-psychoscript"))
    assert not any(name.endswith(".tar.gz") for name in names)
    assert not any(path.is_symlink() for path in first.rglob("*"))
    expect_error(lambda: install.stage(first, source), "not empty")

    occupied = root / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("Keep this\n", encoding="utf-8")
    before = snapshot(occupied)
    expect_error(lambda: install.stage(occupied, source), "not empty")
    assert snapshot(occupied) == before, "Refused staging changed existing contents"

    retry = root / "stage retry"
    retry.mkdir()
    missing = synthetic_source(root / "missing source", source / "pi-models.json")
    (missing / "pi-docs" / "README.md").unlink()
    target = retry / "target"
    expect_error(lambda: install.stage(target, missing), "Missing pi-docs/README.md")
    assert not target.exists()
    assert [path.name for path in retry.iterdir()] == []
    empty = retry / "empty"
    empty.mkdir()
    expect_error(lambda: install.stage(empty, missing), "Missing pi-docs/README.md")
    assert empty.is_dir() and list(empty.iterdir()) == []
    assert [path.name for path in retry.iterdir()] == ["empty"]
    copy_retry = root / "copy retry"
    copy_retry.mkdir()
    copy_source = synthetic_source(root / "copy source", source / "pi-models.json")
    copy_empty = copy_retry / "empty"
    copy_empty.mkdir()
    try:
        with mock.patch.object(install, "copy_file", side_effect=OSError("simulated copy failure")):
            install.stage(copy_empty, copy_source)
    except OSError as error:
        assert "simulated copy failure" in str(error)
    else:
        raise AssertionError("Expected simulated copy failure")
    assert copy_empty.is_dir() and list(copy_empty.iterdir()) == []
    assert [path.name for path in copy_retry.iterdir()] == ["empty"]
    install.stage(copy_retry / "target", copy_source)
    install.verify(copy_retry / "target")
    if os.name != "nt":
        invalid = synthetic_source(root / "invalid docs source", source / "pi-models.json")
        (invalid / "pi-docs" / "bad:name.md").write_text("Bad\n", encoding="utf-8")
        invalid_target = retry / "invalid"
        expect_error(lambda: install.stage(invalid_target, invalid), "Invalid documentation path")
        assert not invalid_target.exists()
        assert [path.name for path in retry.iterdir()] == ["empty"]
        (invalid / "pi-docs" / "bad:name.md").unlink()
        install.stage(invalid_target, invalid)
        install.verify(invalid_target)
    (missing / "pi-docs" / "README.md").write_text("Recovered\n", encoding="utf-8")
    install.stage(empty, missing)
    install.verify(empty)
    install.stage(target, missing)
    install.verify(target)


def test_layout(source, root):
    destination = root / "install dir" / "blood"
    assert install.install(destination, source) is True
    manifest = install.verify(destination)
    expected = {"manifest.json"} | {entry["path"] for entry in manifest["files"]}
    actual = {path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()}
    assert actual == expected, (sorted(actual - expected), sorted(expected - actual))
    assert not any(path.is_symlink() for path in destination.rglob("*"))
    assert not any(path.is_dir() and path.name in {"node_modules", "src", "apps", "packages", "blood"}
                   for path in destination.rglob("*"))
    assert not (destination / "package.json").exists()
    assert not (destination / "node").exists()
    assert not (destination / "node.exe").exists()
    env = isolated_env(destination, root / "home")
    check_commands(destination, env, root)

    before = snapshot(destination)
    assert install.install(destination, source) is False
    assert snapshot(destination) == before, "Idempotent install modified the installation"
    install.verify(destination)
    return destination


def test_update_and_refusals(source, destination, root):
    models = source / "pi-models.json"
    updated = synthetic_source(root / "updated source", models, "Updated documentation\n")
    assert install.install(destination, updated) is True
    manifest = install.verify(destination)
    assert (destination / "pi-docs" / "README.md").read_text(encoding="utf-8") == "Updated documentation\n"
    assert not (destination / "pi-docs" / "unrelated.txt").exists()
    assert not (destination / "pi-roam-next").exists()
    assert [path.name for path in destination.parent.iterdir()] == ["blood"]

    sentinel = root / "user data"
    sentinel.mkdir()
    (sentinel / "important.txt").write_text("Keep this\n", encoding="utf-8")
    before = snapshot(sentinel)
    expect_error(lambda: install.install(sentinel, source), "Refusing to replace")
    expect_error(lambda: install.uninstall(sentinel), "Missing manifest.json")
    assert snapshot(sentinel) == before, "Refused operations changed user data"
    expect_error(lambda: install.install(ROOT, source), "overlapping")
    expect_error(lambda: install.install(source, source), "overlapping")

    note = destination / "user-notes.txt"
    note.write_text("Keep this too\n", encoding="utf-8")
    before = snapshot(destination)
    expect_error(lambda: install.install(destination, source), "extra user-notes.txt")
    expect_error(lambda: install.uninstall(destination), "extra user-notes.txt")
    assert snapshot(destination) == before, "Refused update or removal changed the installation"
    note.unlink()
    install.verify(destination)

    tampered = root / "tampered"
    assert install.install(tampered, updated) is True
    extra = tampered / "extra.txt"
    extra.write_text("Not managed\n", encoding="utf-8")
    expect_error(lambda: install.verify(tampered), "extra extra.txt")
    expect_error(lambda: install.uninstall(tampered), "extra extra.txt")
    extra.unlink()
    original = (tampered / "pi-docs" / "README.md").read_bytes()
    (tampered / "pi-docs" / "README.md").write_bytes(b"X" * len(original))
    expect_error(lambda: install.verify(tampered), "SHA-256 mismatch")
    expect_error(lambda: install.uninstall(tampered), "SHA-256 mismatch")

    if os.name != "nt":
        modes = root / "modes"
        assert install.install(modes, updated) is True
        os.chmod(modes / "pi", 0o700)
        expect_error(lambda: install.verify(modes), "Mode mismatch for pi")
        os.chmod(modes / "pi", 0o755)
        os.chmod(modes / "pi-models.json", 0o755)
        expect_error(lambda: install.verify(modes), "Mode mismatch for pi-models.json")
        os.chmod(modes / "pi-models.json", 0o644)
        os.chmod(modes / "pi-docs", 0o700)
        expect_error(lambda: install.verify(modes), "Mode mismatch for directory pi-docs")
        os.chmod(modes / "pi-docs", 0o755)
        os.chmod(modes, 0o700)
        expect_error(lambda: install.verify(modes), "Mode mismatch for installation directory")
        os.chmod(modes, 0o755)
        install.verify(modes)

    bad = synthetic_source(root / "bad source", models)
    (bad / "pi-docs" / "README.md").unlink()
    expect_error(lambda: install.stage(root / "bad stage", bad), "Missing pi-docs/README.md")
    bad_docs = synthetic_source(root / "bad docs source", models)
    docs_outside = root / "docs outside"
    docs_outside.mkdir()
    (docs_outside / "outside.md").write_text("Outside\n", encoding="utf-8")
    make_directory_link(bad_docs / "pi-docs" / "linked", docs_outside)
    expect_error(lambda: install.stage(root / "bad docs stage", bad_docs), "symbolic link")
    if os.name != "nt":
        bad_program = synthetic_source(root / "bad program source", models)
        (bad_program / "pi").unlink()
        os.symlink("pi-roam", bad_program / "pi")
        expect_error(lambda: install.stage(root / "bad program stage", bad_program), "symbolic link")

    link_target = root / "link target"
    link_target.mkdir()
    (link_target / "keep.txt").write_text("Keep\n", encoding="utf-8")
    link = root / "linked destination"
    make_directory_link(link, link_target)
    expect_error(lambda: install.install(link, updated), "symbolic link")
    expect_error(lambda: install.uninstall(link), "symbolic link")
    expect_error(lambda: install.verify(link), "symbolic link")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
        assert install.main(["verify", "--dest", str(link)]) == 1
    assert "symbolic link" in errors.getvalue()
    assert (link_target / "keep.txt").read_text(encoding="utf-8") == "Keep\n"
    remove_directory_link(link)

    valid_target = root / "verify target"
    assert install.install(valid_target, updated) is True
    valid_link = root / "verify link"
    make_directory_link(valid_link, valid_target)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
        assert install.main(["verify", "--dest", str(valid_link)]) == 1
    assert "symbolic link" in errors.getvalue()
    install.verify(valid_target)
    remove_directory_link(valid_link)

    scanned = root / "scanned"
    assert install.install(scanned, updated) is True
    outside = root / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("Keep\n", encoding="utf-8")
    make_directory_link(scanned / "linked-dir", outside)
    expect_error(lambda: install.verify(scanned), "symbolic link")
    expect_error(lambda: install.uninstall(scanned), "symbolic link")
    expect_error(lambda: install.install(scanned, updated), "symbolic link")
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "Keep\n"
    remove_directory_link(scanned / "linked-dir")
    install.verify(scanned)

    assert install.uninstall(destination) is True
    assert not destination.exists()
    assert install.uninstall(destination) is False
    assert (sentinel / "important.txt").read_text(encoding="utf-8") == "Keep this\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, default=install.BIN, help="built binaries directory")
    args = parser.parse_args()
    source = args.bin.expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Build the Blood release binaries first: {source}")
    destination = install.default_destination()
    assert destination.is_absolute() and destination != Path(destination.anchor)
    with tempfile.TemporaryDirectory(prefix="pi-blood-install-test-") as temp:
        root = Path(temp)
        test_stage(source, root)
        destination = test_layout(source, root)
        test_update_and_refusals(source, destination, root)
    print("Verified reproducible Blood staging, installation layout, commands, updates, hashes and safe removal")


if __name__ == "__main__":
    main()
