# Pi Roam desktop

A native desktop window on a local Pi, written in Blood over `pkg/ui` (pinned 0.0.26). It lists the Pi's workspaces and sessions, opens a session's transcript and sends messages from a composer. It runs no Node, no WebView, no JavaScript and no OpenCode: the window, the Pi and its workers are one Blood program.

## How it works

- The app is its own Pi. `Desk.open` creates `<data>/blood/` as a private directory (0700 on POSIX), takes an exclusive lock on the store's sibling sentinel (`.store.sqlite.lock`) with `std.sys.Fs.try_lock_path`, and opens `pi.roam.open(<data>/blood/store.sqlite, <data>/blood/scratch)` with workers under `<data>/blood/sessions` and agent settings in `<data>/agent` (or `--agent-dir`). A second window or process on the same data directory is refused with "This Pi is already open in another window or process" instead of touching the live database.
- The window's identity is the Pi's local owner (`Server.local_principal`). The app holds `pi.things.me`, the current `pi.things.workspace` (following `children` and `activity`) and, for an open session, `pi.sessions.agent-conversation` (following `returned`). It calls `makeWorkspace` (new session), `submit`, `abort` and `take` through `pi.host.Host`, and drives the server with `Server.drive` from the window loop every turn (with the `pi.env.Pipe` service that `Server.drive` now requires, provided at the program root and in the tests); a 60 ms `Shell.every` timer wakes the loop when the user does nothing.
- Snapshots are parsed into plain structs in `model.blood` (`WorkspaceInfo`, `SessionView`, `Line`); `lines_from_view` projects transcript entries (owner inputs, other people/agent/plugin inputs with their author, chat, assistant text and tool-call names, compaction notices) and `live_status` reads `pi.live` (`working`, `failed`/`no_model`, `stopped`, `idle`). The window (`view.blood`) is drawn from that state alone, and `update` is pure: it queues effects (`OpenWorkspace`, `OpenSession`, `CreateSession`, `Submit`, `Abort`, `Take`, `Restart`) that `main.blood` runs against the `Desk`.
- `Desk.pump` compares the held workspace and conversation snapshot revisions (`Host.stamp`) every turn and marks the window dirty when a followed `children`, `activity` or `returned` document changes, so replies, live status and attention updates reach the window while the user does nothing. A reference with a call still in flight is retired only after that call's result is collected, so switching sessions or workspaces does not cancel a send or a take.
- Drafts are per session (`App.drafts`): switching sessions or closing one keeps its unsent text, and reopening restores it. A refused send goes back into its own session's draft before newer text. Returned queued messages (`returned`) are taken one at a time in order; each won take is prepended before the user's draft and after earlier returned messages, while a take another composer won is not duplicated or retried. Restart keeps drafts and puts back any in-flight send or take text before reopening the Pi.
- Composer input is sent as typed (blank-only drafts are ignored). Send steers a working agent (`whenBusy: "steer"`), matching Pi's Enter; Enter, Cmd+Enter or Ctrl+Enter sends (`whenBusy: "steer"`); Option/Alt+Enter queues a follow-up (`whenBusy: "followUp"`). Failed session/workspace opens clear or fall back instead of leaving a loading pane, and failed submit/open responses are shown as notices.
- Public-host support in Roam (`--public-host`, `allow_host`, HTTP/WebSocket admission) is for the loopback HTTP host and signed terminal viewers. This app uses the trusted stdio/owner path only, so it needs no public host and does not open an HTTP listener; the Pi's world still seeds its public address as the server does.

## Build and run

The app uses Blood 0.0.26 and only existing pinned dependencies from the `anomalyco/blood` tag `v0.0.26` (`ui`, `ui.app`, and their pure Blood helpers `abi`, `gpu`, `motion`, `ui.authority`, `ui.handoff`, `ui.render_plan`, recorded in `blood/package.lock`). Nothing else is fetched.

### All platforms

From `blood/` with `blood` 0.0.26 on `PATH`:

```sh
blood pkg fetch
blood --frozen check
blood --frozen lint
blood test apps/roam-desktop/ --timeout 60
blood build pi.desktop.main -o bin/pi-roam-desktop      # bin/pi-roam-desktop.exe on Windows
```

The tests open no window: the model and window tests use `ui.FakeShell`, and the bridge tests run an isolated temporary Pi (in `TMPDIR`, removed afterwards) and an offline loopback fixture. They need no display, GPU or renderer, so they run on a bare Linux CI runner too. The window itself needs `pkg/ui`'s native host for the platform.

