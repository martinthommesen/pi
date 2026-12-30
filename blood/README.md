# Pi in Blood

This directory builds Pi from Blood source. The original checkout alongside it provides compatibility tests and a reference for the remaining ports. The native programs do not load Pi's TypeScript, QuickJS, or OpenCode.

## Build and verify

Use Blood 0.0.26 with Clang, Python 3 and curl for build downloads. The TLS test creates a disposable local certificate with OpenSSL. On Windows, start in an x64 Visual Studio Developer Shell with LLVM installed. Run `python3 scripts/conpty.py` and `$env:LIB = "$PWD\bin;$env:LIB"` in PowerShell before a standalone daemon build. The [Blood workflow](../.github/workflows/blood.yml) records the exact compiler archives and toolchain setup for the three supported runners.

From this directory, run the following commands.

```sh
blood pkg fetch
blood --frozen check
blood --frozen lint
blood --frozen test --all-reaching --timeout 120
python3 scripts/check.py
```

The last step builds release executables in `bin/` and runs offline conversations against a loopback HTTP server. Downloads during the build are pinned by digest. Keep `pi`, `pi-models.json`, `pi-fetch`, `pi-psychoscript`, `bgrep`, and `bfd` together. The environment daemon is `pi-env` and also uses its sibling `pi-fetch`. The GitHub workflow also installs the existing monorepo's locked Node dependencies and runs `python3 scripts/compat.py` to check the native binaries against the reference client's expectations.

[The standalone check](scripts/standalone.py) copies the Blood binaries and data into a temporary directory. It runs the CLI against an offline provider, exercises PsychoScript with bfd and bgrep, and starts the Roam server with only staged programs on PATH. It also verifies the upstream package origins in both Blood lockfiles. Run it after the build with `python3 scripts/standalone.py`.

## Use

`bin/pi` opens the interactive agent when input and output are terminals. Use `--tui-mode regular` to keep the UI in the current terminal buffer. The default is fullscreen. Type `/` for commands, `@` to complete file names, or `/hotkeys` for your bindings. Run a shell command with `!`. A command starting with `!!` still produces a session record, but Pi omits it from model requests.

```sh
bin/pi --list-models --all
bin/pi --help
bin/pi --no-session --no-tools -p "Explain what an append-only log is"
bin/pi --tools read,find,grep,ls --mode json "Find the application entry point"
bin/pi --tools read,find,codemode -p "Count files by extension using a script"
bin/pi --continue -p "Summarize the result"
bin/pi --mode rpc
```

Use a configured provider or a local service described by `models.json`. The default agent directory is `~/.pi/agent`. Use `--agent-dir <directory>` for isolated configuration and session storage. Tool calls run with your user permissions. The default tools include shell execution and file changes. Use `--no-tools` or an explicit allowlist to limit them.

## Roam

`bin/pi-roam paths --pi default --json` shows the server directories. Pass `--dir PATH` for an isolated instance. The Blood server keeps its own Chord database in `blood/store.sqlite` under the data directory.

Start `bin/pi-roam server --stdio --dir PATH` from a trusted local client. The client has the local owner's permissions. Each packet contains a four-byte big-endian length and a binary Chord frame. The [interoperability test](test/roam.test.ts) opens Roam's `MyPreferences` object, observes changes, and checks that they survive a restart. [Native preferences](packages/roam-preferences) are scoped to each person and validated against the registered schema and version.

The [server](packages/roam/server.blood) hosts workspaces, people and groups, sharing, personal marks and settings. A new project comes with session defaults. A new session inherits the project's folder and gets an agent with its own role. The [role tests](packages/roam-things/roles_tests.blood) cover inheritance, overrides and private places. A permission change can revoke an open view and cancel a queued call before it writes. The transport remains local. A process embedding the server should authenticate each client before assigning its identity.

A [link](packages/roam-things/invites.blood) grants access to a workspace or one item there. Treat the database and link URL as private. Roam stores the secret so an administrator can copy an open link again. A trusted sign-in host can call `World.redeem` and finish a one-use registration with `World.spend`. The local server does not publish a sign-in page.

