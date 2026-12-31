# Performance

Two paired offline benchmarks compare the original bundled Pi (Node) with the native Blood
implementation. [`cli_latency.py`](../scripts/cli_latency.py) is the minimal startup and one-turn
pair. [`benchmarks.py`](../scripts/benchmarks.py) extends it with sustained turns, tools, TUI, RPC,
persistence, MCP, Roam, and per-sample memory and CPU measurements.

Both benchmarks run both sides against a fresh loopback OpenAI-compatible fixture server for every
sample, with a fresh temporary HOME, agent directory, working directory, TMPDIR and XDG directories.
The child environment uses a deterministic system-only `PATH` and explicit `PI_OFFLINE=1`, so
reference tools cannot download binaries and no inherited Pi settings, provider keys, proxy
variables or user configuration are read. The only credential is a disposable loopback key, and
every workload checks that it never appears in output, session files or logs.

## Reproduce

Start at the repository root with Python 3.9 or newer, Blood 0.0.26, and Node 26.15.1 or newer.
Node 26.15.1 is required by the original Pi Roam server (`apps/roam`); the reference coding-agent
CLI also runs on it. The [build instructions](../README.md#build-and-verify) describe the native
toolchain, including the pinned ConPTY files on Windows.

The model catalog must be the repository pin, not a floating download. Hydrate the reference from
the pinned file before building:

```sh
npm ci --ignore-scripts
python3 blood/scripts/catalog.py
node packages/ai/scripts/hydrate-model-catalog.ts blood/bin/pi-models.json
npm run build:offline
npm --prefix apps/roam run build   # needed for the Roam metrics
```

Both benchmark scripts verify the SHA-256 of `blood/bin/pi-models.json` against
`nix/model-catalog.json` before running, and validate that the reference
`packages/ai/src/providers/data` directory is byte-for-byte the hydration of that pinned catalog
using `verify_catalog.mjs` (in a temporary copy, without modifying the checkout). They fail with
instructions if the catalog is missing, mismatched, or the reference data is stale.
`--skip-catalog-check` exists only for synthetic smoke tests.

Build the Blood executables from `blood/` with the pinned toolchain. The full `scripts/check.py`
build already produces them; a targeted build for these benchmarks is:

```sh
blood pkg fetch
blood --frozen build pi.transport.main -o bin/pi-fetch
blood --frozen build pi.coding.main -o bin/pi
blood --frozen build pi.envd.main -o bin/pi-env
blood --frozen build pi.roamd.main -o bin/pi-roam
```

On Windows run `python3 scripts/conpty.py` and set `LIB` as described in the README before building
`pi-env`.

From the repository root, run the minimal pair and the extended suite:

```sh
python3 blood/scripts/cli_latency.py --runs 20 --warmup 3 --json default.json
python3 blood/scripts/cli_latency.py --runs 20 --warmup 3 --warm-cache --json warm.json
python3 blood/scripts/benchmarks.py --runs 10 --warmup 2 --json extended.json
python3 blood/scripts/benchmarks.py --metrics startup,turn,turns,tools,tui,rpc,persistence,mcp \
    --runs 5 --warmup 1 --json cli-only.json
python3 blood/scripts/benchmarks.py --metrics roam_paths,roam --runs 5 --warmup 1 --json roam.json
```

`benchmarks.py` defaults to `--metrics all`, which needs both Roam executables. Select a subset
with `--metrics` when Roam is not built. Override paths with `--reference`, `--blood`,
`--reference-roam`, `--blood-roam`, `--env-daemon` and `--node`. Other options are `--turns`
(default 6), `--rpc-commands` (default 40), `--timeout` (default 60 seconds per process),
`--warm-cache` (share a temporary `NODE_COMPILE_CACHE` across reference processes), `--catalog`
and `--json`. By default the reference is `node packages/coding-agent/dist/bundle/cli.js`, Blood
is `blood/bin/pi`, and `pi-env` is `blood/bin/pi-env`.

Every sample gets a fresh home, agent directory, working directory, temp directory and XDG
directories (and `LOCALAPPDATA`/`APPDATA` on Windows), plus a fresh loopback fixture server so a
late request from one sample cannot bleed into the next. The child `PATH` contains only system
directories needed for reference and fixture processes (`/usr/bin:/bin` on POSIX;
`System32`/`SystemRoot` on Windows), and `PI_OFFLINE=1` is set explicitly alongside every
`--offline` flag so reference tools skip downloads. The default leaves `NODE_COMPILE_CACHE` unset;
with `--warm-cache`, all reference processes share a temporary Node compile cache populated during
warmup. The first CLI in each pair alternates across measured rounds. Warmups run before measured
rounds and are verified too.

## Metrics

| Metric | Workload and verification |
| --- | --- |
| `startup` | `--version`; output must equal Pi 1.12.0, exit 0, send no provider request and leave no session file. |
| `turn` | `--offline --no-session --no-tools -p "Reply with exactly: ok"`; prints `ok\n`; one normalized provider request with the prompt, `echo` model, fixture key and no tools; no JSONL anywhere in the sample root. |
| `turns` | One RPC process with six sequential prompts (configurable) and a saved session; verifies exact RPC event order, normalized cumulative provider requests, parsed JSONL parent chain and user/assistant message order, and that no session file escapes the session directory. |
| `tools` | Three-turn print session with `read,write,ls`: the model writes a file, then reads and lists it, then answers; parses normalized provider conversations and verifies each tool result against its `tool_call_id` and tool name (write, read, list), exact arguments/results, the written bytes and the exact tool list. |
| `tui` | Regular-mode TUI in a real PTY through `pi-env`; waits for the version header, sends `ping`, waits for a unique reply, then `/quit`; verifies one provider request, exit 0, visible reply, parsed saved session and no key. |
| `rpc` | One RPC process handling 40 `get_state`, `get_messages`, `get_session_stats` and `get_available_models` round trips; validates each normalized reply, no provider request and no session file. |
| `persistence` | One process writes a named session and exits; a second process resumes it and answers; verifies both outputs, parsed JSONL parent chain and message order after each process, normalized requests and exact resumed transcript, and no stray session files. |
| `mcp` | A local stdio MCP server fixture configured in `mcp.json`; the model calls its direct `mcp__bench__echo` tool and then answers; verifies normalized requests, the tool declaration, tool-call association and `echo:mcp-bench` result, the fixture's exact `tools/call` log and no key. |
| `roam_paths` | `pi-roam paths --dir <temp> --json`; verifies exact normalized path values relative to the Roam directory (config/data/state, plugins, cache, log, sources, copies) and no extra keys. |
| `roam` | Starts the original foreground server and Blood `server --stdio --http` (this worktree's transport), waits for its HTTP listener, probes `GET /_pi-roam/signed-in` (must return 401 without a sign-in), then stops it; verifies no key in output and no session files. |

Each sample records wall time and, when the platform provides it, peak RSS of the process tree and
CPU time (user plus system). POSIX one-shot processes use `wait4` rusage, which includes the process
and the children it waited for; Linux reports `ru_maxrss` in KiB and macOS in bytes. Long-lived RPC,
TUI and Roam samples also sample the process tree with `ps` every 50 ms (TUI every 20 ms). Windows
uses `GetProcessMemoryInfo` and `GetProcessTimes` for the root process and Toolhelp32 snapshots for
long-lived process-tree sampling. The TUI's `pi-env` daemon is not included in the resource totals;
its PTY program tree is sampled only, so TUI RSS and CPU numbers are lower bounds that can miss a
brief peak. Persistence sums wall and CPU time of its two processes and keeps the larger peak RSS;
if either process's resource measurement is missing the composite sample is marked incomplete and
excluded from resource medians/ratios. Missing measurements are JSON `null`, never zero; ratios
with a missing or zero reference denominator are skipped and reported as `null`. On Windows
one-shot samples do not include short-lived helper processes, and sampling itself adds small
overhead to long-lived runs. Long-lived RPC, Roam and `pi-env` processes run in their own POSIX
session or Windows job object, and timeout/error cleanup kills the whole process group/tree.

`cli_latency.py` keeps its original two-workflow output shape and uses the same isolation, fixture
scoping and catalog checks. `benchmarks.py` writes a richer JSON with every sample, verified
signatures, conditions, load averages, per-metric summaries, measured/missing resource counts,
paired ratios and details such as per-turn and per-command latencies.

## Verification and failure checks

Each workload verifies the result it measured and aborts the run on any mismatch: wrong version or
output, unexpected provider path/model/credential, wrong request count, tools offered when
disabled, missing or wrong tool side effects, malformed JSONL or broken session parent chains,
out-of-order messages, missing/wrong tool-call associations, wrong RPC event order, missing TUI
output, missing MCP calls, wrong normalized Roam paths or HTTP status, unexpected JSONL session
files anywhere in a sample root, and credential leaks in any captured output, session file, log or
response. Provider conversations are normalized (system prompts ignored, string/list text and tool
arguments normalized) and compared with the expected sequence. After every metric, the verified
result signatures of reference and Blood are compared and a difference aborts the run. A timeout is
an error, not a sample.

[`bench_smoke_test.py`](../scripts/bench_smoke_test.py) checks the harness itself. Its default run
tests the catalog pin and hydration checks, process measurement, timeout process-tree cleanup,
process sampler, zero-denominator and missing-measurement handling, request/session/tool/path
negative cases, a synthetic paired startup/turn run, `cli_latency.py` success/failure regression
and the synthetic failure cases (wrong output, credential leak, missing provider request, wrong
version and an unknown metric). With `--real` it requires all 10 workloads and both Roam binaries,
runs one paired sample of every workload with full catalog checks, runs the real `cli_latency.py`
regression and verifies `pi-env` PTY process-tree cleanup:

```sh
python3 blood/scripts/bench_smoke_test.py
python3 blood/scripts/bench_smoke_test.py --real
```

## Measurements

The earlier two-workflow measurements below were taken from `fd9707aea0` (Pi 1.12.0) on macOS 27.0
arm64, Apple M5, 10 logical CPUs, Node v24.24.0, Python 3.9.6 and Blood 0.0.26 on 2026-12-30.
Each row covers 20 pairs after three warmups per CLI. Times are medians in milliseconds, with the
25th and 75th percentiles in parentheses. The last column is the median of the individual
Blood/reference time ratios.

| Node cache | Operation | Reference (ms) | Blood (ms) | Paired ratio |
| --- | --- | ---: | ---: | ---: |
| Default | Version | 2826.0 (2511.4–2955.6) | 9.0 (7.0–9.8) | 0.003 |
| Default | Turn | 2776.9 (2322.5–3340.6) | 22.7 (17.1–32.9) | 0.009 |
| Shared | Version | 1348.4 (1053.0–1564.3) | 14.6 (9.9–19.1) | 0.010 |
| Shared | Turn | 2537.2 (2196.3–2805.0) | 29.6 (26.2–50.7) | 0.014 |

The extended suite was run on 2026-12-31 from this checkout (Pi 1.12.0) on macOS 27.3.1 arm64,
Apple M5 Pro, 18 logical CPUs, Node v26.15.1, Python 3.9.6 and Blood 0.0.26, using the current
strict verification and isolation harness. Each row covers 3 paired runs after one warmup per side.
Load average was 39.9/65.0/66.2 at the start and 102.7/79.2/71.6 at the end: the machine was
extremely loaded, so these numbers are illustrative and not typical speedups. Times are medians in
milliseconds with p25–p75 in parentheses; RSS and CPU are medians of the per-sample process-tree
measurements; ratios are medians of paired Blood/reference ratios. TUI RSS and CPU are sampling-only
lower bounds (the `pi-env` daemon is excluded). The `roam` ratio is **provisional**: the original
server builds and loads its full plugin set at startup while the Blood Roam server in this worktree
still has a smaller plugin surface, so this row is not a like-for-like performance comparison until
the plugin sets are equivalent.

| Metric | Reference ms | Blood ms | Time ratio | Reference RSS / CPU | Blood RSS / CPU | RSS ratio | CPU ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| startup | 730.0 (658.9–841.8) | 20.7 (17.3–21.4) | 0.024 | 131.0 MiB / 195.3 ms | 2.5 MiB / 4.0 ms | 0.019 | 0.020 |
| turn | 763.7 (718.3–861.6) | 160.6 (101.0–175.9) | 0.167 | 143.6 MiB / 270.1 ms | 19.8 MiB / 8.4 ms | 0.138 | 0.031 |
| turns | 561.3 (473.7–650.3) | 286.9 (260.4–343.7) | 0.542 | 152.6 MiB / 335.9 ms | 20.0 MiB / 13.1 ms | 0.131 | 0.040 |
| tools | 747.5 (739.4–817.2) | 144.2 (120.5–207.4) | 0.193 | 151.0 MiB / 328.0 ms | 20.4 MiB / 11.2 ms | 0.135 | 0.033 |
| tui | 1726.3 (1307.4–2040.5) | 198.5 (159.5–807.2) | 0.223 | 159.5 MiB / 380.0 ms | 20.2 MiB / 10.0 ms | 0.126 | 0.026 |
| rpc | 292.1 (290.0–295.7) | 51.7 (49.4–52.8) | 0.177 | 141.4 MiB / 270.0 ms | 19.5 MiB / 10.5 ms | 0.138 | 0.039 |
| persistence | 3752.7 (2631.0–4191.9) | 603.9 (552.4–1593.8) | 0.400 | 144.2 MiB / 514.5 ms | 20.0 MiB / 20.5 ms | 0.138 | 0.037 |
| mcp | 3370.8 (2866.0–4812.0) | 2745.5 (2379.3–5216.5) | 1.163 | 146.0 MiB / 551.2 ms | 31.9 MiB / 275.7 ms | 0.218 | 0.502 |
| roam_paths | 557.1 (537.8–617.8) | 19.0 (16.7–20.6) | 0.033 | 126.2 MiB / 199.7 ms | 3.1 MiB / 2.7 ms | 0.024 | 0.013 |
| roam | 7623.5 (7381.6–13770.3) | 3052.5 (2868.9–7863.3) | 0.400 | 434.5 MiB / 2237.5 ms | 50.1 MiB / 98.0 ms | 0.115 | 0.045 |

In this small loaded sample Blood was faster in every workflow except MCP, where the Python stdio
MCP fixture's startup and process teardown dominated and the medians were noisy (smoke samples
varied by more than a factor of three). The `turns` sample is dominated by the RPC session loop
rather than process startup, and persistence and TUI were especially affected by load. The original
Roam server builds its plugins on startup and requires Node 26.15.1 or newer; its times include
that startup work. Repeat on an idle machine with more runs before estimating typical speedups or
comparing cache settings. The JSON output records every sample, verified signatures, conditions,
missing-measurement counts and load averages.

These benchmarks cover startup, turns, tools, TUI, RPC, persistence, MCP, Roam paths/server startup
and memory/CPU for those workflows. They do not establish performance for extensions, live
providers, remote networks, the browser or desktop apps, Linux or Windows; only macOS was measured
locally. The native implementation still differs from the original in some areas; see the
[parity checklist](parity.md).

## CI command

The existing workflow builds the Blood executables in `scripts/check.py` and sets up Node 22 for
the reference compatibility tests. The original Roam server requires Node 26.15.1 or newer, so the
benchmark job should select that Node version and build the reference bundle and Roam release
after the Blood build. From the repository root (after the Blood toolchain and `bin/` are ready):

```sh
npm ci --ignore-scripts
python3 blood/scripts/catalog.py
node packages/ai/scripts/hydrate-model-catalog.ts blood/bin/pi-models.json
npm run build:offline
npm --prefix apps/roam run build
python3 blood/scripts/bench_smoke_test.py --real
python3 blood/scripts/benchmarks.py --runs 3 --warmup 1 --json perf.json
```

For a workflow that keeps Node 22 for the rest of the job, add a separate `actions/setup-node`
step with `node-version: "26.15.1"` before the reference build and benchmark steps; `pi-env` and
the ConPTY files on Windows come from `scripts/check.py` as usual.