`blood check` type-checks every target. To confirm another target compiles without that platform's C toolchain, emit IR (host-free, no C compilation or link):

```sh
blood build pi.desktop.main --target linux-x64 --emit ir -o /tmp/pi-desktop-linux.ll
blood build pi.desktop.main --target windows-x64 --emit ir -o /tmp/pi-desktop-win.ll
blood build pi.desktop.main --target linux-arm64 --emit ir -o /tmp/pi-desktop-linux-arm64.ll
```

### macOS

- Needs Xcode Command Line Tools 16.3 or newer (Clang, Apple SDK frameworks). `pkg/ui` links AppKit, Metal, QuartzCore, CoreText, CoreGraphics, ImageIO, UniformTypeIdentifiers, Carbon, CoreVideo and IOSurface.
- Build and run:

```sh
blood build pi.desktop.main -o bin/pi-roam-desktop
bin/pi-roam-desktop --dir /path/to/an/isolated/pi
```

- macOS arm64 is built and exercised in this checkout; macOS x64 uses the same sources.

### Linux

- `pkg/ui` needs Clang 19 or newer, a Vulkan driver, `wgpu-native` v29, and the development packages for Wayland, XCB, xkbcommon, FreeType, HarfBuzz and Fontconfig (Debian/Ubuntu: `libwayland-dev libxkbcommon-dev libxcb1-dev libxcb-randr0-dev libfreetype-dev libharfbuzz-dev libfontconfig-dev`, plus a Vulkan driver and `libvulkan-dev` for the loader). The optional libraries are linked only when their headers are found; without them the package still checks and its headless tests pass, but a window cannot open.
- When `wgpu-native` is outside the system search paths, point `BLOOD_CC` at a Clang wrapper that adds `-DUI_LINUX_HAS_WGPU=1 -I<prefix>/include -L<prefix>/lib -Wl,-rpath,<prefix>/lib` (the wrapper must be named `clang` or `*-clang`; see `pkg/ui/README.md`, "Linux: install wgpu-native outside the system search paths").
- Build and run:

```sh
blood build pi.desktop.main -o bin/pi-roam-desktop
bin/pi-roam-desktop --dir /path/to/an/isolated/pi
```

- If no window can be opened (no display or no renderer), the app prints "the window could not be opened" to stderr and exits with code 2. Screen-reader support, Wayland input methods and horizontal scrolling are absent in `pkg/ui` 0.0.26 on Linux.

### Windows

