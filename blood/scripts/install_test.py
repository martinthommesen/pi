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
import sys
import tarfile
import tempfile
from unittest import mock
import zipfile

import install
import web as browser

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

    def walk(path, relative=""):
        for entry in sorted(os.scandir(path), key=lambda item: item.name):
            child = f"{relative}/{entry.name}" if relative else entry.name
            found_stat = entry.stat(follow_symlinks=False)
            if install.is_reparse(Path(entry.path), found_stat):
                found[child] = ("link", os.readlink(entry.path) if entry.is_symlink() else "reparse")
            elif stat.S_ISDIR(found_stat.st_mode):
                found[child] = ("dir", stat.S_IMODE(found_stat.st_mode))
                walk(Path(entry.path), child)
            else:
                found[child] = (
                    "file", found_stat.st_size, found_stat.st_mtime_ns if times else None,
                    stat.S_IMODE(found_stat.st_mode),
                )

    walk(Path(folder))
    return found


def make_directory_link(link, target):
    if os.name == "nt":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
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


def synthetic_source(folder, models, docs="Synthetic Blood documentation\n", web=True):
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
    (docs_folder / "guide.md").write_text("Synthetic guide\n", encoding="utf-8")
    (docs_folder / "unrelated.txt").write_text("Omitted documentation data\n", encoding="utf-8")
    if web:
        web_folder = folder / install.WEB
        (web_folder / "fonts" / "elanor" / "files").mkdir(parents=True)
        (web_folder / "fonts" / "elanor" / "licenses").mkdir(parents=True)
        (web_folder / "tokens.css").write_text(":root { --pi: 1; }\n", encoding="utf-8")
        (web_folder / "fonts" / "elanor" / "niphra-sans.css").write_text("@font-face {}\n", encoding="utf-8")
        (web_folder / "fonts" / "elanor" / "niphra-serif.css").write_text("@font-face {}\n", encoding="utf-8")
        (web_folder / "fonts" / "elanor" / "niphra-mono.css").write_text("@font-face {}\n", encoding="utf-8")
        (web_folder / "fonts" / "elanor" / "files" / "NiphraSans-latin.woff2").write_bytes(b"font bytes\n")
        (web_folder / "fonts" / "elanor" / "licenses" / "niphra-sans.txt").write_text("License\n", encoding="utf-8")
        for name, data in browser.bundle(browser.WASM_HEADER).items():
            (web_folder / name).parent.mkdir(exist_ok=True)
            (web_folder / name).write_bytes(data)
        (web_folder / "unrelated.json").write_text("Omitted web data\n", encoding="utf-8")
        (web_folder / "unrelated.bin").write_bytes(b"Omitted web bytes\n")
        (web_folder / "unrelated.js").write_bytes(b"Unrelated script\n")
        (web_folder / "unrelated.wasm").write_bytes(b"Unrelated module\n")
        (web_folder / "unrelated.html").write_bytes(b"Unrelated page\n")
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


def run(command, env, cwd, timeout=30, input=None):
    options = {"cwd": cwd, "env": env, "timeout": timeout}
    if input is None:
        options["stdin"] = subprocess.DEVNULL
    else:
        options["input"] = input
    return subprocess.check_output([str(part) for part in command], **options)


