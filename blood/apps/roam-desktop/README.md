# Pi Roam desktop

A native desktop window on a local Pi, written in Blood over `pkg/ui`. It lists the Pi's workspaces and sessions, opens a session's transcript and sends messages from a composer. It runs no Node, no WebView, no JavaScript and no OpenCode: the window, the Pi and its workers are one Blood program.

## How it works

- The app is its own Pi. `Desk.open` creates `<data>/blood/` as a private directory (0700 on POSIX), takes an exclusive lock on the store's sibling sentinel (`.store.sqlite.lock`) with `std.sys.Fs.try_lock_path`, and opens `pi.roam.open(<data>/blood/store.sqlite, <data>/blood/scratch)` with workers under `<data>/blood/sessions` and agent settings in `<data>/agent` (or `--agent-dir`). A second window or process on the same data directory is refused with "This Pi is already open in another window or process" instead of touching the live database.
- The window's identity is the Pi's local owner (`Server.local_principal`). The app holds `pi.things.me`, the current `pi.things.workspace` (following `children` and `activity`) and, for an open session, `pi.sessions.agent-conversation` (following `returned`). It calls `makeWorkspace` (new session), `submit`, `abort` and `take` through `pi.host.Host`, and drives the server with `Server.drive` from the window loop every turn; a 60 ms `Shell.every` timer wakes the loop when the user does nothing.
- Snapshots are parsed into plain structs in `model.blood` (`WorkspaceInfo`, `SessionView`, `Line`); `lines_from_view` projects transcript entries (person inputs, chat, assistant text and tool-call names, compaction notices) and `live_status` reads `pi.live` (`working`, `failed`/`no_model`, `stopped`, `idle`). The window (`view.blood`) is drawn from that state alone, and `update` is pure: it queues effects (`OpenWorkspace`, `OpenSession`, `CreateSession`, `Submit`, `Abort`, `Take`, `Restart`) that `main.blood` runs against the `Desk`.

## Build and run

From `blood/` with Blood 0.0.26:

```sh
blood pkg fetch
blood check apps/roam-desktop/
blood lint apps/roam-desktop/
blood test apps/roam-desktop/ --timeout 60
blood build pi.desktop.main -o bin/pi-roam-desktop
bin/pi-roam-desktop --dir /path/to/an/isolated/pi
```

`--pi NAME` opens that named local Pi (`pi-roam --pi NAME`'s data directory, `default` when neither flag is given); `--dir PATH` opens the Pi at PATH; `--agent-dir PATH` selects the agent settings directory (default: `<data>/agent`, or the Pi's config `agent` folder with `--pi`). `--help` prints usage.

Real model calls need the Pi's agent configuration (`settings.json`/`models.json` in the agent directory) and, for HTTPS providers, `pi-fetch` and `pi-models.json` beside the executable, as `pi-roam` does; loopback `http://127.0.0.1` providers talk directly from the process.

## Tests

- `model_tests.blood`: pure navigation and composer state, transcript/live projection from JSON, and FakeShell window tests that click a session row, focus the composer, type a draft and press Send by stable node ids.
- `bridge_tests.blood`: an isolated temporary Pi per test (`TMPDIR`, removed afterwards). One lists the root, creates a session, opens it, sends a message and checks the transcript; one checks that a second `Desk` on the same store is refused; one runs an offline loopback chat-completions fixture in a forked thread and checks that the assistant's reply ("The answer is 42.") lands in the transcript through the real worker and model-call path. No user data, no network beyond loopback, no paid requests.

## Supported

- Sidebar rail: connection stage and owner ("Connected as Owner"), Back across the workspace trail and out of a session, the current workspace's children (sessions, projects, other workspaces) with presence dot and attention (`working`, `needs you`, `failed`) or summary, active-session highlight, New session (when the workspace's `makes` offers `pi.sessions.session`), loading and empty states.
- Session pane: name, live status ("Working…", tool/compaction detail, "The agent failed: …", "Stopped", "Ready"), Stop while working, transcript in order, composer with Send (disabled while blank/sending) and Cmd/Ctrl+Enter, restored returned draft after a stop (`returned` → `take`), a hint when no model is configured.
- Failure handling: store lock contention, missing/invalid data directory, Pi startup errors, hold/call errors and server `drive` errors all surface in the window as a notice or the unavailable pane with Try again, which closes and reopens the Pi.
- macOS arm64 is what this checkout built and exercised. Windows uses the same `pkg/ui` host (Win32/Direct3D 12/DirectWrite) and `std.sys` file locks; it has not been built or run here.

## Limitations

- One window, one local Pi; no remote or Radius Pis, no Pi directory/switcher, no supervisor, no updater, no installer or packaging.
- Read and send only: no project creation, model picker or settings UI, no rename/archive/share/search/requests, no mentions or attachments, no image rendering, no Markdown or syntax formatting, no per-tool result cards (tool calls are listed by name), no multiple conversations per session, no history paging beyond the server's default transcript window.
- The app is the Pi while it runs: a separately started `pi-roam server` on the same data directory is not detected by the app's lock, so do not run both on one store.
- The transcript shows the newest state only after the server publishes it (the 60 ms poll); there is no token-by-token streaming view.
