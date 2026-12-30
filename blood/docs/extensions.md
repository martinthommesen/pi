# Extending the Blood harness

Build a `pi.harness.Extension` into a Blood host. Call `host.registry.install(move extension)?` before moving the host into `pi.harness.open`. Installation checks for duplicate names. The agent configuration selects extensions, tools and sections. The host can also uninstall extensions while it runs.

Start with the working examples in the packaged examples directory.

- `task_tests.blood` shows a task definition, migration, signal, document write and child join. A task that sleeps must save enough state to continue after restart.
- `parks_tests.blood` suspends a tool for approval. The tool checks the answer before performing the effect.
- `hooks_tests.blood` extends the agent loop. To observe committed outcomes without changing a run, use an `on_run_end` observer or a `runEnds` watch.

The native host accepts compiled Blood callbacks. For a tool running in a separate process, configure an MCP server in Pi. The reference distribution's TypeScript module loader is unavailable in the native host.