[Requests](packages/roam-things/request_raise.blood) record who can respond and recheck their access when they answer. The server supports questions, requests to make a specific kind of item, and worker requests for an administrator role. The [inbox test](packages/roam-things/request_tests.blood) covers a lost role, a retried request, expiry and atomic document creation.

[Session settings](packages/roam-agents) track model and folder choices, subagent registration and recent folders. The store keeps a worker's reported progress separate from these choices. A replacement worker must send a complete report. A session's presence count follows the people holding it and drops a person when their last tab closes or access ends. The [session tests](packages/roam/session_tests.blood) check these holds and the boundary between server and worker addresses.

[Files](packages/roam-files) lists the local device and browses folders in pages of 200 entries. A person with Read can browse the session’s current folders and uploads. Moving the session changes which paths they can open. Use allows access across the device and folder creation. The server previews UTF-8 text up to 1 MiB. Larger files and binary data return a download hint. File mentions (`pi.files.file`) are checked and expanded as the session’s agents at send time: text within the mention budget, folder entries, or one image block; Work withheld makes the mention unavailable without reading it.

[Sign-in tokens](packages/signin) keep each device or browser sign-in in the store with only the SHA-256 hash of its secret; a token is `<signIn>.<secret>`, checked in constant time, touched at most once a minute and ended after 400 days unused. Path-bound URL tokens last once for 60 s, or an hour or a day for media ranges. Starting `pi-roam server --stdio --http [--port N]` also opens a loopback HTTP host and gives the trusted stdio owner a local sign-in; the host authenticates URL tokens, `Authorization: Bearer` and the `pi.token.` WebSocket subprotocol. `Files.download` and `Files.page` mint signed addresses served by `GET /x/pi.files/download/...` and `/page/...` with attachment or sandboxed-inline headers, MIME types by name, byte ranges with 206/416 answers, and the same Files access checks as reads. Uploads, attachments and their slots still need the next transfer slice; without `--http` the stdio server has no signed-in principal and transfer addresses are refused.

[Terminals](packages/terminals) run local shells with Blood's pty and VT libraries. The original `pi.terminals.terminals` and `pi.terminals.terminal-tools` contracts keep their v1 fingerprints; `Terminals` opens, lists, resizes, renames, themes and closes a session's windows under the machine rule, and the session's own worker gets the `pi__terminals__tools` open, send, read, capture, list and close tools with keyed writes, waits and 16K plain-output reads. Programs live in the server process, so they end with it; attach links need a signed-in host and are refused over stdio.

[Version control](packages/vcs) reads a session's repository with Blood's Git libraries. The `pi.vcs.review` contract keeps its v1 fingerprint: `Vcs` answers the branch stack since the default branch, changed files with line counts and new-folder grouping, and unified patches; review comments live in the server store as people's drafts or agents' open threads with quote and range validation, reply threading, author-only edit and remove, and resolve that leaves drafts alone. A person can send their drafts to the session's main agent as one escaped `review-comments` input when they hold Send. The session's worker gets `pi__vcs__tools__comments`, `comment`, `reply` and `resolve`, placed where its conversation works. Rename detection covers exact blob matches; remote-machine repositories and the Changes pane UI remain.

[Session workers](packages/roam-worker) run Pi's Blood harness. They keep separate SQLite databases under `PATH/blood/sessions` and use `PATH/blood/scratch` for scratch folders. The server reads `settings.json`, `models.json` and `auth.json` from `PATH/agent` when started with `--dir PATH`. Use `--agent-dir DIR` to select a different trusted configuration. Sending a message can contact the configured provider and run tools in the session's folder. The [end-to-end test](test/roam.test.ts) uses a loopback provider to check a PsychoScript file read, cancellation, model discovery, naming and queued message recovery.

