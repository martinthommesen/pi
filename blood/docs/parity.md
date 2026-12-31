# Pi Blood parity checklist

This checklist maps every original package, application and major feature to its Blood implementation and states what is verified and what remains. A checked item has native Blood tests and, where the original client defines a protocol, a compatibility test under `blood/test/`.

Legend: `[x]` implemented and tested, `[~]` partial, `[ ]` not yet implemented.

## Verification on December 31, 2026

The integrated macOS build passed `blood --frozen check`, 51 native Roam tests, the three [local command tests](../test/roam-commands.test.ts) and the [PsychoScript worker checks](../scripts/codemode_test.py). The full [Roam client suite](../test/roam.test.ts) timed out. A focused rerun passed device links, browser invites and vault recovery. Two worker cases reported `Model unavailable: fixture/echo`. Revoking an upload host returned HTTP 403, but the temporary file was still present when the client checked. Cross-platform verification remains open.

## Original packages

| Original package | Blood packages | Status | Verified / remaining |
| --- | --- | --- | --- |
| `packages/schema` | `packages/schema` | [x] | Builders, compile, coercion, formats, lookarounds and conformance tests. |
| `packages/ai` | `packages/ai` | [~] | Catalog, selection, credential resolution, streaming (OpenAI, Anthropic, Google, Bedrock), tool calls, images, decisions, System One and Cloudflare fixtures. [Auth](../packages/ai/auth.blood) adds locked credential updates and OAuth refresh. Remaining: loopback login tests, Google AI Ultra signing, provider policies and live subscription verification. |
| `packages/agent` | `packages/agent` | [~] | Turn loop, events, streaming proxy, incremental tool arguments, metadata, cancellation and retry. [Scheduling tests](../packages/agent/scheduling_tests.blood) cover concurrent and sequential dispatch, completion order, transcript order and abort. [Hook tests](../packages/agent/hooks_tests.blood) cover argument and request preparation, nested tools, steering and turn completion. Remaining: compare complete event traces across both agent implementations. |
| `packages/coding-agent` | `packages/coding-agent` | [~] | Print/JSONL, RPC, TUI, sessions v3, compaction, resources, built-in extensions, skills, prompt templates, MCP, shell/file/search tools, PsychoScript and [auth commands](../packages/coding-agent/auth.blood). Remaining: external extensions, llama.cpp, masked key input, login catalog refresh, package management, config, startup selector and interactive parity. |
| `packages/tui` | `packages/tui` | [~] | Terminal rendering, editor history, kill ring, paste markers, completion, Markdown, keybindings and interactive daemon tests. Remaining: selector UI, keybinding migration in preferences, paste undo, mouse and clipboard support and full component audit. |
| `packages/codemode` | `packages/codemode`, `psychoscript/` | [~] | Standalone Blood PsychoScript worker and VM, nested tool validation, declarations, configurable limits and globals ([worker tests](../scripts/codemode_test.py)). Remaining: portable and remote sandbox APIs, namespace member fallback and source grammar. |
| `packages/chord` | `packages/chord-*` | [~] | Contracts, history/adapters, protocol 6 codecs, host activation/isolation/reload, jobs, store schema 4, queries, live watches, caches, migrations, series/replay, remote windows, state graph/registries, output streams. Remaining: exhaustive v1/v2 API parity audit. |
| `packages/durable` | `packages/durable`, `durable-*`, `harness` | [~] | Records, memory/JSONL/SQLite backends, transactions, forks, documents, transcripts, model context, tasks, sleeps, children, cancellation, harness turns/tools/hooks/compaction/codemode. Remaining: full spec §7/§12 edge audit. |
| `packages/env` | `packages/env`, `env-daemon` | [~] | Framed protocol, HTTP, jobs, files, watches, transfers, PTY, remote abort and ConPTY. [Blood](../test/kept-terminal.test.ts) and [original client](../../packages/env/test/kept-terminal.test.ts) suites exercise retained terminals across daemon connections, replay offsets, input, resize, exit and cleanup. Remaining: SSH and remote-environment parity, including reconnect in Roam. |
| `packages/mcp` | `packages/mcp` | [~] | MCP client/server over stdio/HTTP, tool discovery/calls, resources and auth fixtures. Remaining: full OAuth edge parity. |
| `packages/evals` | `packages/evals`, `eval-cli` | [~] | Discovery, paired plans, observations, reports, fixtures, transcript/session output and offline Docker worker test. Remaining: live-provider eval parity (not exercised offline). |
| `packages/telemetry` | `packages/telemetry` | [~] | [Differential tests](../test/telemetry.test.ts) cover memory/noop recorders, schema, metrics, stored queries and trace rendering. [Differences](telemetry.md#remaining-differences) include explicit clock sharing, runtime schema checks and synchronous callbacks. |

## Original applications

| Original application | Blood equivalent | Status | Verified / remaining |
| --- | --- | --- | --- |
| `apps/roam` | `apps/roam`, `packages/roam*` | [~] | Chord stdio, HTTP, workspaces, roles, groups, invites, requests, [local commands](../test/roam-commands.test.ts), owner links, a supervisor and [offline configuration reports](../packages/roam-config/). Remaining: live config and policy enforcement, cross-platform lifecycle verification, remote machines, plugin management, apply, Radius login/logout, restore and migrate. |
| `apps/roam` (browser) | `apps/roam-web` | [~] | [Blood Web build](../scripts/web.py), WASM client and browser bridge for storage and WebSockets. Remaining: server routing, installer staging, end-to-end sign-in and Chord verification, and full page UI. |
| `apps/roam-mac` (native desktop) | `apps/roam-desktop` | [~] | Native Blood `ui` window, local Pi switching, workspaces, session creation, model and thinking controls, transcript, composer, steering, queue, stop, draft restoration, retry and owner settings. FakeShell interaction tests and a loopback model test. Remaining: system appearance, remote connections, rich transcript, plugin views, packaging and updates. |
| `apps/roam-windows` (native desktop) | `apps/roam-desktop` | [~] | Shares the desktop app through Blood's Win32 host. Remaining: native window verification, platform integrations, installer and the shared desktop gaps above. |

## Roam plugins and features

| Plugin / feature | Status | Blood implementation / gap |
| --- | --- | --- |
| `things`, `sessions`, `preferences`, `translations` | [~] | `roam-things`, `roam-sessions`, `roam-preferences`; translations catalog/UI not ported. |
| `mentions` | [~] | Party, workspace, skill, Markdown and file mentions with send-time permission checks. Model and thinking mentions validate against the offered catalog and expand for the agent ([native tests](../packages/roam-worker/mention_tests.blood), [original contracts](../test/roam.test.ts)). Remaining: UI completion. |
| `files` | [~] | Local listing, read, search, completion, paging and file mentions. Signed `download`, `page`, `upload` and `attach` URLs stream byte ranges and fixed-length or chunked uploads. Access changes cancel open transfers. Successful uploads replace the file and update live folder and file views. Read-only attachments use single-use slots. Remaining: remote machines, contributed file types, shared folder reads and the Files pane. |
| `terminals` | [~] | Blood pty/VT runtime, foreground job confirmation, palette and VT replies, keyed writes, waits and capture. Signed WebSocket viewers support snapshots, acknowledgements, resize handoff, access changes and ended screens. Remaining: daemon-persisted programs, machine Settings list, asynchronous worker waits, graphics, hidden primary screen and full VT state on replay. |
| `git` / `vcs` | [~] | `pi.vcs`: Blood `git` backend for stack, changed files, patches, new-folder grouping, exact and similarity renames, symlinks and repository-local EOL and path quoting settings. `Vcs` object with comments store, admission and machine rules, drafts, reply/edit/resolve/remove, send to the main agent and review tools. Remaining: global config, attributes, LFS and large worktree files, remote-machine repositories, Changes pane UI. |
| `harness`, `prompt`, `tools`, `context`, `search`, `subagents` | [~] | Tool switches, prompts, instructions/skills/templates, context search/read, FTS5 message search, subagent spawn/wait/answers. Remaining: full parity audit of every tool switch and UI part. |
| `markdown-documents`, `transcript`, `canvas`, `html-widgets` | [~] | Text merge/receipts, transcript views, board store/rendering, widget versions/state/frame relay. Remaining: full web/page UI components. |
| `agent-to-agent`, `providers`, `model-tools`, `docs` | [~] | Networks, messages, reply grants, model catalog/tools, documentation shelf, [provider configuration](../packages/roam-providers/), Pi-layer model file watcher and worker access. Remaining: Secrets credentials, policy layers, live catalog refresh across clients, OAuth and UI. |
| `commands` | [ ] | Command palette, keybinding editor and `keybindings.json`. |
| `mcp` | [~] | [Roam MCP contracts and config](../packages/roam-mcp/), machine/project `mcp.json`, server objects, worker tools and live connections. Remaining: OAuth, device policy, server/admin files, retry behavior, file server status and UI. |
| `public-address` | [~] | Persistent Chord documents, process-only `--public-host`, `PublicBase`, invite origins, management tools, HTTP and WebSocket admission and revocation. Remaining: relay contributions and settings UI. |
| `auth`, `sign-in` | [~] | Hashed tokens, idle expiry, path-bound URLs, sign-in management, owner/device links, browser invites, shared assets, trusted local access, device revocation, current names and relay identity checks. Remaining: dynamic plugin provider routes and roster/group synchronization. |
| `secrets`, `radius`, `ssh` | [~] | [File vault](../packages/secrets/), recovery keys, migration, settings, recovery and server-local dispatch. Remaining: backup carry-over, external vaults, provider integration, Radius and SSH. |
| `backup`, `ports`, `shell-env`, `environments` | [~] | Local machine catalog, Work/Use rules, [login shell and environment watcher](../packages/shell-env/). Remaining: end-to-end worker verification, backup, ports and remote machine connections. |
| `runner` | [~] | Session workers run inside the server process. Remaining: separate processes, crash recovery, idle stop and rollout. |
| `chrome`, `coding`, `home`, `layout`, `onboarding`, `control`, `debug`, `host-bridge` | [~] | Server-side coding/session/control pieces and the owner-only `Onboarding` remote object with persisted track progress and live session reuse exist; full page UI, app frame, plugin management and desktop host bridge remain. |

## Cross-cutting requirements

- [x] Standalone runtime isolation check (`blood/scripts/standalone.py`) keeps the native programs independent of Node and OpenCode.
- [x] Offline provider fixtures; no paid API calls in tests.
- [~] The [Blood workflow](../../.github/workflows/blood.yml) runs check, lint and native tests on Linux, macOS and Windows. At the December 31 checkpoint, `blood --frozen check` passed locally on macOS. `blood --frozen lint` exited with 142 warnings, mainly redundant copies. CI stops at lint before running `blood --frozen test --all-reaching`.
- [~] Authenticated transport, remote connectivity and file transfers: sign-in token authority, owner/device links, loopback HTTP host, signed file routes, `/chord` and terminal WebSockets. Remaining: relays and remote machines.
- [~] Native Roam desktop: one cross-platform Blood app. CI builds the executable and exercises its model, window events and local server headlessly. Interactive verification on each OS remains.
- [~] [Standalone installer](../scripts/install.py) and [release checks](../scripts/install_test.py) cover staging, installation, upgrade, rollback and removal. Cross-platform archive verification and complete user documentation remain.
