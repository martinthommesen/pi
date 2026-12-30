# Pi Blood parity checklist

This checklist maps every original package, application and major feature to its Blood implementation and states what is verified and what remains. A checked item has native Blood tests and, where the original client defines a protocol, a compatibility test under `blood/test/`.

Legend: `[x]` implemented and tested, `[~]` partial, `[ ]` not yet implemented.

## Original packages

| Original package | Blood packages | Status | Verified / remaining |
| --- | --- | --- | --- |
| `packages/schema` | `packages/schema` | [x] | Builders, compile, coercion, formats, lookarounds and conformance tests. |
| `packages/ai` | `packages/ai` | [~] | Catalog, selection, auth, streaming (OpenAI, Anthropic, Google, Bedrock), tool calls, images, decisions, System One and Cloudflare fixtures. Live subscription compatibility is unverified; no paid calls. |
| `packages/agent` | `packages/agent` | [x] | Turn loop, events, client and proxy tests. |
| `packages/coding-agent` | `packages/coding-agent` | [~] | CLI, print/JSONL, RPC, TUI, sessions v3, compaction, resources, extensions, skills, prompt templates, MCP, shell/file/search tools and PsychoScript codemode. Remaining: full extension API surface and interactive parity edge cases. |
| `packages/tui` | `packages/tui` | [~] | Terminal rendering, editor, autocomplete, fuzzy, Markdown, keys and interactive daemon tests. Remaining: full component/keybinding parity audit. |
| `packages/codemode` | `packages/codemode`, `psychoscript/` | [x] | Standalone Blood PsychoScript worker and VM; isolated process and nested tool validation tests. |
| `packages/chord` | `packages/chord-*` | [~] | Contracts, history/adapters, protocol 6 codecs, host activation/isolation/reload, jobs, store schema 4, queries, live watches, caches, migrations, series/replay, remote windows, state graph/registries, output streams. Remaining: exhaustive v1/v2 API parity audit. |
| `packages/durable` | `packages/durable`, `durable-*`, `harness` | [~] | Records, memory/JSONL/SQLite backends, transactions, forks, documents, transcripts, model context, tasks, sleeps, children, cancellation, harness turns/tools/hooks/compaction/codemode. Remaining: full spec §7/§12 edge audit. |
| `packages/env` | `packages/env`, `env-daemon` | [~] | Framed protocol, HTTP, process jobs, file search/list, watches, transfers, PTY terminals, remote abort and Windows ConPTY support. Remaining: SSH/remote-environment parity and daemon terminal retention. |
| `packages/mcp` | `packages/mcp` | [~] | MCP client/server over stdio/HTTP, tool discovery/calls, resources and auth fixtures. Remaining: full OAuth edge parity. |
| `packages/evals` | `packages/evals`, `eval-cli` | [~] | Discovery, paired plans, observations, reports, fixtures, transcript/session output and offline Docker worker test. Remaining: live-provider eval parity (not exercised offline). |
| `packages/telemetry` | `packages/telemetry` | [~] | Memory/noop recorders, metrics and render tests. Remaining: full schema/export parity audit. |

## Original applications

| Original application | Blood equivalent | Status | Verified / remaining |
| --- | --- | --- | --- |
| `apps/roam` (Pi Roam server) | `apps/roam`, `packages/roam*` | [~] | Chord stdio server, things/roles/groups/invites/requests, preferences, sessions/workers, transcript/history/search, documents/text merging, boards/canvas, widgets/frame relay, files browsing/search, file mentions, terminals, version control review, manuals, network messages, model tools. Remaining: full sign-in link providers/pages, remote machines, plugins not yet ported (see Roam features). |
| `apps/roam-mac` (native desktop) | `apps/roam-desktop` | [~] | One native `pkg/ui` window in Blood: workspace/session rail, transcript, composer, new session, stop, offline tests against a temporary Pi. No WebView or Node; single window, local Pi only, no packaging or updater. |
| `apps/roam-windows` (native desktop) | `apps/roam-desktop` | [~] | Same Blood app targets Windows through `pkg/ui`; built and exercised on macOS only so far. |

