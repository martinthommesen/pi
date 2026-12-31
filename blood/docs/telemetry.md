# Telemetry in Blood

`blood/packages/telemetry` ports Pi's `@earendil-works/pi-telemetry` package for the Blood 0.0.26 workspace. It keeps the same observable contracts: explicit contexts and carriers, callback spans, links, statuses, metrics, schema binding, stored trace queries and the plain-text trace renderer.

## Source files

| File | Contents |
| --- | --- |
| `memory.blood` | `Carrier`, `Context`, `Status`, `Span`, `Event`, `Link`, `SpanLink`, `Recorder`, `memory()`, `noop*`, `telemetry_now`, `ClockAnchor`, normalized `get_spans` snapshots, attribute cleanup and JSON text formatting. |
| `metrics.blood` | `Kind`, `InstrumentOptions`, `HistogramOptions`, `Instrument`, `Measurement`, instrument constructors, `Recorder.measure`, detached `get_metrics` snapshots. |
| `schema.blood` | `bind`, `Schema`, span start/set/event validation, parent rules, metric validation, `Schema.measure`, and typed instrument metadata accessors. |
| `store.blood` | `Query`, `MetricQuery`, `Trace`, `Page`, `StoredSpan`/`StoredEvent`/`StoredLink`, wire readers and writers (absent optional link attributes are omitted), `get_trace`, `find_traces`, `find_metrics`. |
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
| `TelemetryStore` | `Recorder.get_trace`, `Recorder.find_traces(Query)`, `Recorder.find_metrics(MetricQuery)` |
| `telemetryNow()` | `telemetry_now()` for one reading, or `ClockAnchor` / a `Recorder` for a persistent anchor |
| `renderTrace()` | `render_stored_trace`, `render_wire_trace`, `render_trace` |

## Behavior notes

- **Attributes and nulls.** Blood has no `undefined`; a JSON `null` entry in an attribute bag is treated as an absent value, matching `copyAttributes` filtering `undefined` and `setAttributes` ignoring `undefined`. `clean_attributes` drops null entries at span start, events, links and measurements; `merge_attributes` ignores null entries on `set`, preserving earlier values. Schema validation sees the cleaned bag, so an optional attribute supplied as `null` is absent. `StoredSpan.read` normalizes missing or non-object event attributes to `{}` and keeps absent optional link attributes omitted on `wire`.
- **Exemplars.** Only histograms retain an exemplar context; counters and up-down counters always record `context: null` even when a context is passed. A histogram exemplar keeps the carrier of a live span, a settled span, an extracted remote parent, or a live or settled span owned by another recorder. Root and inert contexts produce `null`; a disabled recorder discards measurements.
- **Noop propagation.** `Recorder {}` is inert: `start` returns `.Inert`, `inject` returns `.Null`, `extract` returns `.Inert`, recording calls do nothing, snapshots and queries are empty, and `record` still runs the callback and propagates its value or error. `noop_context()` is `.Inert`, `noop_inject` always returns `.Null`, and `noop_extract` always returns `.Inert`. `extract` itself falls back to `.Root` for missing, unknown or mistyped carriers; only `Recorder.extract` on a disabled recorder and `noop_extract` return `.Inert`. Schema starts and measurements on a disabled recorder are inert too, and a span started from a settled same-recorder parent is inert without validating attributes or parent rules.
- **Schema binding.** `bind` rejects duplicate span or metric names, unknown metric kinds or attribute types, high-cardinality metric attributes, and invalid histogram boundaries (non-array, non-finite, non-increasing, or present on a non-histogram). Required start/event/metric attributes are checked after null cleaning; end attributes are always optional. Invalid schema operations on inert contexts are no-ops rather than validation errors.
- **Queries.** `Query` distinguishes an omitted name, cursor or time bound from an explicit empty string or zero. `MetricQuery` requires a metric name and accepts optional time bounds. Invalid JSON cursors fail with an error in both implementations.
- **Clocks.** Span starts use `ClockAnchor`, which anchors the monotonic `std.sys.Clock` to whole wall-clock milliseconds and reanchors after a step larger than 10 ms. Durations and event offsets use the monotonic clock, rounded to the microsecond with ECMAScript `Math.round` semantics (ties toward positive infinity). A `Recorder` keeps its anchor across spans. `ClockAnchor` is a value. To share reanchoring across recorders, assign the shared anchor to the active recorder before each operation and copy `recorder.clock` back afterwards. The differential fixture threads this shared anchor through recorder and schema operations inside one `Clock.Test` scope.
- **Extracted parents.** A same-scope carrier can refer to a settled local span. Its child uses the numeric parent ID, with JavaScript `Number` conversion and non-finite results exported as JSON `null`. Starting on the settled live context itself produces an inert span. Carrier extraction accepts only three string keys; extra keys are ignored and missing, non-string or non-object carriers fall back to the root.
- **Key order.** Attribute and nested object keys that are array indices (`0` to `4294967294`) render in ascending order. Other keys retain insertion order.
- **JSON text.** `json_string` and `json_number_text` match `JSON.stringify`/ECMAScript number formatting, including decimal/exponent thresholds (`1e16`, `1e21`, `1e-6`, `1e-7`), `-0`, non-finite values as `null`, and control-character escapes. Rendering and trace cursors use these helpers, so stored spans, rendered attributes, durations and pagination cursors match the reference byte for byte.
- **Rendering.** `render_stored_trace` deduplicates IDs (last value wins, first occurrence keeps position), treats absent parents as roots, omits self-parented and cyclic spans, sorts stably by start time, escapes C0/DEL/C1 control characters in IDs, names, attribute keys and error text, and prints attribute values as JSON. Durations and event offsets round like ECMAScript `Math.round`, including negative stored times. Deep trees are rendered iteratively.

