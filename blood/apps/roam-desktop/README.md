# Pi Roam desktop

Open a local Pi in a native window. The window, the Roam server and its session workers run in the same Blood program. It needs no WebView, browser, Node or OpenCode.

## Build and run

Follow the [workspace build instructions](../../README.md#build-and-verify) to install the companion programs and model catalog. To build just the window, run these commands from `blood/` with Blood 0.0.26:

```sh
blood pkg fetch
blood --frozen build pi.desktop.main -o bin/pi-roam-desktop
bin/pi-roam-desktop --dir ./local-pi
```

On Windows use `bin\pi-roam-desktop.exe`. The [pinned UI toolkit](https://github.com/anomalyco/blood/tree/v0.0.26/pkg/ui) selects the native host at build time:

- **macOS:** Install Xcode Command Line Tools 16.3 or newer. The window uses AppKit and Metal.
- **Windows:** Use an x64 Visual Studio Developer Shell with the C++ desktop workload, Windows SDK, LLVM and `lld-link`. Follow the [workflow](../../../.github/workflows/blood.yml) for the ConPTY files and linker environment. The window uses Win32, DirectComposition, Direct3D 12 and DirectWrite.
- **Linux:** Use Clang 19 or newer. For a working window, install a Vulkan driver, wgpu-native v29 and development files for Wayland or XCB, xkbcommon, FreeType, HarfBuzz and Fontconfig. On Ubuntu the system packages include `libwayland-dev libxkbcommon-dev libxcb1-dev libxcb-randr0-dev libfreetype-dev libharfbuzz-dev libfontconfig-dev libvulkan-dev`. Follow the toolkit's Linux instructions for wgpu-native. The build can omit optional libraries when their headers are absent. Such a build can run the headless tests even if it cannot display a window.

## Choose a Pi

`--dir PATH` uses `PATH/blood` for the store and sessions, and `PATH/agent` for agent configuration. `--pi NAME` uses the same directories as `pi-roam paths --pi NAME`. Names match `[a-z0-9][a-z0-9_-]{0,31}`. With neither option the name is `default`. `--agent-dir PATH` overrides the agent settings location in either mode.

The [local server](../../packages/roam/local.blood) keeps its store directory private on POSIX. It holds an exclusive lock until shutdown. If another window or `pi-roam server` already has the store open, close it and choose **Try again**. The app uses the trusted local owner directly and opens no HTTP listener.

## Sessions

Choose a project or session in the sidebar, or select **New session**. **Back** returns to the workspace. Configure a model provider in the Pi's agent directory before sending. Messages can contact that provider and execute tools on this machine.

- The workspace view chooses the model and thinking level for a new session. It starts from the last offered provider's first model at `medium`; **New session** passes the choice to the session's make input.
- An open session shows its saved model from `ConversationChoice` and the models its own agents may use from `SessionModels`. A pick keeps the current thinking level; a thinking pick keeps the model. A refused change restores the saved choice and says why.
- The thinking list contains the levels the chosen model reports. A saved level the model does not run at shows and runs at the next higher offered level, else the highest.
- With no model offered, a model no longer offered (including after reopening with another agent catalog), or a refused models hold, the window says why instead of offering stale choices. Without Configure, the choice is read-only. Session switches release the old holds and load the new session's choice and offered models.
- **Send** or Enter steers a running agent. Alt+Enter (Option+Enter on macOS) queues a follow-up.
- **Stop** interrupts the run. Queued messages returned by the worker go back into the draft in order.
- Switching sessions preserves unsent text for each session while the window is open. A refused send restores the message before any newer text.

The [bridge](bridge.blood) follows workspace activity, the current conversation, returned messages, `ConversationChoice`, `SessionModels` and the session's agent through Chord. It checks revisions on window events and on a 60 ms timer. Model rows are fetched through `SessionModels.list` once per offered-provider list and retained across polls and rights changes. Switching sessions leaves pending calls alive until the server replies.

## Verification and limits

`blood --frozen test apps/roam-desktop/ --timeout 120` drives the window using `ui.FakeShell`, opens isolated stores, exercises writer exclusion and runs a conversation against a loopback model. These tests do not exercise the OS renderer or window manager.

This version supports one local Pi. Remote connections, switching Pis, supervisor and update controls, installers, settings, project creation and plugin panes remain. The transcript displays text, author names, tool names and status at each published revision. It lacks token-by-token updates, automatic scrolling, history paging, rich formatting and attachments. A returned mention becomes plain text.
