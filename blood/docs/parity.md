# Pi Blood parity checklist

This checklist maps every original package, application and major feature to its Blood implementation and states what is verified and what remains. A checked item has native Blood tests and, where the original client defines a protocol, a compatibility test under `blood/test/`.

Legend: `[x]` implemented and tested, `[~]` partial, `[ ]` not yet implemented.

## Original packages

| Original package | Blood packages | Status | Verified / remaining |
| --- | --- | --- | --- |
| `packages/schema` | `packages/schema` | [x] | Builders, compile, coercion, formats, lookarounds and conformance tests. |
| `packages/ai` | `packages/ai` | [~] | Catalog, selection, credential resolution, streaming (OpenAI, Anthropic, Google, Bedrock), tool calls, images, decisions, System One and Cloudflare fixtures. Remaining: OAuth login, refresh, credential persistence and live subscription verification. |
| `packages/agent` | `packages/agent` | [~] | Turn loop, events, sequential tool calls and streaming proxy with incremental tool arguments, metadata, cancellation and retry handling. Remaining: parallel execution, request preparation, tool and turn hooks. |
| `packages/coding-agent` | `packages/coding-agent` | [~] | Print/JSONL, RPC, TUI, sessions v3, compaction, resources, built-in extensions, skills, prompt templates, MCP, shell/file/search tools and PsychoScript codemode. Remaining: external extensions (`--extension` is parsed only), llama.cpp, auth and package management commands, config, startup selector and interactive parity. |
| `packages/tui` | `packages/tui` | [~] | Terminal rendering, editor, autocomplete, fuzzy, Markdown, keys and interactive daemon tests. Remaining: full component/keybinding parity audit. |
| `packages/codemode` | `packages/codemode`, `psychoscript/` | [~] | Standalone Blood PsychoScript worker and VM, nested tool validation and tool signatures. Remaining: portable and remote sandbox APIs, configurable limits and globals, declaration rendering and source grammar. |
| `packages/chord` | `packages/chord-*` | [~] | Contracts, history/adapters, protocol 6 codecs, host activation/isolation/reload, jobs, store schema 4, queries, live watches, caches, migrations, series/replay, remote windows, state graph/registries, output streams. Remaining: exhaustive v1/v2 API parity audit. |
| `packages/durable` | `packages/durable`, `durable-*`, `harness` | [~] | Records, memory/JSONL/SQLite backends, transactions, forks, documents, transcripts, model context, tasks, sleeps, children, cancellation, harness turns/tools/hooks/compaction/codemode. Remaining: full spec §7/§12 edge audit. |
| `packages/env` | `packages/env`, `env-daemon` | [~] | Framed protocol, HTTP, process jobs, file search/list, watches, transfers, PTY terminals, remote abort and Windows ConPTY support. Remaining: SSH/remote-environment parity and daemon terminal retention. |
| `packages/mcp` | `packages/mcp` | [~] | MCP client/server over stdio/HTTP, tool discovery/calls, resources and auth fixtures. Remaining: full OAuth edge parity. |
| `packages/evals` | `packages/evals`, `eval-cli` | [~] | Discovery, paired plans, observations, reports, fixtures, transcript/session output and offline Docker worker test. Remaining: live-provider eval parity (not exercised offline). |
| `packages/telemetry` | `packages/telemetry` | [~] | Memory/noop recorders, metrics and render tests. Remaining: full schema/export parity audit. |

## Original applications

| Original application | Blood equivalent | Status | Verified / remaining |
| --- | --- | --- | --- |
| `apps/roam` | `apps/roam`, `packages/roam*` | [~] | Chord stdio and loopback HTTP server, workspaces, roles, groups, invites, requests and plugin features below. Remaining: browser application, remote machines, supervisor and background lifecycle, plugin management, apply, config, login/logout, restore and migrate commands. |
| `apps/roam-mac` (native desktop) | `apps/roam-desktop` | [~] | Native Blood `ui` window with a local server, workspaces, session creation, transcript, composer, steering, queue, stop, draft restoration and retry. FakeShell interaction tests and a loopback model test. Remaining: multi-Pi navigation, remote connections, app and plugin views, settings, host integration, packaging and updates. |
| `apps/roam-windows` (native desktop) | `apps/roam-desktop` | [~] | Shares the desktop app through Blood's Win32 host. Remaining: native window verification, platform integrations, installer and the shared desktop gaps above. |

## Roam plugins and features