## Roam plugins and features

| Plugin / feature | Status | Blood implementation / gap |
| --- | --- | --- |
| `things`, `sessions`, `preferences`, `translations` | [~] | `roam-things`, `roam-sessions`, `roam-preferences`; translations catalog/UI not ported. |
| `mentions` | [~] | Party, workspace, skill, Markdown and file mentions with send-time permission checks (`roam-worker/mentions.blood`, `roam-transcript/mentions.blood`). Remaining: model mention types and UI completion. |
| `files` | [~] | Local listing, read, search, completion, paging and file mentions; signed `download`, `page`, `upload` and `attach` URLs over the loopback HTTP host with bearer/URL-token auth, byte ranges, attachment and sandboxed-page headers, temp-file/rename upload landing, random attachment names and single-use Read-only attach slots. Remaining: chunked upload bodies, transfer cancellation watches, live FileChanges notifications. |
| `terminals` | [~] | Blood pty/VT runtime, `Terminals` contract object and agent tools with keyed writes, waits and capture. Remaining: daemon-persisted programs, attach sockets, foreground job detection, machine Settings list. |
| `git` / `vcs` | [~] | `pi.vcs`: Blood `git` library backend for stack, changed files, patches, new-folder grouping and exact renames; `Vcs` object with comments store, admission and machine rules, drafts, reply/edit/resolve/remove, send to the main agent and review tools. Remaining: similarity rename detection, remote-machine repositories, Changes pane UI. |
| `harness`, `prompt`, `tools`, `context`, `search`, `subagents` | [~] | Tool switches, prompts, instructions/skills/templates, context search/read, FTS5 message search, subagent spawn/wait/answers. Remaining: full parity audit of every tool switch and UI part. |
| `markdown-documents`, `transcript`, `canvas`, `html-widgets` | [~] | Text merge/receipts, transcript views, board store/rendering, widget versions/state/frame relay. Remaining: full web/page UI components. |
| `agent-to-agent`, `providers`, `model-tools`, `docs` | [~] | Networks, messages, reply grants, model catalog/tools, documentation shelf. Remaining: provider sign-in/OAuth and UI. |
| `auth`, `sign-in`, `secrets`, `radius`, `public-address`, `ssh` | [~] | `pi.signin` ports sign-in rows with hashed `<id>.<secret>` tokens, idle expiry, touch throttling, revoke/named queries and path-bound URL tokens; local sign-in and loopback HTTP auth for file routes. `pi.secrets` core has authenticated AES-256-GCM values/sealed values, recovery keys and the file vault P4SK key custodian. Remaining: owner/device link providers and pages, sign-in contract objects, relayed identities, Secrets object/migration, Radius and SSH. |
| `backup`, `ports`, `shell-env`, `environments` | [~] | Local machine catalog and Work/Use rules; backup, ports, login shell env and remote machine connections remain. |
| `chrome`, `coding`, `home`, `layout`, `onboarding`, `runner`, `control`, `debug`, `host-bridge` | [~] | Server-side coding/session/control pieces and the owner-only `Onboarding` remote object with persisted track progress and live session reuse exist; full page UI, app frame, plugin management and desktop host bridge remain. |

## Cross-cutting requirements

- [x] Standalone runtime isolation check (`blood/scripts/standalone.py`) keeps the native programs independent of Node and OpenCode.
- [x] Offline provider fixtures; no paid API calls in tests.
- [x] Native Blood tests (`blood --frozen test --all-reaching`), lint and check on Linux, macOS and Windows via `.github/workflows/blood.yml`.
- [~] Authenticated transport, remote connectivity and file transfers: sign-in token authority, loopback HTTP host, signed download/page/upload/attach routes, and an authenticated `/chord` WebSocket link; remaining owner/device link pages, terminal attach socket, remote machines.
- [~] Native Roam desktop application: `apps/roam-desktop` covers the core local workflow in Blood; packaging, updater, remote Pis and the original shells' WebView bridge remain.
- [~] Complete installation and user documentation for every ported component.