## Verification

Native tests in `packages/telemetry/telemetry_parity_tests.blood` cover timing and rounding, snapshots and detachment, null attribute handling, inert post-settlement behavior, links, histogram exemplars, metric metadata and rows, schema definition and parent validation, trace pagination and wire export, status and wire reader negatives, optional link attributes, JSON number/string formatting, stored rendering (including control characters and negative rounding), extraction and noop propagation, and failure settlement.

`blood/test/telemetry.test.ts` is a differential test against the original TypeScript package. It runs the same recorder, metric, query, schema and renderer fixtures through both implementations and compares their JSON output, pagination cursors and rendered traces. Fixtures cover JSON carrier round trips and malformed carriers, schema spans and metric rows with timestamps, stored-span wire round trips and wire rendering, numeric formatting fuzz values, control characters, key ordering, duplicate IDs, cycles, negative rounding, invalid cursors and query negatives. It drives the native differential fixture in `packages/telemetry/differential_tests.blood`.

From `blood/`:

```sh
blood --frozen test packages/telemetry --timeout 120
```

The differential test needs Node dependencies and a Blood compiler. From `blood/`, with `blood` on `PATH` (or `BLOOD_BIN` set):

```sh
node ../node_modules/vitest/dist/cli.js --run test/telemetry.test.ts
```

`scripts/compat.py` runs the differential test separately because it invokes the Blood compiler. Avoid starting a second Blood test in the same checkout while it runs.

## Remaining differences

- Blood has no mutable globals, so standalone `telemetry_now()` is a one-shot reading. Persistent anchoring is explicit through `ClockAnchor` or `Recorder.clock`; the reference shares one module-global anchor across all recorders automatically. A fresh `ClockAnchor` anchors its first reading to whole wall-clock milliseconds, while the reference's initial module anchor uses `performance.timeOrigin` and can carry a sub-millisecond fractional offset until it reanchors.
- The TypeScript typed-schema utilities derive exact compile-time types (`createTypedSpanStarter`, `createTypedMetrics`, `TelemetrySchemaSpanUnion`, `ExactTelemetryAttributes`, and related aliases). Blood schemas are runtime JSON values validated by `bind`; the corresponding compile-time type machinery is not expressible and is not ported.
- The TypeScript adapter conformance runner (`@earendil-works/pi-telemetry/testing`) is a test-framework-neutral case list. Its behavior is covered by the native parity tests rather than exposed as a separate Blood API.
- Blood callbacks are synchronous `Result` functions rather than promises; `Recorder.record` settles on `Ok`/`Err` and preserves the callback value or error. Async settlement, thrown non-`Error` values and promise rejection identity are not applicable to the native runtime.
- `Schema.start`, `Schema.event`, `Schema.set` and `Schema.measure` validate attributes, parent rules and negative counter increments at runtime. The TypeScript helpers perform no runtime schema validation; validation happens at compile time there. End attributes are always optional even if a schema definition marks one required.
- `Recorder.get_spans`, `get_metrics` and `find_metrics` return `std.json.Value` snapshots rather than typed Blood structs; the field names and optional-field rules match the TypeScript records.
- `find_traces` rejects `limit: 0` with an explicit error (the query contract requires a positive page size); the reference only fails incidentally when matches exist. It also rejects malformed cursor payloads that parse as JSON but are not a two-element `[number, string]` array; the reference only fails on invalid JSON and may silently filter out all traces for other shapes.