| Plugin / feature | Status | Blood implementation / gap |
| --- | --- | --- |
| `things`, `sessions`, `preferences`, `translations` | [~] | `roam-things`, `roam-sessions`, `roam-preferences`; translations catalog/UI not ported. |
| `mentions` | [~] | Party, workspace, skill, Markdown and file mentions with send-time permission checks (`roam-worker/mentions.blood`, `roam-transcript/mentions.blood`). Remaining: model mention types and UI completion. |
| `files` | [~] | Local listing, read, search, completion, paging and file mentions. Signed `download`, `page`, `upload` and `attach` URLs stream byte ranges and fixed-length or chunked uploads. Access changes cancel open transfers. Successful uploads replace the file and update live folder and file views. Read-only attachments use single-use slots. Remaining: remote machines, contributed file types, shared folder reads and the Files pane. |
| `terminals` | [~] | Blood pty/VT runtime, foreground job confirmation, palette and VT replies, keyed writes, waits and capture. Signed WebSocket viewers support snapshots, acknowledgements, resize handoff, access changes and ended screens. Remaining: daemon-persisted programs, machine Settings list, asynchronous worker waits, graphics, hidden primary screen and full VT state on replay. |
| `git` / `vcs` | [~] | `pi.vcs`: Blood `git` backend for stack, changed files, patches, new-folder grouping, exact and similarity renames, symlinks and repository-local EOL and path quoting settings. `Vcs` object with comments store, admission and machine rules, drafts, reply/edit/resolve/remove, send to the main agent and review tools. Remaining: global config, attributes, LFS and large worktree files, remote-machine repositories, Changes pane UI. |
| `harness`, `prompt`, `tools`, `context`, `search`, `subagents` | [~] | Tool switches, prompts, instructions/skills/templates, context search/read, FTS5 message search, subagent spawn/wait/answers. Remaining: full parity audit of every tool switch and UI part. |
| `markdown-documents`, `transcript`, `canvas`, `html-widgets` | [~] | Text merge/receipts, transcript views, board store/rendering, widget versions/state/frame relay. Remaining: full web/page UI components. |
| `agent-to-agent`, `providers`, `model-tools`, `docs` | [~] | Networks, messages, reply grants, model catalog/tools, documentation shelf. Remaining: provider configuration objects, sign-in/OAuth, Secrets credentials, live catalog reload and UI. |
| `commands` | [ ] | Command palette, keybinding editor and `keybindings.json`. |
| `mcp` | [~] | Server tools setting and management metadata only. Remaining: Roam server objects, `mcp.json`, OAuth and worker tools. |
| `public-address` | [~] | Persistent Chord documents, process-only `--public-host`, `PublicBase`, invite origins, management tools, HTTP and WebSocket admission and revocation. Remaining: relay contributions and settings UI. |
| `auth`, `sign-in` | [~] | Hashed tokens, idle expiry, touch throttling, path-bound URL tokens, `MySignIns`, `PeopleSignIns`, owner/device link pages, sign-in probe, sign-out, revocation and live person edits. Remaining: browser invite flow, CLI owner links, shared page assets, relayed identities, plugin provider registry and local object dispatch. |
| `secrets`, `radius`, `ssh` | [~] | `pi.secrets` has authenticated AES-256-GCM values/sealed values, recovery keys and the file vault P4SK key custodian. Remaining: Secrets object/migration, Radius and SSH. |
| `backup`, `ports`, `shell-env`, `environments` | [~] | Local machine catalog and Work/Use rules; backup, ports, login shell env and remote machine connections remain. |
| `runner` | [~] | Session workers run inside the server process. Remaining: separate processes, crash recovery, idle stop and rollout. |
| `chrome`, `coding`, `home`, `layout`, `onboarding`, `control`, `debug`, `host-bridge` | [~] | Server-side coding/session/control pieces and the owner-only `Onboarding` remote object with persisted track progress and live session reuse exist; full page UI, app frame, plugin management and desktop host bridge remain. |

## Cross-cutting requirements

- [x] Standalone runtime isolation check (`blood/scripts/standalone.py`) keeps the native programs independent of Node and OpenCode.
- [x] Offline provider fixtures; no paid API calls in tests.
- [x] Native Blood tests (`blood --frozen test --all-reaching`), lint and check on Linux, macOS and Windows via `.github/workflows/blood.yml`.
- [~] Authenticated transport, remote connectivity and file transfers: sign-in token authority, owner/device links, loopback HTTP host, signed file routes, `/chord` and terminal WebSockets. Remaining: relays and remote machines.
- [~] Native Roam desktop: one cross-platform Blood app. CI builds the executable and exercises its model, window events and local server headlessly. Interactive verification on each OS remains.
- [~] Complete installation and user documentation for every ported component.
