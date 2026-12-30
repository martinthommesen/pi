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

## Streaming through a model proxy

Use `pi.agent.Client.use_proxy` when the server holds the provider credentials. Pass a trusted base URL and its bearer token. The client posts the model, transcript and stream options to `/api/stream`. It sends the model and request headers you supply, so omit any private provider headers.

```blood
let client = pi.agent.Client.new()
defer pi.agent.Client.close(move client)
client.use_proxy(pi.agent.ProxyConfig { proxy_url: base, auth_token: token })
let agent = pi.agent.Agent.new(model)
agent.prompt([pi.ai.user(.Str("Hello"), pi.now())])?
while !agent.idle() && agent.phase != .Tools {
    client.poll(mut agent, pi.ai.Credentials {}, 1000000)
    for event in move agent.take_events() { handle(event) }
}
```

Here `handle` is the application’s event handler. At `.Tools`, use `next_tool` and `report` for each invocation and resume polling. Call `client.abort(mut agent)` to cancel. `client.clear_proxy()` restores direct provider selection for subsequent requests. To consume only the model stream, poll `pi.agent.stream_proxy` and drain `take_events` after each poll, including the final one. `close` releases the transport and returns the assembled message. The proxy reader limits individual event lines to 16 MiB and content indices to 0–65535.