def check_commands(destination, env, root):
    version = run([destination / ("pi" + EXT), "--version"], env, root).decode().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version
    for program in ("pi-env", "pi-roam", "pi-durable"):
        output = run([destination / (program + EXT), "--version"], env, root).decode().strip()
        assert re.fullmatch(r"\d+\.\d+\.\d+", output), (program, output)
    agent = root / "catalog profile"
    agent.mkdir(exist_ok=True)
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
        assert f"Usage: {program}" in output, (program, output)
    store = subprocess.run(
        [str(destination / ("pi-store" + EXT))], cwd=root, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=True,
    )
    assert store.stdout == b"", store.stdout
    fetch = subprocess.run(
        [str(destination / ("pi-fetch" + EXT))], cwd=root, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
    )
    assert fetch.returncode == 3 and fetch.stdout == b"", (fetch.returncode, fetch.stdout, fetch.stderr)
    worker = subprocess.run(
        [str(destination / ("pi-psychoscript" + EXT))], cwd=root, env=env,
        input=b'{"code":"1+1"}\n', stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=True,
    )
    result = json.loads(worker.stdout.decode().splitlines()[0])
    assert result["ok"] is True and result["value"] == 2 and result["logs"] == [], result
    assert run([destination / ("bgrep" + EXT), "--version"], env, root).startswith(b"bgrep ")
    assert run([destination / ("bfd" + EXT), "--version"], env, root).startswith(b"bfd ")
    assert (destination / "pi-docs" / "README.md").is_file()
    assert (destination / "pi-models.json").is_file()
    for required in install.WEB_REQUIRED:
        assert (destination / required).is_file(), required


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
    for required in install.WEB_REQUIRED:
        assert required in names, required
        assert by_path[required]["mode"] == "0644", required
    assert not any(name.startswith("pi-web/unrelated.") for name in names)
    assert not any(name in names for name in ("pi-roam-next", "LICENSE-psychoscript"))
    assert not any(name.endswith(".tar.gz") for name in names)
    assert not any(install.is_reparse(path) for path in first.rglob("*"))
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
    nested_target = root / "new staging parent" / "deeper" / "target"
    expect_error(lambda: install.stage(nested_target, missing), "Missing pi-docs/README.md")
    assert not (root / "new staging parent").exists()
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
    nested_copy = root / "new copy parent" / "deeper" / "target"
    try:
        with mock.patch.object(install, "copy_file", side_effect=OSError("simulated copy failure")):
            install.stage(nested_copy, copy_source)
    except OSError as error:
        assert "simulated copy failure" in str(error)
    else:
        raise AssertionError("Expected simulated copy failure")
    assert not (root / "new copy parent").exists()
    install.stage(copy_retry / "target", copy_source)
    copied = install.verify(copy_retry / "target")
    assert not any(entry["path"].startswith("pi-web/unrelated.") for entry in copied["files"])
    for name in ("unrelated.js", "unrelated.wasm", "other/app.js", "other/index.html"):
        expect_error(lambda: install.validate_path("pi-web/" + name), "outside the Blood release")

    rollback = root / "stage rollback"
    rollback.mkdir()
    rollback_target = rollback / "target"
    rollback_target.mkdir()
    real_rename = os.rename

    def fail_final_rename(origin, destination):
        if ".stage-" in Path(origin).name and Path(destination).resolve() == rollback_target.resolve():
            raise OSError("simulated final rename failure")
        return real_rename(origin, destination)

    try:
        with mock.patch.object(install.os, "rename", side_effect=fail_final_rename):
            install.stage(rollback_target, copy_source)
    except OSError as error:
        assert "simulated final rename failure" in str(error)
    else:
        raise AssertionError("Expected simulated final rename failure")
    assert rollback_target.is_dir() and list(rollback_target.iterdir()) == []
    assert [path.name for path in rollback.iterdir()] == ["target"]

    stage_link_target = root / "stage link target"
    stage_link_target.mkdir()
    (stage_link_target / "keep.txt").write_text("Keep\n", encoding="utf-8")
    stage_link = root / "stage link"
    make_directory_link(stage_link, stage_link_target)
    expect_error(lambda: install.stage(stage_link, copy_source), "symbolic link")
    assert (stage_link_target / "keep.txt").read_text(encoding="utf-8") == "Keep\n"
    remove_directory_link(stage_link)

    if os.name != "nt":
        old_umask = os.umask(0o077)
        try:
            restricted = root / "restricted umask stage"
            install.stage(restricted, copy_source)
            install.verify(restricted)
        finally:
            os.umask(old_umask)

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

    bad_web = synthetic_source(root / "bad web source", source / "pi-models.json")
    (bad_web / "pi-web" / "tokens.css").unlink()
    expect_error(lambda: install.stage(root / "bad web stage", bad_web), "Missing pi-web/tokens.css")
    assert not (root / "bad web stage").exists()
    bad_font = synthetic_source(root / "bad font source", source / "pi-models.json")
    (bad_font / "pi-web" / "fonts" / "elanor" / "niphra-serif.css").unlink()
    expect_error(
        lambda: install.stage(root / "bad font stage", bad_font),
        "Missing pi-web/fonts/elanor/niphra-serif.css",
    )
    no_web = synthetic_source(root / "no web source", source / "pi-models.json", web=False)
    expect_error(lambda: install.stage(root / "no web stage", no_web), "Missing pi-web/tokens.css")
    no_wasm = synthetic_source(root / "no wasm source", source / "pi-models.json")
    (no_wasm / "pi-web/roam.wasm").unlink()
    expect_error(lambda: install.stage(root / "no wasm stage", no_wasm), "Missing pi-web/roam.wasm")
    invalid = synthetic_source(root / "broken client", source / "pi-models.json")
    for name, data, reason in (
        ("base.txt", b"0" * 63, "Invalid pi-web/base.txt"),
        ("base.txt", b"A" * 64, "Invalid pi-web/base.txt"),
        ("base.txt", b"0" * 64, "do not match"),
        ("roam.wasm", b"wrong", "Invalid pi-web/roam.wasm"),
        ("roam.wasm", b"0" * (browser.MAX_ASSET + 1), "page asset limit"),
        ("index.html", b"", "page asset limit"),
        ("tokens.css", b"", "page asset limit"),
        ("app.js", b"stale", "do not match"),
    ):
        path = invalid / "pi-web" / name
        previous = path.read_bytes()
        path.write_bytes(data)
        expect_error(lambda: install.stage(root / "broken stage", invalid), reason)
        assert not (root / "broken stage").exists()
        path.write_bytes(previous)
    linked_web = synthetic_source(root / "linked web source", source / "pi-models.json")
    web_outside = root / "web outside"
    web_outside.mkdir()
    (web_outside / "outside.css").write_text("Outside\n", encoding="utf-8")
    make_directory_link(linked_web / "pi-web" / "linked", web_outside)
    expect_error(lambda: install.stage(root / "linked web stage", linked_web), "symbolic link")
    assert (web_outside / "outside.css").read_text(encoding="utf-8") == "Outside\n"
    remove_directory_link(linked_web / "pi-web" / "linked")

    (missing / "pi-docs" / "README.md").write_text("Recovered\n", encoding="utf-8")
    install.stage(empty, missing)
    install.verify(empty)
    install.stage(target, missing)
    install.verify(target)


