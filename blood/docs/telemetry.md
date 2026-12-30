# Telemetry in Blood

`blood/packages/telemetry` ports Pi's `@earendil-works/pi-telemetry` package for the Blood 0.0.26 workspace. It keeps the same observable contracts: explicit contexts and carriers, callback spans, links, statuses, metrics, schema binding, stored trace queries and the plain-text trace renderer.

## Source files

| File | Contents |
| --- | --- |
| `memory.blood` | `Carrier`, `Context`, `Status`, `Span`, `Event`, `Link`, `SpanLink`, `Recorder`, `memory()`, `noop*`, `telemetry_now`, `ClockAnchor`, normalized `get_spans` snapshots. |
| `metrics.blood` | `Kind`, `Instrument`, `Measurement`, instrument constructors, `Recorder.measure`, detached `get_metrics` snapshots. |
| `schema.blood` | `bind`, `Schema`, span start/set/event validation, parent rules, metric validation, `Schema.measure`, and typed instrument metadata accessors. |
| `store.blood` | `Query`, `Trace`, `Page`, `StoredSpan`/`StoredEvent`/`StoredLink`, wire readers and writers, `get_trace`, `find_traces`, `find_metrics`. |
| `render.blood` | `render_stored_trace`, `render_wire_trace` and `render_trace` with deduplication, orphan roots, stable ordering, control-character escaping and JSON attribute formatting. |

## API mapping

| Pi telemetry concept | Blood API |
| --- | --- |
| `TelemetryContext` / `TelemetrySpan` | `Context` plus `Recorder.start`, `set`, `event`, `link`, `status`, `finish`, `record` |
| `TelemetryCarrier` / propagation | `Carrier`, `Carrier.id`, `Carrier.wire`, `Context.inject`, `extract`, `Recorder.extract`, `Recorder.inject` |
| `NOOP_TELEMETRY_*` | `Recorder {}`, `noop()`, `noop_context()`, `noop_inject`, `noop_extract` |
| `SpanLink` / `SpanOptions` | `SpanLink` and the parameters of `Recorder.start` / `Schema.start` |
| `SpanStatus` | `Status` (`Ok`, `Error`, `Failure { name, message }`) and `Status.wire` / `Status.read` |
| `RecordedTelemetrySpan` / `RecordedTelemetryMeasurement` | Detached JSON snapshots from `Recorder.get_spans()` / `Recorder.get_metrics()` |
| `InstrumentOptions` / `HistogramOptions` | `Instrument` fields and flags, plus `counter`, `up_down_counter`, `histogram` constructors |
| `TelemetryMetrics` / typed metrics | `Recorder.measure`, `Schema.measure`, `Schema.instrument`, `Schema.counter`, `Schema.up_down_counter`, `Schema.histogram` |
| `StoredSpan` / `StoredTrace` / `StoredMetric` | `StoredSpan`, `Trace`, `Span.wire`, `StoredSpan.wire` / `read`, `Trace.wire`, `Page.wire`, metric query rows |
| `TelemetryStore` | `Recorder.get_trace`, `Recorder.find_traces`, `Recorder.find_metrics` |
| `telemetryNow()` | `telemetry_now()` for one reading, or `ClockAnchor` / a `Recorder` for a persistent anchor |
| `renderTrace()` | `render_stored_trace`, `render_wire_trace`, `render_trace` |

The Blood adapter uses the explicit `std.sys.Clock` service instead of ambient wall or monotonic clocks. Span starts use `ClockAnchor`, which anchors the monotonic clock to whole wall-clock milliseconds and reanchors after a step larger than 10 ms. Durations and event offsets use the monotonic clock, rounded to the microsecond. A `Recorder` keeps its anchor across spans.

## Verification

Native tests in `packages/telemetry/telemetry_parity_tests.blood` cover timing and rounding, snapshots and detachment, inert post-settlement behavior, links, metric metadata and rows, schema validation and parent rules, trace pagination and wire export, stored rendering, and failure settlement.

`blood/test/telemetry.test.ts` is a differential test against the original TypeScript package. It runs the same recorder, metric, query and renderer fixtures through both implementations and compares their JSON output and rendered traces.

## Remaining differences

- Blood has no mutable globals, so standalone `telemetry_now()` is a one-shot reading. Persistent anchoring is explicit through `ClockAnchor` or `Recorder.clock`. In the TypeScript package the anchor is module-global and shared across independent recorders.
- The TypeScript typed-schema utilities derive exact compile-time types (`createTypedSpanStarter`, `createTypedMetrics`, `TelemetrySchemaSpanUnion`, `ExactTelemetryAttributes`, and related aliases). Blood schemas are runtime JSON values validated by `bind`; the corresponding compile-time type machinery is not expressible and is not ported.
- The TypeScript adapter conformance runner (`@earendil-works/pi-telemetry/testing`) is a test-framework-neutral case list. Its behavior is covered by the native parity tests rather than exposed as a separate Blood API.
- Blood callbacks are synchronous `Result` functions rather than promises; `Recorder.record` settles on `Ok`/`Err` and preserves the callback value or error. Async settlement, thrown non-`Error` values and promise rejection identity are not applicable to the native runtime.
- `Schema.start` and `Schema.measure` validate attributes, parent rules and negative counter increments at runtime. The TypeScript helpers perform no runtime schema validation; validation happens at compile time there.
- `Recorder.get_spans`, `get_metrics` and `find_metrics` return `std.json.Value` snapshots rather than typed Blood structs; the field names and optional-field rules match the TypeScript records.
