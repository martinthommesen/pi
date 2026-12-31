# Code mode in Pi for Blood

Enable `codemode` together with the tools a script should use. For example, `bin/pi --tools read,ls,find,codemode` allows a script to inspect the working tree. Each call starts a fresh PsychoScript VM. The worker runs the JavaScript function body from the model's `code` argument. Pi sends only enabled tools and validates each call in the parent.

```js
// @options: {"timeout_ms":5000,"max_output_tokens":1000}
const listing = await tools.ls({path: "."})
store("lastListing", listing)
text(listing)
```

Use `await api("ls", "read")` for signatures. `await searchTools(query)`, `await describeTool(name)` and `await describeNamespace(name)` help find deferred tools. Use `Promise.all` to join independent calls. The guest can emit results with `text(value)`, `image(value)` and a return value. Calls to `store(key, value)` stage JSON for later calls to `load(key)` in the session. Failed scripts discard staged data. A file already written or a command already run keeps its effects.

A script cannot call code mode recursively. The VM has no OS modules. Granting a shell tool still allows shell commands with the same privileges as Pi. Use a restricted working environment for untrusted inputs.

## Options and limits

The first line may be `// @options: {...}`. An options line anywhere else is an error, as is empty source or an options line without code after it. Besides the reference fields, Pi for Blood accepts the standalone PsychoScript limits:

- `max_output_tokens` (default 10000): output token budget; `0` is allowed.
- `timeout_ms`, `slice_ms`: positive integers up to 2147483647. `timeout_ms` is the parent deadline for the whole script, including tool calls.
- `max_array_length`: integer from 1 to 1073741824 (default 16777216).
- `max_source_bytes`: positive safe integer (default 4194304).
- `max_value_depth`: integer from 1 to 256; unset leaves the VM default.
- `max_heap_bytes`: positive safe integer (default 134217728).
- `max_output_bytes`: positive safe integer (default 16777216).
- `max_steps`: positive safe integer; unset leaves it unlimited.
- `max_objects`, `max_strings`: integers from 1 to 4294901759; unset leaves them unlimited.
- `max_result_bytes`: positive safe integer (default 16777216).

Per-script options override host defaults (`limits_of(options, defaults)`). `limits_from` reads either snake_case or camelCase JSON limit fields, and `limits_json` emits the worker payload, omitting zero/unset optional limits. `options(source, default_tokens)` parses and validates the options line; `source_grammar()` returns the grammar for constrained sampling.

## Declarations and discovery

Tool declarations render JSON Schema to TypeScript like the reference codemode package: `schema_to_type`, `render_tool_signature`, `render_tool_sample`, `render_declarations`, `resolve_schema_ref` and `describe_tool_output`. They handle local `$ref`s, recursive and remote references, draft-04 boolean exclusive bounds, property descriptions and constraint tags (`@integer`, `@minimum`, `@default`, ...), the 16,000 character input budget and long tag omission. `identifier` normalizes tool names, `comparable_name` compares names ignoring case and punctuation, `find_tool_named` and `pending_namespace_of` match deferred names.

Hosts may pass configured globals to `pi.codemode.start`. Names are identifiers or `namespace.member`, cannot shadow built-ins (`tools`, `ALL_TOOLS`, `console`, `text`, `image`, `exit`, `globalThis`, `store`, `load`) and cannot conflict with each other or a namespace. Top-level globals become callable functions; `namespace.member` entries become members of a frozen namespace object; `spread: true` passes all call arguments as an array. Globals cross the same JSON bridge as tools and are not recorded as tool calls.

## PsychoScript worker protocol

`pi-psychoscript` reads one JSON request from stdin, then replies to host calls line by line. A request is `{ code, timeout_ms?, limits?, globals? }`:

- `code` is the program; `timeout_ms` is a legacy override of `limits.timeout_ms`.
- `limits` is an object of the limits above in snake_case or camelCase. Non-integer or negative values fail with kind `InvalidLimit`; VM bounds are checked by PsychoScript.
- `globals` is `[{ name, spread? }]`; invalid, duplicate or conflicting names fail with kind `InvalidGlobal`. Globals are installed as lexical bindings and on `globalThis` inside an isolated wrapper, so scripts can call them as functions and may shadow them with local declarations.

Host calls are `{"call":{...}}` on stdout and expect one JSON reply line on stdin. A successful result is `{"ok":true,"value":...,"logs":[...]}`; a failure is `{"ok":false,"error":{"kind":...,"message":...},"logs":[...]}`. The worker inherits no environment, credentials, OS modules or dynamic imports.

## Models in PsychoScript

The CLI and the default Durable agent support the following asynchronous methods. An explicit Durable tool list must include each model method a script needs.

- `models.getModelsOfType(type, provider?)` lists catalog entries. The type is `"chat"`, `"classifier"` or `"image"`.
- `models.getAvailableOfType(type, provider?)` lists models with a configured credential source.
- `models.getModelOfType(type, provider, id)` returns one entry or `undefined`.
- `models.classify(model, context)` asks boolean, choice or score questions about a JSON state and optional images.
- `models.generateImages(model, {input}, {aspectRatio, size})` returns text and image blocks. Options are optional. Use `image(block)` to show each generated image.

```js
const [judge] = await models.getAvailableOfType("classifier")
if (!judge) return "No classifier configured"
const result = await models.classify(judge, {
  state: {message: "Please check this change."},
  questions: {
    review: {
      type: "bool", instructions: "Is this a request for review?",
      criteria: {true: "Requests feedback", false: "Provides an update"}
    }
  }
})
return result.stopReason === "stop" ? result.answers.review.probability : result.errorMessage
```

The host resolves the provider and ID against its own catalog. Scripts receive no model headers, credentials or endpoint configuration through this API. Up to four provider calls run concurrently per queue. Canceling the parent closes outstanding transports. A completed call can incur charges even if the script later fails.

Roam exposes the enabled operations through `await api("pi__model_tools__tools")`. Its model tool settings control access to classifiers and images. Generated images go under the session's uploads directory. Use the `images` array for file paths and `output` for inline blocks.