def test_browser_toolchain(root):
    """Apple Clang and the installed linker can each be usable independently."""
    sdk = root / "fallback"
    with (mock.patch.object(browser.sys, "platform", "darwin"),
          mock.patch.object(browser.platform, "machine", return_value="arm64"),
          mock.patch.object(Path, "home", return_value=root),
          mock.patch.dict(os.environ, {}, clear=True),
          mock.patch.object(browser.shutil, "which", side_effect=lambda name: name),
          mock.patch.object(browser.os, "access", side_effect=lambda path, mode: path == "clang"),
          mock.patch.object(browser.subprocess, "run") as targets,
          mock.patch.object(browser, "mac_toolchain", return_value=sdk) as fallback):
        targets.return_value = subprocess.CompletedProcess([], 0, b"  arm64 - ARM64\n")
        env = browser.wasm_env(root)
        assert env["BLOOD_CC"] == str(sdk / "clang") and env["BLOOD_WASM_LD"] == "wasm-ld"
        fallback.assert_called_once_with(root)
        fallback.reset_mock()
        targets.return_value = subprocess.CompletedProcess([], 0, b"  wasm32 - WebAssembly 32-bit\n")
        assert browser.wasm_env(root)["BLOOD_CC"] == "clang"
        with mock.patch.dict(os.environ, {"BLOOD_CC": "my-clang", "BLOOD_WASM_LD": "my-ld"}):
            env = browser.wasm_env(root)
            assert env["BLOOD_CC"] == "my-clang" and env["BLOOD_WASM_LD"] == "my-ld"
        fallback.assert_not_called()
        assert "BLOOD_CC" not in os.environ and "BLOOD_WASM_LD" not in os.environ


