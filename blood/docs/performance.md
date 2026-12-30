# CLI latency

[`cli_latency.py`](../scripts/cli_latency.py) times each Pi process from launch through
exit. It pairs the original bundled CLI with the Blood release executable. One test
runs `--version`; the other completes one streamed turn against a loopback provider.

## Reproduce

Start at the repository root with Node, Python 3 and Blood 0.0.26 on `PATH`.
Build the native programs following the [build instructions](../README.md#build-and-verify).
Then, from the repository root:

```sh
npm ci --ignore-scripts
npm run hydrate:model-data
npm run build:offline
python3 blood/scripts/cli_latency.py --runs 20 --warmup 3 --json default.json
python3 blood/scripts/cli_latency.py --runs 20 --warmup 3 --warm-cache --json warm.json
```

Hydrating the reference catalog requires network access. Skip that step if the
generated data is already present. The measurements use only `127.0.0.1`.
By default the benchmark runs `node packages/coding-agent/dist/bundle/cli.js`
and `blood/bin/pi` (`pi.exe` on Windows). Override with `--node`, `--reference`
and `--blood`. Each launch has a 30-second deadline, configurable with `--timeout`.

Every sample gets a fresh home, agent directory, working directory, temp directory
and XDG directories. The child environment excludes inherited Pi settings, provider
keys and proxy variables. The default leaves `NODE_COMPILE_CACHE` unset. With
`--warm-cache`, all reference processes share a temporary Node compile cache populated
during warmup. The first CLI in each pair alternates across measured rounds.

The script checks the reported Pi version and verifies that startup sends no
provider request. Each turn runs `--agent-dir <temp> --offline --no-session
--no-tools -p "Reply with exactly: ok"`. The fixture requires a single
`POST /v1/chat/completions` with the prompt, the `echo` model, the fixture's
disposable key and no tools. The CLI must print `ok` and a newline, exit
successfully, omit the key from its output and leave no JSONL session.

## Measurements

Both CLIs were built from `fd9707aea0` (Pi 1.12.0). These runs used macOS 27.0
arm64 on an Apple M5 with 10 logical CPUs, Node v24.24.0, Python 3.9.6 and
Blood 0.0.26 on 2026-12-30. Each row covers 20 pairs after three warmups per CLI.
Times are medians in milliseconds, with the 25th and 75th percentiles in parentheses.
The last column is the median of the individual Blood/reference time ratios.

| Node cache | Operation | Reference (ms) | Blood (ms) | Paired ratio |
| --- | --- | ---: | ---: | ---: |
| Default | Version | 2826.0 (2511.4–2955.6) | 9.0 (7.0–9.8) | 0.003 |
| Default | Turn | 2776.9 (2322.5–3340.6) | 22.7 (17.1–32.9) | 0.009 |
| Shared | Version | 1348.4 (1053.0–1564.3) | 14.6 (9.9–19.1) | 0.010 |
| Shared | Turn | 2537.2 (2196.3–2805.0) | 29.6 (26.2–50.7) | 0.014 |

Blood was faster in every measured pair. The machine was heavily loaded: one-minute
load average rose from 54.0 to 61.2 during the default run and 46.9 to 54.1 during
the shared-cache run. Scheduling and competing builds can affect the two programs
unequally. Repeat on an idle machine before estimating typical speedups or comparing
cache settings. The JSON output records every sample, the conditions and load averages.

These results cover two short CLI workflows. They do not establish performance
for sustained agent work, tools, TUI rendering, persistence, extensions, RPC, MCP,
Roam, Linux or Windows. The native CLI still implements a subset of the original
startup and extension behavior; see the [parity checklist](parity.md).
