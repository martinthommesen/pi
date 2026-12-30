# CLI latency benchmark

`scripts/cli_latency.py` is a reproducible, offline paired benchmark of the original Pi
CLI (Node) against the native Blood `pi` executable. It measures process startup and one
real, minimal agent turn against the same loopback OpenAI-compatible fixture.

No user configuration or credentials are read. Every sample gets a fresh temporary
`HOME`, `--agent-dir`, working directory, `TMPDIR`, XDG directories, and (for the
reference) `NODE_COMPILE_CACHE`. The child environment is built from an allowlist, so
inherited `PI_*`, provider keys, and proxy variables are not passed. The only network
traffic is to `127.0.0.1` on the fixture server.

## Build

From the repository root, with Blood 0.0.26 on `PATH` (for example
`export PATH="$HOME/.blood/bin:$PATH"`):

```sh
cd blood
blood pkg fetch
blood --frozen check
blood --frozen lint
python3 scripts/check.py
```

`scripts/check.py` builds `blood/bin/pi` and its sibling `pi-models.json`, `pi-fetch`,
and `pi-psychoscript`, and runs the offline black-box checks.

Build the reference CLI in the same worktree:

```sh
npm ci --ignore-scripts
npm run hydrate:model-data   # network needed only for this build step; or reuse generated data
npm run build:offline
```

The reference CLI is `packages/coding-agent/dist/bundle/cli.js`, invoked as
`node packages/coding-agent/dist/bundle/cli.js` (the package's published `pi` bin).
The Blood executable is `blood/bin/pi`.

## Run

```sh
python3 blood/scripts/cli_latency.py \
  --reference packages/coding-agent/dist/bundle/cli.js \
  --blood blood/bin/pi \
  --runs 20 --warmup 3 \
  --json /tmp/cli-latency.json
```

Options: `--runs N` measured paired runs per side (default 20), `--warmup N` unmeasured
warmups per side (default 3), `--timeout SECONDS` per CLI process (default 30), `--node
PATH` for a `.js` reference, and `--json FILE` for the full result (conditions, statistics,
paired ratios, and every raw sample).

Each round alternates which side runs first. The fixture serves one streamed
`openai-completions` response (`model: "echo"`, answer `ok`, 14/7 tokens) over loopback
SSE. Both sides must pass these checks on every sample:

- `--version` prints `1.12.0` and exits 0; startup makes no provider request.
- The turn is `--agent-dir <temp> --offline --no-session --no-tools -p "Reply with exactly: ok"`.
- stdout is exactly `ok\n`; exit status is 0; the disposable loopback key appears in no
  output.
- The fixture receives exactly one `POST /v1/chat/completions`, with model `echo`, no
  tools, the prompt in `messages`, and `Authorization: Bearer <disposable-key>`.
- `--no-session` leaves no `*.jsonl` session file in the temporary agent directory.

## Measured result

Measured 2026-12-30T11:58:35+0100 on macOS 27.0 arm64, Apple M5 (10 logical CPUs),
Node v24.24.0, Python 3.9.6, Pi 1.12.0, Blood 0.0.26 (binary reports Pi 1.12.0).
20 paired runs per metric, 3 warmups per side, alternating order. Load average was
48.28/50.87/39.68 at start and 39.54/48.62/39.32 at end (the host was shared).

Times are milliseconds, full process lifetime from spawn to exit. Reference uses a
fresh Node compile cache per sample, so this is a clean-environment measurement, not
a warmed compile-cache measurement.

| metric | side | median | min | max | p25 | p75 | stdev |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| startup (`--version`) | reference | 733.082 | 242.763 | 1342.458 | 454.340 | 989.207 | 305.818 |
| startup (`--version`) | blood | 5.182 | 3.514 | 16.948 | 4.458 | 6.471 | 2.981 |
| turn (`-p`, one answer) | reference | 440.735 | 301.890 | 1262.556 | 369.641 | 683.874 | 273.151 |
| turn (`-p`, one answer) | blood | 16.243 | 12.327 | 47.532 | 14.512 | 20.585 | 7.694 |

Paired per-round ratio `blood / reference`:

| metric | median ratio | min ratio | max ratio |
| --- | ---: | ---: | ---: |
| startup | 0.0084 | 0.0036 | 0.0232 |
| turn | 0.0351 | 0.0174 | 0.1156 |

Raw samples (ms), in run order:

```text
startup reference: 459.131 242.763 364.763 302.884 701.638 756.443 1025.595 779.696 454.912 709.722 593.713 359.019 452.624 964.389 1029.043 1002.936 878.339 1342.458 993.299 987.844
startup blood:     5.218 5.631 4.960 3.865 5.146 4.516 6.037 6.816 4.900 6.255 4.213 3.514 6.495 16.948 8.352 4.660 6.463 9.401 4.286 3.524
turn reference:    1262.556 953.829 1040.318 723.698 666.340 670.599 441.003 371.708 340.702 363.439 440.466 394.878 336.914 309.356 301.890 377.881 411.253 510.383 498.845 823.371
turn blood:        21.976 18.678 19.087 20.520 20.782 15.771 17.144 15.007 14.571 12.327 25.669 14.335 21.184 12.731 15.193 14.310 47.532 16.716 12.963 14.816
```

## Limitations

- This measures only `--version` startup and one no-tools print-mode turn. It does not
  cover TUI, RPC, tool execution, session persistence, compaction, extensions, MCP, or
  Roam.
- The reference runs on Node and pays Node startup and bundle compilation; Blood is a
  native binary. The reference's Node compile cache is deliberately fresh for each
  sample. A warmed compile cache would reduce reference startup and turn times.
- The host was shared and heavily loaded during this run; the reference spread and
  paired ratios reflect that. Compare medians from runs taken under similar load, and
  use `--json` to retain raw samples and load averages.
- `npm run hydrate:model-data` is a build-time network step for the reference checkout;
  the benchmark itself contacts only the loopback fixture.