def test_browser_publication(root):
    destination = root / "browser build"
    destination.mkdir()
    (destination / "tokens.css").write_bytes(b":root{}")
    first = browser.bundle(browser.WASM_HEADER)
    second = browser.bundle(browser.WASM_HEADER + b"\0\x01\0")
    assert first["base.txt"] != second["base.txt"]
    browser.publish(first, destination)
    before = snapshot(destination)
    oversized = {**second, "roam.wasm": b"x" * (browser.MAX_ASSET + 1)}
    try:
        browser.publish(oversized, destination)
    except ValueError as error:
        assert "page asset limit" in str(error)
    else:
        raise AssertionError("Expected oversized browser build to fail")
    assert snapshot(destination) == before
    real_rename = os.rename

    def refuse_new(origin, target):
        if Path(origin).name == "new" and target == destination:
            raise OSError("simulated publication failure")
        return real_rename(origin, target)

    try:
        with mock.patch.object(browser.os, "rename", side_effect=refuse_new):
            browser.publish(second, destination)
    except OSError as error:
        assert "simulated publication failure" in str(error)
    else:
        raise AssertionError("Expected browser publication to fail")
    assert snapshot(destination) == before
    assert all((destination / name).read_bytes() == data for name, data in first.items())
    browser.publish(second, destination)
    assert all((destination / name).read_bytes() == data for name, data in second.items())
    assert (destination / "tokens.css").read_bytes() == b":root{}"
    assert not list(root.glob(".pi-web-*"))


def test_layout(source, root):
    destination = root / "install dir" / "blood"
    assert install.install(destination, source) is True
    manifest = install.verify(destination)
    expected = {"manifest.json"} | {entry["path"] for entry in manifest["files"]}
    actual = {path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()}
    assert actual == expected, (sorted(actual - expected), sorted(expected - actual))
    assert not any(install.is_reparse(path) for path in destination.rglob("*"))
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


def test_package(source, root):
    first = root / "release one.tar.gz"
    second = root / "release two.tar.gz"
    install.package(first, source)
    install.package(second, source)
    assert first.read_bytes() == second.read_bytes(), "tar.gz archive is not reproducible"
    expect_error(lambda: install.package(first, source), "already exists")
    cli_archive = root / "release cli.tar.gz"
    with redirect_stdout(io.StringIO()) as output:
        assert install.main(["package", "--out", str(cli_archive), "--bin", str(source)]) == 0
    assert "Packaged Blood" in output.getvalue()
    assert cli_archive.read_bytes() == first.read_bytes()

    with tarfile.open(first) as archive:
        members = archive.getmembers()
        for member in members:
            relative = Path(member.name)
            assert not relative.is_absolute() and ".." not in relative.parts, member.name
            assert member.isfile() or member.isdir(), member.name
    if os.name != "nt":
        extracted_tar = root / "extracted tar"
        extracted_tar.mkdir()
        extracted_tar.chmod(0o755)
        old_umask = os.umask(0o077)
        try:
            subprocess.run(
                ["tar", "-xpf", str(first), "-C", str(extracted_tar)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True,
            )
        finally:
            os.umask(old_umask)
        install.verify(extracted_tar)
        unprepared = root / "unprepared tar"
        old_umask = os.umask(0o077)
        try:
            unprepared.mkdir()
            subprocess.run(
                ["tar", "-xpf", str(first), "-C", str(unprepared)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True,
            )
        finally:
            os.umask(old_umask)
        expect_error(lambda: install.verify(unprepared), "Mode mismatch for installation directory")
        unprepared.chmod(0o755)
        install.verify(unprepared)
    else:
        extracted_tar = root / "extracted tar"
        extracted_tar.mkdir()
        with tarfile.open(first) as archive:
            archive.extractall(extracted_tar)
            for member in archive.getmembers():
                (extracted_tar / member.name).chmod(member.mode)
        install.verify(extracted_tar)

    plain_first = root / "release one.tar"
    plain_second = root / "release two.tar"
    install.package(plain_first, source)
    install.package(plain_second, source)
    assert plain_first.read_bytes() == plain_second.read_bytes(), "tar archive is not reproducible"

    zip_first = root / "release one.zip"
    zip_second = root / "release two.zip"
    install.package(zip_first, source)
    install.package(zip_second, source)
    assert zip_first.read_bytes() == zip_second.read_bytes(), "zip archive is not reproducible"
    extracted_zip = root / "extracted zip"
    extracted_zip.mkdir()
    extracted_zip.chmod(0o755)
    directory_modes = []
    with zipfile.ZipFile(zip_first) as archive:
        for info in archive.infolist():
            relative = Path(info.filename)
            assert not relative.is_absolute() and ".." not in relative.parts, info.filename
            target = extracted_zip / info.filename
            mode = (info.external_attr >> 16) & 0o777
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                directory_modes.append((target, mode))
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(info))
                target.chmod(mode)
    for target, mode in directory_modes:
        target.chmod(mode)
    install.verify(extracted_zip)

    bad = synthetic_source(root / "package bad source", source / "pi-models.json")
    (bad / "pi-docs" / "README.md").unlink()
    bad_output = root / "package parent" / "deeper" / "release.zip"
    expect_error(lambda: install.package(bad_output, bad), "Missing pi-docs/README.md")
    assert not (root / "package parent").exists()


def test_cli(source, root):
    script = str(Path(install.__file__))

    def cli(*args):
        return subprocess.run(
            [sys.executable, script, *args], stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=60,
        )

    staged = root / "cli stage"
    result = cli("stage", "--out", str(staged), "--bin", str(source))
    assert result.returncode == 0, result.stderr
    assert "Staged" in result.stdout
    install.verify(staged)
    destination = root / "cli install" / "blood"
    result = cli("install", "--dest", str(destination), "--bin", str(source))
    assert result.returncode == 0, result.stderr
    assert "Installed Blood" in result.stdout
    result = cli("install", "--dest", str(destination), "--bin", str(source))
    assert result.returncode == 0, result.stderr
    assert "already up to date" in result.stdout
    result = cli("verify", "--dest", str(destination))
    assert result.returncode == 0, result.stderr
    assert "Verified" in result.stdout
    result = cli("uninstall", "--dest", str(destination))
    assert result.returncode == 0, result.stderr
    assert "Removed Blood" in result.stdout
    result = cli("uninstall", "--dest", str(destination))
    assert result.returncode == 0, result.stderr
    assert "not installed" in result.stdout
    result = cli("verify", "--dest", str(root / "missing install"))
    assert result.returncode == 1 and "does not exist" in result.stderr, (result.returncode, result.stderr)


def test_defaults():
    with mock.patch.dict(os.environ, {"HOME": "/home/ada", "XDG_DATA_HOME": "/data"}, clear=True):
        with mock.patch.object(install.sys, "platform", "darwin"):
            if os.name != "nt":
                assert install.default_destination() == Path("/home/ada/Library/Application Support/Pi/blood")
        with mock.patch.object(install.sys, "platform", "linux"):
            if os.name != "nt":
                assert install.default_destination() == Path("/data/pi/blood")
                with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "relative"}, clear=False):
                    assert install.default_destination() == Path("/home/ada/.local/share/pi/blood")
                with mock.patch.dict(os.environ, {}, clear=True):
                    os.environ["HOME"] = "/home/ada"
                    assert install.default_destination() == Path("/home/ada/.local/share/pi/blood")
    if os.name == "nt":
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\ada", "LOCALAPPDATA": r"D:\Local"}, clear=True):
            assert install.default_destination() == Path(r"D:\Local\Pi\blood")
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\ada", "LOCALAPPDATA": "Local"}, clear=True):
            assert install.default_destination() == Path(r"C:\Users\ada\AppData\Local\Pi\blood")
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\ada"}, clear=True):
            assert install.default_destination() == Path(r"C:\Users\ada\AppData\Local\Pi\blood")


