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
