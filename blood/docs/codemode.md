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