def test_update_and_refusals(source, destination, root):
    models = source / "pi-models.json"
    updated = synthetic_source(root / "updated source", models, "Updated documentation\n")
    assert install.install(destination, updated) is True
    install.verify(destination)
    assert (destination / "pi-docs" / "README.md").read_text(encoding="utf-8") == "Updated documentation\n"
    assert not (destination / "pi-docs" / "unrelated.txt").exists()
    assert not (destination / "pi-roam-next").exists()
    assert [path.name for path in destination.parent.iterdir()] == ["blood"]

    # A previous build could stage client stylesheets and licenses via its suffix allowlist.
    for kind in ("shared", "styles"):
        legacy = root / f"format one {kind}"
        install.install(legacy, updated)
        manifest = install.read_manifest(legacy)
        manifest["format"] = 1
        expect_error(lambda: install.validate_manifest(manifest), "Unexpected browser client")
        removed = {name for name in install.WEB_CLIENT if kind == "shared" or Path(name).suffix not in {".css", ".txt"}}
        manifest["files"] = [f for f in manifest["files"] if f["path"] not in removed]
        for name in removed:
            (legacy / name).unlink()
        (legacy / "pi-web/icons").rmdir()
        (legacy / install.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        assert install.verify(legacy)["format"] == 1
        manifest["format"] = install.FORMAT
        expect_error(lambda: install.validate_manifest(manifest), "missing required files")
        old = root / f"remove {kind}"
        shutil.copytree(legacy, old)
        assert install.uninstall(old) and not old.exists()
        assert install.install(legacy, updated)
        assert install.verify(legacy)["format"] == install.FORMAT

    sentinel = root / "user data"
    sentinel.mkdir()
    (sentinel / "important.txt").write_text("Keep this\n", encoding="utf-8")
    before = snapshot(sentinel)
    expect_error(lambda: install.install(sentinel, source), "Refusing to replace")
    expect_error(lambda: install.uninstall(sentinel), "Missing manifest.json")
    assert snapshot(sentinel) == before, "Refused operations changed user data"
    expect_error(lambda: install.install(ROOT, source), "overlapping")
    expect_error(lambda: install.install(ROOT.parent, source), "overlapping")
    expect_error(lambda: install.install(source, source), "overlapping")
    expect_error(lambda: install.stage(ROOT.parent / "new release inside repo", source), "overlapping")
    expect_error(lambda: install.uninstall(ROOT.parent, source), "overlapping")
    file_destination = root / "file destination"
    file_destination.write_text("Keep this file\n", encoding="utf-8")
    expect_error(lambda: install.install(file_destination, source), "non-directory")
    expect_error(lambda: install.uninstall(file_destination), "not a directory")
    assert file_destination.read_text(encoding="utf-8") == "Keep this file\n"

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
    (tampered / "pi-docs" / "README.md").write_bytes(original)
    install.verify(tampered)
    manifest_path = tampered / "manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    wrong_mode = {"format": manifest_data["format"], "product": manifest_data["product"],
                  "files": [dict(entry) for entry in manifest_data["files"]]}
    for entry in wrong_mode["files"]:
        if entry["path"] == "pi" + EXT:
            entry["mode"] = "0644"
    manifest_path.write_text(json.dumps(wrong_mode, indent=2) + "\n", encoding="utf-8")
    expect_error(lambda: install.verify(tampered), "Invalid mode for pi")
    manifest_path.write_text(json.dumps(manifest_data, indent=2) + "\n", encoding="utf-8")
    install.verify(tampered)
    wrong_type = {"format": manifest_data["format"], "product": manifest_data["product"],
                  "files": [dict(entry) for entry in manifest_data["files"]]}
    for entry in wrong_type["files"]:
        if entry["path"] == "pi" + EXT:
            entry["mode"] = ["0755"]
    manifest_path.write_text(json.dumps(wrong_type, indent=2) + "\n", encoding="utf-8")
    expect_error(lambda: install.verify(tampered), "Invalid mode for pi")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
        assert install.main(["verify", "--dest", str(tampered)]) == 1
    assert "Invalid mode for pi" in errors.getvalue()
    manifest_path.write_text(json.dumps(manifest_data, indent=2) + "\n", encoding="utf-8")
    install.verify(tampered)
    missing_web = {"format": manifest_data["format"], "product": manifest_data["product"],
                   "files": [dict(entry) for entry in manifest_data["files"]
                             if entry["path"] != "pi-web/fonts/elanor/niphra-mono.css"]}
    manifest_path.write_text(json.dumps(missing_web, indent=2) + "\n", encoding="utf-8")
    expect_error(lambda: install.verify(tampered), "Manifest is missing required files")
    manifest_path.write_text(json.dumps(manifest_data, indent=2) + "\n", encoding="utf-8")
    install.verify(tampered)

    fake_readonly = mock.Mock(st_file_attributes=install.READONLY)
    fake_writable = mock.Mock(st_file_attributes=0)
    with mock.patch.object(install.os, "name", "nt"):
        assert install.is_readonly(fake_readonly)
        assert not install.is_readonly(fake_writable)

    if os.name == "nt":
        readonly = root / "readonly"
        assert install.install(readonly, updated) is True
        readme = readonly / "pi-docs" / "README.md"
        os.chmod(readme, 0o444)
        before = snapshot(readonly)
        expect_error(lambda: install.verify(readonly), "Read-only")
        expect_error(lambda: install.uninstall(readonly), "Read-only")
        expect_error(lambda: install.install(readonly, updated), "Read-only")
        assert snapshot(readonly) == before, "Read-only preflight changed installation"
        os.chmod(readme, 0o644)
        install.verify(readonly)

    if os.name != "nt":
        modes = root / "modes"
        assert install.install(modes, updated) is True
        os.chmod(modes / "pi", 0o700)
        expect_error(lambda: install.verify(modes), "Mode mismatch for pi")
        os.chmod(modes / "pi", 0o755)
        os.chmod(modes / "pi-models.json", 0o755)
        expect_error(lambda: install.verify(modes), "Mode mismatch for pi-models.json")
        os.chmod(modes / "pi-models.json", 0o644)
        os.chmod(modes / "manifest.json", 0o600)
        expect_error(lambda: install.verify(modes), "Mode mismatch for manifest.json")
        os.chmod(modes / "manifest.json", 0o644)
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
        bad_doc_file = synthetic_source(root / "bad doc file source", models)
        (bad_doc_file / "pi-docs" / "linked.md").symlink_to(docs_outside / "outside.md")
        expect_error(lambda: install.stage(root / "bad doc file stage", bad_doc_file), "symbolic link")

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

    empty_link_target = root / "empty link target"
    empty_link_target.mkdir()
    empty_link = root / "empty linked destination"
    make_directory_link(empty_link, empty_link_target)
    expect_error(lambda: install.install(empty_link, updated), "symbolic link")
    expect_error(lambda: install.uninstall(empty_link), "symbolic link")
    expect_error(lambda: install.verify(empty_link), "symbolic link")
    assert empty_link_target.is_dir() and list(empty_link_target.iterdir()) == []
    remove_directory_link(empty_link)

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

    manifest_link_target = root / "manifest link target"
    manifest_link_target.mkdir()
    (manifest_link_target / "keep.json").write_text("{}", encoding="utf-8")
    manifest_link = scanned / "manifest.json"
    original_manifest = manifest_link.read_bytes()
    manifest_link.unlink()
    if os.name == "nt":
        make_directory_link(manifest_link, manifest_link_target)
    else:
        os.symlink(manifest_link_target / "keep.json", manifest_link)
    expect_error(lambda: install.verify(scanned), "symbolic link")
    expect_error(lambda: install.uninstall(scanned), "symbolic link")
    if os.name == "nt":
        remove_directory_link(manifest_link)
    else:
        os.unlink(manifest_link)
    assert (manifest_link_target / "keep.json").read_text(encoding="utf-8") == "{}"
    manifest_link.write_bytes(original_manifest)
    if os.name != "nt":
        manifest_link.chmod(0o644)
    install.verify(scanned)
    assert install.install(scanned, updated) is False
    install.verify(scanned)

    rollback = root / "install rollback"
    assert install.install(rollback, source) is True
    old_readme = (rollback / "pi-docs" / "README.md").read_bytes()
    real_rename = os.rename

    def fail_update_rename(origin, destination):
        if ".stage-" in Path(origin).name and Path(destination).resolve() == rollback.resolve():
            raise OSError("simulated update rename failure")
        return real_rename(origin, destination)

    try:
        with mock.patch.object(install.os, "rename", side_effect=fail_update_rename):
            install.install(rollback, updated)
    except OSError as error:
        assert "simulated update rename failure" in str(error)
    else:
        raise AssertionError("Expected simulated update rename failure")
    install.verify(rollback)
    assert (rollback / "pi-docs" / "README.md").read_bytes() == old_readme
    assert [path.name for path in rollback.parent.iterdir() if path.name.startswith(".install rollback.")] == []

    assert install.uninstall(destination) is True
    assert not destination.exists()
    assert install.uninstall(destination) is False
    assert (sentinel / "important.txt").read_text(encoding="utf-8") == "Keep this\n"


def verify_release(source):
    source = source.expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Build the Blood release binaries first: {source}")
    destination = install.default_destination()
    assert destination.is_absolute() and destination != Path(destination.anchor)
    with tempfile.TemporaryDirectory(prefix="pi-blood-install-test-") as temp:
        root = Path(temp)
        test_defaults()
        test_browser_toolchain(root)
        test_browser_publication(root)
        test_stage(source, root)
        test_package(source, root)
        test_cli(source, root)
        destination = test_layout(source, root)
        test_update_and_refusals(source, destination, root)
    print("Verified reproducible Blood staging, installation layout, commands, updates, hashes and safe removal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, default=install.BIN, help="built binaries directory")
    verify_release(parser.parse_args().bin)