- `pkg/ui` on Windows uses Win32, DirectComposition, Direct3D 12, DirectWrite, IMM32 and UI Automation (experimental in 0.0.26). Builds need LLVM/Clang and `lld-link` (Clang 16 or newer), Visual Studio Build Tools with the C++ desktop workload and a Windows 10/11 SDK, and PowerShell 7 for the Blood installer. Run from an x64 Visual Studio Developer Shell or set the environment as the Blood workflow does (`LIB`, `LIBPATH`, `INCLUDE`, `WindowsSdkDir`, `WindowsSDKVersion`, `VCToolsInstallDir`, `clang.exe` on `PATH`, `BLOOD_WIN_DIRECT_LLD=1`); see `blood/docs/windows-bootstrap.md` and `.github/workflows/blood.yml`.
- Build and run (PowerShell, from `blood\`):

```powershell
blood build pi.desktop.main -o bin\pi-roam-desktop.exe
.\bin\pi-roam-desktop.exe --dir C:\path\to\isolated\pi
```

- The Windows host has not been built or run in this checkout; its code path is the same `ui`/`ui.app` API, `pi.env.Pipe` has a `PeekNamedPipe` implementation, and the store lock uses `std.sys.Fs.lock`. `pkg/ui` 0.0.26 draws its own Win32 window (no WinUI caption buttons or Snap Layouts).

### Arguments

`--pi NAME` opens that named local Pi (`pi-roam --pi NAME`'s data directory, `default` when neither flag is given). The name must match `pi-roamd`'s rule (`[a-z][a-z0-9_-]{0,31}`), so path-like names such as `../x` are refused. `--dir PATH` opens the Pi at PATH; `--agent-dir PATH` selects the agent settings directory (default: `<data>/agent`, or the Pi's config `agent` folder with `--pi`). Relative `--dir` and `--agent-dir` paths resolve against the current directory in both modes. `--help` prints usage.

Real model calls need the Pi's agent configuration (`settings.json`/`models.json` in the agent directory) and, for HTTPS providers, `pi-fetch` and `pi-models.json` beside the executable, as `pi-roam` does; loopback `http://127.0.0.1` providers talk directly from the process.

## Platform notes from the pinned `pkg/ui` 0.0.26

- The package declares per-OS native sources and link rules in `pkg/ui/package.blood`: `mac/*.m` with Apple frameworks, `linux/*.c` with optional Wayland/XCB/wgpu-native/HarfBuzz/FreeType/Fontconfig libraries, and `win/*.c` with `d3d12 dxgi dwrite dcomp dwmapi imm32 ole32 oleaut32 dxguid user32 gdi32`.
- `ui` requires `allow_ffi: true` and `allow_callbacks: ["blood_ui_live_relayout_cb"]` on the dependency; `ui.app` requires `allow_ffi: true`. Both are declared in `package.blood`.
- `pkg/ui`'s `ui.desktop` (file dialogs, notifications, clipboard, credentials) is not used by this app and was dropped from its dependencies; the app needs no platform desktop integration.
- Shortcuts use `ui.Mods.cmd`: Cmd+Enter on macOS; on Linux and Windows `pkg/ui` maps Ctrl to `cmd`, so Ctrl+Enter sends there too. Option+Enter (macOS) or Alt+Enter queues the message instead of steering.
- `pkg/ui` 0.0.26 on Linux has no screen reader support, no Wayland input method and no horizontal scrolling, and `frost` styling works only on macOS (not used here).

## Tests

- `model_tests.blood`: pure navigation and composer state, per-session draft isolation, failed-send restoration, ordered multi-item returned drafts and lost-take handling, restart reset, `--pi` name validation, author-aware input projection, transcript/live projection from JSON, and FakeShell window tests that click a session row, focus the composer, type a draft and press Send by stable node ids.
- `bridge_tests.blood`: an isolated temporary Pi per test (`TMPDIR`, removed afterwards). One lists the root, creates a session, opens it, sends a message and checks the transcript, checks a losing `take` reports `false`, and checks leaving a session does not cancel an in-flight submit; one checks that a second `Desk` on the same store is refused; one runs an offline loopback chat-completions fixture in a forked thread and checks that the assistant's reply ("The answer is 42.") lands in the transcript through the real worker and model-call path and marks the window dirty when the followed snapshot revision changes. No user data, no network beyond loopback, no paid requests.

## Supported

- Sidebar rail: connection stage and owner ("Connected as Owner"), Back across the workspace trail and out of a session, the current workspace's children (sessions, projects, other workspaces) with presence dot and attention (`working`, `needs you`, `failed`) or summary, active-session highlight, New session (when the workspace's `makes` offers `pi.sessions.session`), loading and empty states.
- Session pane: name, live status ("Working…", tool/compaction detail, "The agent failed: …", "Stopped", "Ready"), Stop while working, transcript in order, composer with Send (disabled while blank/sending), Enter or Cmd/Ctrl+Enter to steer and Option/Alt+Enter to queue, every returned queued message taken back in order before the draft after a stop (`returned` → `take`), per-session drafts, refused sends restored to the draft, a hint when no model is configured.
- Failure handling: store lock contention, missing/invalid data directory, Pi startup errors, hold/call errors and server `drive` errors all surface in the window as a notice or the unavailable pane with Try again, which closes and reopens the Pi; Try again clears stale session, loading and pending state while keeping per-session drafts, and failed session opens clear back to the workspace while failed workspace opens fall back to the previous workspace. A window that cannot open exits with code 2 and a message.

## Limitations

- One window, one local Pi; no remote or Radius Pis, no Pi directory/switcher, no supervisor, no updater, no installer or packaging.
- Read and send only: no project creation, model picker or settings UI, no rename/archive/share/search/requests, no mentions or attachments, no image rendering, no Markdown or syntax formatting, no per-tool result cards (tool calls are listed by name), no multiple conversations per session, no history paging beyond the server's default transcript window.
- The app is the Pi while it runs: a separately started `pi-roam server` on the same data directory is not detected by the app's lock, so do not run both on one store.
- The transcript shows the newest state only after the server publishes a new snapshot revision (driven by the 60 ms loop); there is no token-by-token streaming view and the transcript does not auto-scroll to the newest row.
- Restored returned messages are restored as their words (`said`); mention chips are not reconstructed, so a restored `@label` is plain text when sent again. Presence `summary` is an object in the workspace contract and is not rendered; only attention labels are shown. A live `no_model` failure shows the generic missing-model hint rather than the server's detailed reason.
- Linux and Windows builds were verified here only up to cross-target IR emission (`--emit ir`) from macOS; a native Linux or Windows build and run is still needed to confirm the `pkg/ui` host on those systems.
