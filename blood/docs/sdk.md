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

## Tool scheduling and hooks

`Agent.dispatch(now, prepared?)` prepares the next pending call and returns an `Invocation` for the host to execute; call it until it returns `None`. In the default `tool_execution = "parallel"` mode, allowed calls can be inflight at the same time. Complete them by call id with `Agent.report_call(id, result, isError, now)`. `tool_execution_end` follows completion order; tool-result messages and `turn_end.toolResults` follow assistant source order after every call settles. A tool definition with `"executionMode": "sequential"`, or `tool_execution = "sequential"`, makes the batch sequential, one call at a time. Sequential result messages are emitted and enter `context.messages` on `message_end` as each call settles, so state consumers stay current; tool `before_tool` and `after_tool` hooks instead see a pre-batch context snapshot, created lazily on first hook use so hooks installed mid-batch still see pre-batch messages with the current system prompt and tools, without earlier same-batch results. Length-stop tool calls always produce sequential token-limit errors, skip hooks, and take precedence over user abort. Set `terminate: true` on every finalized result (from tool output or hooks) to end the run after the batch. `Agent.abort_turn` chooses parallel or sequential event ordering from the batch configuration even before the first `dispatch`, answers every running call with `Tool execution aborted` and every not-yet-started call with `Operation aborted`, without running hooks for skipped calls. `progress_call(id, partial)` emits updates only for running calls. Prequeued steering drains before the initial prompt request, one message at a time or all of them according to `all_steering`.

`next_tool(now, prepared?)` and `report(result, isError, now)` remain the single-call driver used by existing hosts; they run the same prepare, validation and hooks sequentially.

Hooks live on `agent.hooks` (`pi.agent.Hooks`) and are synchronous JSON callbacks:

- `prepare_arguments(name, arguments)` returns prepared arguments before schema validation; null keeps the raw arguments. The `prepared` argument of `dispatch` or `next_tool` takes precedence.
- `before_tool(input)` receives `{assistantMessage, toolCall, args, context, signal}` after validation. Return `{block: true, reason?, terminate?}` to block, `{args}` to replace execution arguments without revalidation, `{error}` for a hook failure, or null/empty to allow.
- `after_tool(input)` receives `{assistantMessage, toolCall, args, result, isError, context, signal}` after execution. `toolCall` is the raw call; prepared and validated arguments stay in `args`. Return a partial `{content?, details?, structuredContent?, isError?, usage?, terminate?}` (field-by-field replacement; replacing `content` without `structuredContent` drops structured content) or `{error}` for a hook failure.
- `missing_tool_error(toolCall)` returns the text for an unknown tool; empty uses `Tool <name> not found`.

`prepare_tool_call(tools, context, hooks, call, prepared?, aborted?, assistant?)` and `finish_tool_call(hooks, call, args, context, assistant, result, ToolCallState { is_error?, aborted? })` run the same prepare/before and after steps for nested tool calls without emitting events or adding messages. `Invocation.call` remains the raw call; prepared arguments are in `Invocation.args`. The host executes the tool between them. `ToolCallState.aborted` supplies the after hook's `signal.aborted` for standalone callers.

## Request and turn hooks

- `prepare_request` runs once immediately before each provider request, after pending messages are appended. Input: `{context, model, thinkingLevel}`; return `{context?, model?, thinkingLevel?}`. `Client.poll` calls it automatically; a host driving `Agent` directly calls `agent.prepare_request()` before opening a request.
- `prepare_next_turn` runs after `turn_end` when the run will continue, before the next `turn_start`. Input: `{message, toolResults, context, newMessages, model, thinkingLevel}`; return `{context?, messages?, model?, thinkingLevel?}`. Returned messages are emitted after `turn_start` and before queued steering or follow-up messages.
- `finish_turn` runs after tool-result messages and before `turn_end`. Input: `{message, toolResults, context, newMessages}`; return `{action: "end"}` to stop without polling queues or preparing another turn, `{action: "continue"}` to ensure one next request (satisfied by tool results, steering or follow-up when present), or null for normal scheduling. Error and aborted turns still call it but always end the run; queued messages stay queued. Retryable provider failures also deliver the failed assistant into context and call `finish_turn` before `turn_end`, then retry once without delivering that failed message again.

`context` in hook inputs is `{system, messages, tools}`. A replacement `context` may contain any of those fields; omitted fields keep their current value. A replacement `model` uses the `Model.describe` JSON shape. `thinkingLevel: "off"` clears thinking.
