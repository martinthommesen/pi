# Blood rewrite worktree snapshots

Active revision: `504a699c80170331cba38c3ca4ff4946a8d99fa1`. Each patch is independent. Some contain earlier copies of changes
already integrated. Review a patch against its own base before selecting changes for the active branch.
The index lists each base commit, restored Git tree, patch SHA-256, file count and status.

From a full clone of `blood-rewrite`, choose a task and its base from the table. For example:

```sh
archive=$(git rev-list -1 --diff-filter=A HEAD -- .blood-snapshots/index.json)
task=r6-web
base=ec1b43b9e406cf54c98de73925008bcc101ed8ae
git worktree add --detach "../pi-$task" "$base"
git show "$archive:.blood-snapshots/drafts.tar.xz" | tar -xOf - "$task.patch" | git -C "../pi-$task" apply --index -
git -C "../pi-$task" write-tree
```

Compare the last output with `tree` in `index.json`. These snapshots have been checked for
exact restoration. They have not all been tested together.

## Interrupted during development

Task | Base commit | Files
---|---|---:
r2-desktop | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 9
r3-codemode | `ece9cd1b10430fb58a29393af710ca5445c4ff9d` | 9
r4-chord | `433f68804a38795c84db44389968e0f898e81039` | 13
r4-roam-views | `433f68804a38795c84db44389968e0f898e81039` | 5
r5-remote | `3e6fac41e18a8bfd10c52e6af2753c01d8f613e7` | 11
r5-store | `3e6fac41e18a8bfd10c52e6af2753c01d8f613e7` | 9
r6-provider-kinds | `ec1b43b9e406cf54c98de73925008bcc101ed8ae` | 12

## Awaiting integration review

Task | Base commit | Files
---|---|---:
r2-auth | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 9
r2-tui | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 12
r3-agent | `ece9cd1b10430fb58a29393af710ca5445c4ff9d` | 8
r3-ext | `ece9cd1b10430fb58a29393af710ca5445c4ff9d` | 9
r3-mcp | `ece9cd1b10430fb58a29393af710ca5445c4ff9d` | 8
r3-ports | `ece9cd1b10430fb58a29393af710ca5445c4ff9d` | 11
r4-ai | `433f68804a38795c84db44389968e0f898e81039` | 14
r4-commands | `433f68804a38795c84db44389968e0f898e81039` | 17
r4-durable | `433f68804a38795c84db44389968e0f898e81039` | 12
r4-env | `433f68804a38795c84db44389968e0f898e81039` | 11
r6-composition | `ec1b43b9e406cf54c98de73925008bcc101ed8ae` | 4
r6-web | `ec1b43b9e406cf54c98de73925008bcc101ed8ae` | 6

## Integrated, overlapping or superseded drafts

Task | Base commit | Files
---|---|---:
channel | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 21
ci-http | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 6
ci-kept | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 5
cli-auth | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 7
codemode | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 7
commands-review | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 8
desktop | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 8
install | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 4
install-review | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 4
kept-review | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 6
mcp | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 34
perf | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 6
perf-review | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 5
pipes | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 4
pipes-review | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 14
providers | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 50
r2-commands | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 13
r2-config | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 5
r2-host | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 4
r2-provider | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 13
r2-signin | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 4
r2-telemetry | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 7
r2-transfer | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 3
r2-vault | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 2
r2-vcs | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 1
r2-web | `8d6d3468b9be72146f1eb0e90338c7279cae941a` | 7
r3-install | `ece9cd1b10430fb58a29393af710ca5445c4ff9d` | 8
r5-state | `3e6fac41e18a8bfd10c52e6af2753c01d8f613e7` | 8
roam-config | `cf9b102330af4de541b65855f66e2d4ecf581bb7` | 12
signin | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 15
supervise | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 16
telemetry | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 10
telemetry-review | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 9
transport | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 14
tui | `1e69fe5545b76e9ecd6aa34d20aed91f4c68c854` | 5
vault | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 27
web | `596ec0d5eac2037c8d0ef165ce626c43a0e9aa7b` | 14
