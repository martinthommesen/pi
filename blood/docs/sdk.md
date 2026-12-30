# Embedding Pi in Blood

For a durable session, create a host with `pi.harness.local(agent_dir, cwd)?`. This loads the catalog, credential descriptors and built-in extensions. The process resolves credentials when selecting a model. Pass the host and a storage session into `pi.harness.open`.

```blood
let host = pi.harness.local(agent_dir, cwd)?
let session = pi.durable.open("sqlite", path)?
let h = pi.harness.open(move session, move host, agent)?
defer pi.harness.Harness.close(move h)
let draft = pi.obj([("type", .Str("input")), ("content", .Str("Hello"))])
let submission = h.submit(1, draft)?
while h.busy() { h.poll()? }
```

The host owns one writer per session. Drive it from the application's event loop, polling again when timers become due. Call `h.handle` with the same JSON requests as the `pi-durable` executable. Use a watch to consume incremental changes to the conversation, tasks or documents. Read the program in `packages/durable-cli` for an example of the capabilities needed by a standalone application.

Clients in another process can start `pi --mode rpc` for the ordinary interactive coding session or `pi-durable` for the durable protocol. Each uses one JSON object per line. They have distinct command sets and session formats.
