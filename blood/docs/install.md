# Install Pi in Blood

The standalone release contains Pi's native executables, their data, documentation and Blood examples. Running Pi requires neither the source checkout nor a Node runtime.

All installer commands are non-interactive: they read nothing from standard input and do not prompt.

## Build

Build on the target platform with Blood 0.0.26 and the toolchain described in [the Blood README](../README.md#build-and-verify) and [the Blood workflow](../../.github/workflows/blood.yml). From `blood/`, the release build is:

```sh
blood pkg fetch
blood --frozen check
blood --frozen lint
blood --frozen test --all-reaching --timeout 120
python3 scripts/check.py
```

`scripts/check.py` builds the release programs into `blood/bin/` and runs the pinned installers for their data:

- `scripts/catalog.py` installs `pi-models.json` at the revision pinned in `nix/model-catalog.json`.
- `scripts/search_tools.py` installs `bgrep` 0.1.9 and `bfd` 0.1.5 from pinned archives.
- `scripts/psychoscript.py` installs and builds PsychoScript from its pinned commit.
- `scripts/documents.py` writes `pi-docs/`, the native guides and reference pages.
- `scripts/page_assets.py` installs the pinned Elanor Niphra fonts, licenses and Pi design tokens in `pi-web/`.
- `scripts/web.py` compiles the Roam client to WebAssembly and stages the page, its modules, the original offline worker and install icons. The build needs Clang with a `wasm32` target and LLVM's `wasm-ld`. For a separate browser build, set `BLOOD_CC` and `BLOOD_WASM_LD` to their paths. On Apple Silicon the script checks Clang's targets and can fetch missing tools from the [WASI SDK 35 release](https://github.com/WebAssembly/wasi-sdk/releases/tag/wasi-sdk-35). It verifies the archive's SHA-256 before extraction and uses those tools only for the browser build.
- On Windows, `scripts/conpty.py` installs the pinned Microsoft ConPTY host and import library. Build from an x64 Visual Studio Developer Shell with LLVM installed; the workflow has the exact environment setup.

The release programs are `pi`, `pi-env`, `pi-fetch`, `pi-psychoscript`, `bgrep`, `bfd`, `pi-roam`, `pi-roam-desktop`, `pi-chord`, `pi-durable`, `pi-store` and `pi-evals` (`*.exe` on Windows). On Windows the ConPTY files are `conpty.dll` and `OpenConsole.exe`. The installer does not build or download anything; it copies and checks these files.

Keep the complete `pi-web/` directory beside `pi-roam`. Its `base.txt` identifies one revision of the page assets. Rebuild the client whenever you change a module, the page or its stylesheet. `scripts/web.py` stages the full build in a sibling directory, then replaces the previous version. The server loads these files once on startup.

Run the installation test after building:

```sh
python3 scripts/install_test.py
```

The test uses disposable directories and checks staging, packaging, the installed layout, installed commands with standard input closed, subprocess CLI runs with closed stdin, idempotence, updates, rollback, hashes, POSIX modes, archive extraction under a restrictive umask and refusal to modify user data. `--bin DIR` tests binaries from another build directory.

## Stage

Staging creates an isolated directory containing only the release files and a manifest:

```sh
python3 scripts/install.py stage --out /tmp/pi-blood-release
```

`--out` must be a new or empty directory outside the repository and outside the source `bin/` directory. `--bin DIR` selects a different built-binary directory; the default is `blood/bin`. Staging validates all source files and documentation paths before creating anything, copies and verifies the release in a hidden sibling temporary directory, and moves it into place only after verification. On any failure it removes its temporary directory, removes any destination parent directories it created, and leaves an existing target untouched, including an existing empty target. An existing non-empty target is refused and its contents are not changed. A failed final rename restores an existing empty target.

The staged directory is:

```text
<stage>/
  manifest.json
  pi
  pi-env
  pi-fetch
  pi-psychoscript
  bgrep
  bfd
  pi-roam
  pi-roam-desktop
  pi-chord
  pi-durable
  pi-store
  pi-evals
  pi-models.json
  pi-docs/
    README.md
    docs/
    roam/
    examples/
  pi-web/
    index.html
    base.txt
    app.js
    blood-core.js
    LICENSE.blood-web.txt
    roam.wasm
    styles.css
    sw.js
    manifest.webmanifest
    icons/
      favicon.svg
      apple-touch-icon.png
      icon-192.png
      icon-512.png
    tokens.css
    fonts/elanor/
      niphra-sans.css
      niphra-serif.css
      niphra-mono.css
      files/
      licenses/
```

On Windows the programs have `.exe` suffixes and the directory also contains `conpty.dll` and `OpenConsole.exe`.

Only these files are copied:

- The twelve programs named above.
- `pi-models.json`, which must match the repository catalog pin in `nix/model-catalog.json`.
- `pi-docs/`: regular `.md`, `.blood` and `.json` files, including `pi-docs/README.md`.
- `pi-web/`: the client files and icons listed above, plus regular `.css`, `.woff2` and `.txt` files. The installer accepts scripts, WebAssembly and HTML only at their listed paths.
- On Windows, `conpty.dll` and `OpenConsole.exe`.

Everything else in `blood/bin/` is omitted: development binaries such as `pi-roam-next`, downloaded archives and licenses, ConPTY packages, source files, symlinks and unrelated data. A required source file that is a symbolic link, Windows junction or other reparse point, missing, or not a regular file is refused. A link, junction or other reparse point anywhere in `pi-docs/` or `pi-web/` is refused; unrelated files there with other suffixes are omitted.

Staging normalizes modes: directories are `0755`, programs are `0755`, and data and documentation are `0644`. This holds even under a restrictive `umask`. `manifest.json` is written in UTF-8 with a final newline and mode `0644`, lists files in UTF-8 byte order, and contains no timestamps, absolute paths or machine-specific data:

```json
{
  "format": 2,
  "product": "pi-blood",
  "files": [
    {
      "path": "bfd",
      "size": 1599088,
      "sha256": "<64 lowercase hex digits>",
      "mode": "0755"
    }
  ]
}
```

Each path has a fixed expected mode: programs (and `OpenConsole.exe`) are `0755`, everything else is `0644`. A manifest that assigns another mode to a path is rejected, including a non-string mode. Format 2 requires all twelve programs, `pi-models.json`, `pi-docs/README.md`, the Roam client and icons, `pi-web/tokens.css`, the three shared Elanor font stylesheets, and on Windows `conpty.dll` and `OpenConsole.exe`. The same inputs produce the same manifest and file bytes. `manifest.json` is not listed as one of its own files.

An older format 1 installation contains the fonts and tokens. Its `.css`, `.woff2` and `.txt` files may include the browser stylesheet and license. `install` verifies that layout and its hashes before upgrading it to format 2. In format 2, staging and verification also check the WebAssembly header, the 4 MiB per-file limit for required assets and the complete bundle against the revision in `base.txt`.

## Package

Create a portable archive of the staged release:

```sh
python3 scripts/install.py package --out /tmp/pi-blood-release.tar.gz
python3 scripts/install.py package --out /tmp/pi-blood-release.zip
```

`--out` must be a new path ending in `.tar.gz`, `.tgz`, `.tar` or `.zip`, outside the repository and outside the source `bin/` directory. `--bin DIR` selects a different built-binary directory. The archive has the staged layout at its root (no top-level folder), including `manifest.json` and all directory entries. Entries are written in UTF-8 path order with fixed metadata: modes `0755`/`0644`, tar modification time 0 and owner 0, zip timestamps 1980-01-01 and Unix mode attributes. Gzip headers use modification time 0 and level 9. The same inputs and compression library produce the same archive bytes. Packaging validates the source and stages the release in a temporary sibling directory first; on failure it removes the temporary files and any parent directories it created and leaves no output archive.

### Unpacking an archive

Archives are not signed and do not install themselves. On POSIX, the extraction directory is not stored in the archive, so create it with mode `0755` before extracting. Extract tar archives with `-p` so the archive's exact file and directory modes are restored even under a restrictive umask such as `077`:

```sh
mkdir /path/to/pi-blood
chmod 0755 /path/to/pi-blood
tar -xpf /tmp/pi-blood-release.tar.gz -C /path/to/pi-blood
python3 scripts/install.py verify --dest /path/to/pi-blood
```

Without the `chmod`, an extraction root created under umask `077` is `0700` and verification refuses it. Without `-p`, a restrictive umask can also change extracted file and directory modes.

Zip archives store the same Unix mode attributes, but zip extraction tools differ: some ignore the attributes or apply the process umask (Python's `zipfile` does not restore them), and the extraction root is still created separately. On POSIX, after extracting a zip, set the extraction root to `0755` and restore the archive's `0755`/`0644` modes before verification, or use a tar archive when you need verification to pass directly. On Windows, verification does not check POSIX mode bits, so normal zip extraction is sufficient. Verify the unpacked directory with `install.py verify --dest DIR`.

## Install

Install with the platform default directory, or choose one explicitly:

```sh
python3 scripts/install.py install
python3 scripts/install.py install --dest /path/to/pi-blood
```

Default destination:

| System | Default directory |
| --- | --- |
| macOS | `~/Library/Application Support/Pi/blood` |
| Linux and other POSIX systems | `$XDG_DATA_HOME/pi/blood` when `XDG_DATA_HOME` is an absolute path, otherwise `~/.local/share/pi/blood` |
| Windows | `%LOCALAPPDATA%\Pi\blood` when `LOCALAPPDATA` is an absolute path, otherwise `%USERPROFILE%\AppData\Local\Pi\blood` |

The default is computed when the command runs from the platform's family data folder; the `blood` subfolder is specific to this installer and is not listed as a separate row in `packages/env/docs/paths.md`. macOS uses `$HOME` (or the user's home directory when `HOME` is unset) and ignores `XDG_*` variables. Linux and other POSIX systems use `$XDG_DATA_HOME/pi/blood` only when `XDG_DATA_HOME` is absolute; otherwise they use `$HOME/.local/share/pi/blood`. Windows uses `%LOCALAPPDATA%\Pi\blood` only when `LOCALAPPDATA` is absolute; otherwise it uses `%USERPROFILE%\AppData\Local\Pi\blood`, falling back to `HOME` or the user's home directory when `USERPROFILE` is unset. Use `--dest` to choose the location explicitly instead of relying on the environment.

The installation directory is separate from Pi's agent directory, Pi Roam stores, `pi-env` enrollment data, and configuration directories.

The installed layout is the staged layout at `<dest>/`:

```text
<dest>/
  manifest.json
  pi
  pi-env
  pi-fetch
  pi-psychoscript
  bgrep
  bfd
  pi-roam
  pi-roam-desktop
  pi-chord
  pi-durable
  pi-store
  pi-evals
  pi-models.json
  pi-docs/
  pi-web/
```

On Windows the twelve programs are `*.exe`, with `conpty.dll` and `OpenConsole.exe` beside them.

Installation stages into a hidden sibling directory named `.<dest-name>.stage-*`, verifies its manifest and hashes, and then moves it into place. If `<dest>` already exists it must be empty, or it must be a complete Blood installation whose manifest, exact file list, sizes, hashes and modes verify with no extra files, directories, symbolic links, junctions or other reparse points. A different valid Blood release is replaced by renaming the old directory to `.<dest-name>.old-*`, moving the new directory into place, and removing the old directory. If the second rename fails, the old directory is restored. Running install again with the same release changes nothing and reports that the directory is already up to date. If installation fails, it removes its temporary directory and any destination parent directories it created.

Installation refuses to modify or remove:

- a non-empty directory that is not a complete unmodified Blood installation;
- a directory containing extra files, extra directories, symbolic links, junctions or other reparse points;
- a symbolic link, junction or other reparse point used as the destination, including a junction to an empty directory;
- a non-directory destination;
- the filesystem root, the home directory itself, or a path overlapping the repository root or source `bin/` directory.

There is no force option and the installer does not edit `PATH`, shell profiles, services or Pi user data. To update, run `install` again with the new build. Stop running Blood programs before updating or removing them, especially on Windows where open executables cannot be renamed or removed.

## Verify

```sh
python3 scripts/install.py verify --dest /path/to/pi-blood
```

Verification checks the manifest structure, the exact set of files and directories, the absence of symbolic links, junctions, other reparse points and extra entries, every file's size and SHA-256, and exact POSIX modes (`0755` for directories and programs, `0644` for data, documentation and `manifest.json`; Windows does not check POSIX bits). On Windows, verification also rejects regular files with `FILE_ATTRIBUTE_READONLY`, so an update or uninstall refuses the installation before removal can fail partway through. It exits nonzero and prints the reason when anything differs. With no `--dest`, it uses the platform default destination.

## Use

Add `<dest>` to `PATH` for the current shell, or invoke programs by absolute path. The installer does not change shell configuration.

POSIX:

```sh
export PATH="/path/to/pi-blood:$PATH"
pi --version
pi --help
pi --agent-dir "$HOME/.pi/agent" --list-models --all
pi-roam paths --pi default --json
pi-roam server --stdio --dir /path/to/roam-data
pi-roam-desktop --dir /path/to/roam-data
```

PowerShell:

```powershell
$env:Path = "C:\path\to\pi-blood;$env:Path"
pi --version
pi-roam-desktop --dir C:\path\to\roam-data
```

Keep the directory together: `pi` reads `pi-models.json` and `pi-docs/` beside itself and starts `pi-fetch`, `pi-psychoscript`, `bgrep` and `bfd` from the same directory. `pi-roam` and `pi-roam-desktop` use the staged documentation, helpers and `pi-web/` assets. The helper programs can be run directly, and the additional commands are `pi-chord`, `pi-durable`, `pi-store` and `pi-evals`.

The default agent directory is `~/.pi/agent`; use `--agent-dir` for isolated configuration and sessions. Pi Roam stores live under the paths reported by `pi-roam paths`; use `--dir` for an isolated Pi. Configure a model before sending messages. The installation test exercises commands offline with standard input closed and does not contact a provider.

## Uninstall

```sh
python3 scripts/install.py uninstall --dest /path/to/pi-blood
```

With no `--dest`, it removes the platform default installation. Uninstall verifies that the directory is exactly a complete Blood installation with no extra files, directories, symbolic links, junctions or other reparse points, then removes only `<dest>`. It refuses a non-Blood directory, a modified installation, or a directory with extra user files. It removes nothing outside `<dest>`, including agent configuration, sessions, Pi Roam databases, `pi-env` enrollment data, shell profile lines and PATH changes. If `<dest>` is already absent, uninstall reports that Blood is not installed and exits successfully.

If you added files inside `<dest>`, move them out first. There is no destructive force mode.

## Limits

- The installer packages local build outputs; it does not fetch releases, verify a remote signature, sign binaries, or provide automatic updates. The manifest and archives are not signed. Trust comes from building in the checkout and checking hashes against that build.
- There is no OS-specific installer package (MSI, pkg, deb or similar), uninstall registration, background service or PATH/profile editor. The `package` command writes portable archives only. Add and remove the PATH entry yourself.
- Stage, package and install require the repository's `nix/model-catalog.json` pin to match `pi-models.json` and all [required files](#stage) to exist. The binaries must match the current platform and have been built with the release scripts.
- If an update is interrupted after an old installation is renamed aside, a hidden `.<dest-name>.old-*` directory may remain beside `<dest>`. The installer does not automatically delete unknown sibling directories; inspect and remove leftovers manually after confirming they are not in use.
- The installer test covers the installation mechanics and offline command startup. It does not replace the native Blood checks, `scripts/check.py`, or `scripts/standalone.py`, and does not verify interactive desktop rendering or live provider access.