[Model tools](docs/codemode.md#models-in-psychoscript) list, classify and generate images using configured providers. Roam applies the session's tool switches and writes generated files under `PATH/blood/uploads/<session>` on the local machine. The CLI and Durable support the corresponding PsychoScript `models` methods. The [native provider tests](packages/ai/typed_tests.blood) cover Pi's image and decision protocols, both OpenRouter image endpoints, OpenAI Decisions, System One and Cloudflare Workers AI.

[Roam's manual](packages/roam-manual) reads staged Markdown in `bin/pi-docs/roam`. Use `pi__docs__tools__list` and `pi__docs__tools__read` in PsychoScript. Start with `pi:blood` for this build. The 14 original Roam guides and built-in plugin READMEs are reference material. The listing marks plugins with native handlers as loaded. It leaves out the reference distribution's Node source paths. The [reader](packages/roam-manual/source.blood) uses Anomaly's Markdown source ranges to return original text by section, with paged outlines and lossless 30,000-unit parts. Local paths require Work on This device.

[Prompt files](packages/roam-worker/prompt.blood) use the same [Markdown parser](packages/resources) as the CLI. Roam reads instructions from the workspace hierarchy and enabled AGENTS files. Put project templates in `.pi/prompts` and skills in `.pi/skills` or `.agents/skills`. A project skill takes precedence over the same name in `~/.config/pi/skills`. A skill with `disable-model-invocation: true` is available by mention. Templates keep typed mentions when they move arguments and place unused arguments at the end.

[Cross-session messages](packages/roam-worker/network.blood) use the nearest enabled agent network. A private session defaults to replies only. Each message started with another session grants it one reply, even across a restart. The receiving session’s administrator can also start a conversation across a network boundary. Main agents can read answers and stop a session only while they have permission to start with it.

[Message search](packages/search) uses Blood SQLite’s FTS5 index in `PATH/blood/search.sqlite`. Keep that file private along with the other databases. The index contains original user and assistant text. The server checks current read access and resolves current names on every query. The agent’s history tools operate in the calling conversation. They can recover earlier words across a compaction or a direct `handoff` without quoting tool arguments, results or internal reasoning.

The [document store](packages/roam-texts) merges edits by character ID. It saves the text, edit history, and per-author receipts together. The live cursor stream is ephemeral. The [client test](test/roam.test.ts) also drives two of Pi's original text clients through concurrent edits, retries and a server restart.

[Boards](packages/roam-things/board.blood) keep stacking order, authorship, up to 1,000 erased items and a shared text log per label. Use the six `pi__canvas__board__*` tools in PsychoScript to make, view, read, draw, change and erase. [Rendering](packages/roam-canvas) uses Pi’s stroke font and Anomaly’s Blood SVG and PNG libraries. A view can return both an image and a page of item descriptions. A live cursor or sketch is visible only at the workspace it came from.

[HTML widgets](packages/roam-things/widgets.blood) keep immutable source versions and a shared JSON state across versions. The `pi__html_widgets__widget__*` tools can edit source, inspect errors, apply Chord state changes, list live frames and ask a frame to run code. [Frame requests](packages/roam-worker/frames.blood) go to an active client that has reported the frame. The server never evaluates the HTML or frame scripts. The trusted stdio connection has no browser sign-in and cannot issue a frame URL. The client test supplies a frame responder and covers replies, expiry, closing and reopening. Only a person with Send can forward a widget choice or a board region to the session where the item lives.

The [wire declarations](packages/roam-things/shapes.blood), [plugin declarations](packages/roam-things/kind_shapes.blood), and [table schemas](packages/roam-things/tables.blood) capture data from Pi’s v1 contracts. Blood checks their fingerprints at test time. A matching fingerprint checks the shape of a contract. The [client test](test/roam.test.ts) separately checks the order of subscriptions and replies for workspace and session creation, rename, archive, and restore.

## Durable sessions

Use `bin/pi-durable` to drive a session from a trusted local client over JSON lines. It keeps the session in memory unless you pass `--sqlite FILE` or `--jsonl DIR`. Use `--read-only` for inspection. Opening a writable session resumes pending work, including tool calls. Only open trusted session files this way. Pass `--mcp` for user servers and add `--approve` for project servers.

```sh
bin/pi-durable --sqlite session.db --model provider/model --tools read,ls,codemode
```

Replace `provider/model` with a configured model. The startup flags initialize a new root. Use `configure` to change an existing one. Each reply carries the command's `id` and either a `value` or an `error` with a `code`. Send the first two requests, wait for the second reply, then inspect the transcript.

```jsonl
{"id":1,"method":"submit","draft":{"type":"input","requestId":"first","content":"List the files in this directory."}}
{"id":2,"method":"waitForIdle"}
{"id":3,"method":"view"}
```

`requestId` identifies one submission in a conversation. Retrying it returns the existing record. Set `conversationId` to address a fork. The default is 1. While a turn runs, use `watch` and `next` for progress or `abort` to cancel it. The [control API](packages/harness/control.blood) lists the operations. EOF drains active work. `close` releases the host immediately and leaves unfinished checkpoints for the next open.

## Evaluations

Use `bin/pi-evals plan --cases evals/docs.json --provider fixture --model echo` to inspect the planned pairs offline. Each case runs once per variant per repetition, alternating the first variant. Use `--runs-per-variant N` for repeats and `-t REGEX` to select names. `observe --task FILE --report FILE` extracts an observation from a Vitest report. `report --expected FILE --observations FILE --json` computes paired scores and operational totals. A missing, duplicate or failed run blocks the affected pair.

`bin/pi-evals smoke --provider NAME --model ID` and `bin/pi-evals run --cases evals/docs.json --provider NAME --model ID` contact the configured provider and can incur charges. The smoke test has no tools. The paired run requires Linux Docker images. Build them on Linux with `python3 scripts/eval_images.py` after the release build. A worker receives the selected model's credentials on stdin. Use only trusted images and disposable credentials. The runner resolves local tags to image IDs before starting. Pass `--without-docs-image` and `--with-docs-image` to select other locally built images.

Workers use a fresh home, a writable temporary workspace and the read, write, edit, grep, find and ls tools. The host evaluates the results and saves the protocol, observations, reports and session files under `.eval/` or a new `--artifact-dir`. Treat the transcripts as private. The [offline Docker test](scripts/eval_docker_test.py) runs every [documentation case](evals/docs.json) with a local model fixture on an isolated network. Other platforms run the offline smoke, planning and reporting checks.

## Native components

- `pi.remote` joins a host and a Chord client on one [connection](packages/chord-remote/endpoint.blood). The application authenticates a peer and assigns its role before attaching it. Only a parent can forward another caller. A client can [share subscriptions](packages/chord-remote/client_tests.blood), watch individual fields and keep its last values while reconnecting. Calls fail on disconnect and are never replayed. `Packets` adds a four-byte big-endian length for pipes. WebSockets carry the Chord frames directly.

- `pi.host` runs Chord objects from [Blood providers](packages/chord-host/api.blood). Load a host, take references, and drain work in an event loop. Complete each activation with `opened` or `fail_object` and each call with `complete`. Check `active` and `running` before applying delayed effects. The driver owns native handles and must handle cancellation and close requests. Pass monotonic milliseconds to `tick` for retries, deadlines and lingering instances. The [host tests](packages/chord-host/host_tests.blood) show caller isolation, permissions and revocation. [Reload](packages/chord-host/reload.blood) uses explicit plugin revisions and dependencies. Calls that arrive during a drain receive an unavailable error.

- `pi.jobs` stages starts, key deduplication, follow-on jobs and ordinary store mutations in one transaction. The owner [reserves](packages/chord-jobs/start.blood) a run before executing its handler, then settles the outcome before cleanup. [Recovery tests](packages/chord-jobs/recovery_tests.blood) exercise crash limits and cleanup retries. The application drives pending work and deadlines. Run handlers must account for possible re-execution after a crash.
- `pi.store` reads and writes Chord schema 4 with Blood's SQLite engine. `bin/pi-chord export FILE` opens the database read-only and writes a JSONL archive to stdout. `bin/pi-chord import FILE` reads one from stdin into an empty database. The [compatibility tests](test/chord-store.test.ts) use the original Chord fixture and open the copy from Pi. The [native API](packages/chord-store/commit.blood) commits table edits and versioned documents together. Its [query API](packages/chord-store/query.blood) uses bound values and portable cursors. Use one writer and a backup of important data. Export and import currently hold a whole archive in memory.
- Store [watches](packages/chord-store/live.blood) publish after commit. A [cache](packages/chord-store/cache.blood) supports equality and slash-prefix lookups and ordered results. [Migrations](packages/chord-store/migration.blood) apply atomically and can resume unstamped rows in an imported table. A [series](packages/chord-store/series.blood) groups several commits. For an offline replica, `Store.replay` accepts a contiguous outbox page and rolls it back on divergence. The reference test compares Pi’s archive to one rebuilt from its outbox.
- `pi.state` supplies the [live graph](packages/chord-state/graph.blood) and typed [plugin registries](packages/chord-state/registry.blood). Watches start at a fixed snapshot, fold pending changes and release upstream demand when the last reader leaves. Native registry entries carry Blood values and use explicit revisions. Shared JSON projections use a stable application key and compare row contents.
- `pi.output` bounds [process streams](packages/chord-output/stream.blood) by lines and UTF-8 bytes. It counts omitted output before sanitizing the retained text with Blood’s ANSI scanner. The progress clock limits both update frequency and byte rate.
- `pi.contract` checks parameter and argument schemas, assigns stable identities and computes contract fingerprints. The [contract tests](test/contracts.test.ts) compare local and remote shapes and project permissions across four versions. Use `bin/pi-chord contract` with a JSON declaration on stdin to inspect one binding. For example, `{"name":"notes","kind":"remote","definition":{"version":1,"params":{},"state":{"title":{"type":"string"}},"methods":{"clear":{}},"ticks":{"write":{"gives":["clear"]}}},"granted":["write"]}`. The [history API](packages/chord-contract/history.blood) applies edits atomically. Providers can [adapt](packages/chord-contract/accepts.blood) older versions directly to the current one.
- `pi.link` speaks Chord protocol 6. `bin/pi-chord decode` reads one binary frame on stdin and writes its text tuple. `encode` does the reverse. Byte segments follow the tuple after a newline. The [interchange tests](test/chord-link.test.ts) check all message kinds with Pi’s two reference codecs. The channel performs the handshake, queues outbound messages, tracks heartbeats and fences, and leaves part decoding to each owner.
- `pi.delta` encodes path deltas for Chord and document history. `pi.storage` provides Durable's record indexes and commit semantics. `pi.backend` supports memory, JSONL and SQLite, using Blood's [bsqlite](https://github.com/anomalyco/blood/tree/v0.0.26/pkg/bsqlite). The SQLite backend loads existing records into memory on open. Use a single writer per store.
- `pi.durable` owns session transactions, versioned documents, forks, transcript views and model context. Tasks can checkpoint, join children, sleep on a signal, recover after restart, and drain owned work on cancellation. The [session tests](packages/durable/session_tests.blood) and [inbox tests](packages/durable/inbox_tests.blood) show how to embed the library. Each session has one writer. The caller drives reservations and polls watches. A commit persists synchronously before its changes become visible.
- `pi.harness` runs model, tool and compaction tasks over a Durable session. A host supplies model access, extensions, tool settings and optional MCP connections. The [stdio host](packages/durable-cli/main.blood) shows how to open and drive it. The [process tests](scripts/durable_test.py) cover interruption, recovery and nested PsychoScript calls. The [interoperability tests](test/harness.test.ts) check conversation state in both directions.
- Install Blood extensions through `host.registry.install`. The [task example](packages/harness/task_tests.blood) migrates a checkpoint, waits for a signal and joins a child. The [approval example](packages/harness/parks_tests.blood) suspends a tool before its first effect and resumes from a later checkpoint. [Run hooks](packages/harness/hooks_tests.blood) can ask for more work after an answer. To observe committed run ends in a client, send `{"method":"watch","subject":"runEnds"}` and use `next` with the returned `watchId`. These events live only for the subscription.
- `bin/pi-store` runs the storage protocol over standard input and output. Send one JSON request per line, for example `{"method":"open","args":["sqlite","session.db"]}` then `{"method":"mintId"}`. The test client in [storage.test.ts](test/storage.test.ts) runs the same storage conformance suite as Pi, including file interchange with the original backends.
- `pi.tui` uses Blood's terminal, text editor, fuzzy matching, and Markdown libraries. The terminal and RPC use the same Pi session engine. Interactive tests open Pi through the new daemon and check resizing, input, streamed output, saved sessions and terminal restoration.
- `pi-env` serves interactive terminals with Blood's [pty package](https://github.com/anomalyco/blood/tree/v0.0.26/pkg/pty). Its Unix backend uses the package's C shim for OS calls. Windows uses Microsoft's [ConPTY](https://www.nuget.org/packages/Microsoft.Windows.Console.ConPTY/1.25.261109001) host. Keep `conpty.dll` and `OpenConsole.exe` beside `pi-env.exe` so the host can preserve terminal output, including hyperlinks. Terminal lifetime currently follows the connection.
- `pi.ai` and `pi.agent` implement model selection, requests, streaming, tool validation, retries and the turn loop. Provider tests use fixtures and local services. Live service and subscription compatibility remain unverified.
- `pi.evals` handles discovery, paired evaluation plans, session transcripts, observations and reports. The [comparison tests](test/evals.test.ts) check results against the reference runner.
- `pi.coding` handles print and JSONL output, attachments, project configuration, and version 3 session files. RPC reads one JSON command per line. Try `{"id":"example","type":"get_state"}`. Responses carry the command ID alongside streamed agent events. The client can interrupt a model or shell, manage queued messages, select models, navigate sessions and export transcripts.
- Ordered system prompt sections are shared with the durable host. Keep the optional `pi-docs` directory next to the executable for in-agent help. It contains native [SDK](docs/sdk.md), [extension](docs/extensions.md) and [PsychoScript](docs/codemode.md) guides, plus labeled reference pages for the original distribution.
- The session engine supports manual and threshold compaction, one overflow recovery attempt, and replay of edits and earlier checkpoints. Markdown templates in `prompts/` and skills in `skills/` use Blood's YAML parser. Project resources load after trust approval. Use `--skill` or `--prompt-template` for explicit paths.
- `pi.tools` uses Blood's image and diff packages. Anomaly's [bgrep and bfd](https://github.com/anomalyco/blood/tree/dev/apps) perform searches. Their pinned release versions and platform digests are in `scripts/search_tools.py`.
- `pi.mcp` builds on Anomaly's [MCP client, process and HTTP packages](https://github.com/anomalyco/blood/tree/d756d1afc8266f7dff45b181e0755d8975e9dc2c/pkg/mcp). Use `bin/pi mcp --help` and `bin/pi mcp list` to configure and check local or remote servers. Project servers require trust. The terminal's `/mcp` reports status. Direct tools, deferred discovery through `tool_search`, PsychoScript calls, resource lists and reads use the same connections. Use `--no-mcp` to skip servers for a run.
- `pi.codemode` runs guest JavaScript in the [Blood implementation of PsychoScript](https://github.com/anomalyco/psychoscript/tree/aebf7d674d4c1467d543d125d1b00e3827797ac8/blood). The separate worker has no OS modules installed. The parent validates nested tool calls against the selected tools. Successful scripts can save JSON values in the session. Script failure discards pending store changes. Previously completed tool actions still take effect.
- `pi.env`, `pi.http`, `pi.schema`, and `pi.telemetry` provide the environment protocol, streaming transport, schema validation and telemetry.
- `pi.transport` builds `pi-fetch`, a Blood worker for HTTP and HTTPS. Blocking DNS and TLS operations run in the worker so Pi can cancel them. Loopback HTTP uses a direct socket. Proxies use the machine's `http_proxy`, `https_proxy` and `no_proxy` settings.

**Development use only.** Anomaly describes its [Blood TLS implementation](https://github.com/anomalyco/blood/tree/v0.0.26/pkg/http/tls) as early pre-alpha and unaudited. It requires TLS 1.3. Keep testing with local fixtures and disposable credentials.

This is a development branch. Full interactive, RPC, extension, library and Roam parity is still in progress.
