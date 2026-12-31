// Compare the native telemetry recorder, metrics, store queries and renderer with Pi's reference package.
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import {
	InMemoryTelemetryContext,
	NOOP_TELEMETRY_CONTEXT,
	NOOP_TELEMETRY_METRICS,
	NOOP_TELEMETRY_PROPAGATION,
	type InstrumentOptions,
	type MetricQuery,
	type RecordedTelemetryMeasurement,
	type RecordedTelemetrySpan,
	type SpanAttributes,
	type SpanOptions,
	type SpanStatus,
	type StoredMetric,
	type StoredSpan,
	type StoredTrace,
	type TelemetryCarrier,
	type TelemetryContext,
	type TelemetryMetrics,
	type TelemetryPropagation,
	type TelemetrySpan,
	type TraceQuery,
} from "../../packages/telemetry/src/index.ts";
import { renderTrace } from "../../packages/telemetry/src/render.ts";

const bloodDir = resolve(import.meta.dirname, "..");
const pinned = join(homedir(), ".blood", "bin", process.platform === "win32" ? "blood.exe" : "blood");
const blood = process.env.BLOOD_BIN ?? (existsSync(pinned) ? pinned : process.platform === "win32" ? "blood.exe" : "blood");
const folders: string[] = [];

afterEach(() => {
	vi.restoreAllMocks();
	for (const folder of folders.splice(0)) rmSync(folder, { recursive: true, force: true });
});

type RecorderName = "origin" | "worker" | "noop";

interface FixtureOperation {
	op: string;
	rec?: RecorderName;
	as?: string;
	ctx?: string;
	parent?: string;
	target?: string;
	source?: string;
	span?: string;
	name?: string;
	attributes?: SpanAttributes | null;
	links?: { target: string; attributes?: SpanAttributes }[];
	status?: "ok" | "error";
	error?: { name: string; message: string };
	ns?: number;
	kind?: "counter" | "upDownCounter" | "histogram";
	description?: string;
	unit?: string;
	boundaries?: number[];
	value?: number;
	context?: string;
	typed?: boolean;
	message?: string;
}

interface FixtureQuery {
	name?: string;
	errors?: boolean;
	attributes?: Record<string, string | number | boolean>;
	startMin?: number;
	startMax?: number;
	limit?: number;
	cursor?: string;
}

interface FixtureAttributeDefinition {
	type: string;
	required?: boolean;
	values?: readonly (string | number | boolean)[];
	elementValues?: readonly (string | number | boolean)[];
	description?: string;
	cardinality?: "low" | "high";
}

interface FixtureSpanDefinition {
	description?: string;
	parents?: { kind: string; spans?: readonly string[] };
	startAttributes?: Record<string, FixtureAttributeDefinition>;
	endAttributes?: Record<string, FixtureAttributeDefinition>;
	events?: Record<string, { description?: string; attributes?: Record<string, FixtureAttributeDefinition> }>;
	status?: { default: "ok"; errorWhen: string };
}

interface FixtureMetricDefinition {
	kind: "counter" | "upDownCounter" | "histogram";
	description: string;
	unit?: string;
	boundaries?: number[];
	attributes?: Record<string, FixtureAttributeDefinition>;
}

interface FixtureSchemaDefinition {
	version: number;
	spans?: Record<string, FixtureSpanDefinition>;
	metrics?: Record<string, FixtureMetricDefinition>;
}

interface FixtureSchemaSpanOperation {
	op: "start" | "event" | "set" | "finish" | "extract";
	as?: string;
	ctx?: string;
	parent?: string;
	source?: string;
	name?: string;
	attributes?: SpanAttributes | null;
	status?: "ok" | "error";
	error?: { name: string; message: string };
}

interface FixtureSchemaMetricOperation {
	name: string;
	value: number;
	attributes?: SpanAttributes | null;
	context?: string;
}

interface FixtureSchemaSection {
	definitions: FixtureSchemaDefinition[];
	spans: FixtureSchemaSpanOperation[];
	metrics: FixtureSchemaMetricOperation[];
}

interface Fixture {
	ops: FixtureOperation[];
	queries: FixtureQuery[];
	metricQueries: FixtureQuery[];
	traceIds: Record<RecorderName, string[]>;
	renderSpans: StoredSpan[];
	orderedRenderSpan: StoredSpan;
	orderedRenderJson: string;
	schema: FixtureSchemaSection;
}

function fixture(): Fixture {
	const base = {
		traceId: "trace",
		startedMs: 0,
		endedMs: 10,
		attributes: {},
		events: [],
		links: [],
		status: { status: "ok" as const },
	};
	const hostile = "\u001b]0;PWNED\u0007\u001b[2J";
	const renderSpans: StoredSpan[] = [
		{
			...base,
			id: "second",
			parentId: "root",
			name: "second",
			startedMs: 1010,
			endedMs: 1012,
			status: { status: "error" },
		},
		{
			...base,
			id: "nested",
			parentId: "first",
			name: "nested",
			startedMs: 1006,
			endedMs: 1007,
		},
		{
			...base,
			id: "first",
			parentId: "root",
			name: "first",
			startedMs: 1005,
			endedMs: 1009.5,
			status: { status: "error", error: { name: "Error", message: "failed call" } },
		},
		{
			...base,
			id: "root",
			name: "root",
			startedMs: 1000,
			endedMs: 1020,
			attributes: {
				request: "a b",
				attempt: 2,
				cached: false,
				tags: ["a", "b"],
				sizes: [1, 2],
				flags: [true, false],
			},
			events: [
				{ name: "checkpoint", timeMs: 2, attributes: { phase: "tools" } },
				{ name: "tick", timeMs: 3.5, attributes: {} },
			],
			links: [
				{ traceId: "remote-trace", spanId: "remote", attributes: { reason: "steer" } },
				{ traceId: "other-trace", spanId: "other" },
			],
		},
		{ ...base, id: "dup", name: "dup-first", startedMs: 2000, endedMs: 2010 },
		{ ...base, id: "dup", name: "dup-last", startedMs: 2000, endedMs: 2020 },
		{ ...base, id: "orphan", parentId: "missing", name: "orphan", startedMs: 3000, endedMs: 3005 },
		{ ...base, id: "eq-z", parentId: "eq-root", name: "z", startedMs: 4000, endedMs: 4005 },
		{ ...base, id: "eq-root", name: "eq-root", startedMs: 4000, endedMs: 4005 },
		{ ...base, id: "eq-a", parentId: "eq-root", name: "a", startedMs: 4000, endedMs: 4005 },
		{
			...base,
			id: "numbers",
			name: "numbers",
			startedMs: 5500,
			endedMs: 5510,
			attributes: {
				big: 1e16,
				huge: 1e21,
				small: 1e-7,
				micro: 1e-6,
				fractional: 1.2345678901234567e20,
				negZero: -0,
				rounded: 0.1 + 0.2,
				max: 1.7976931348623157e308,
				tiny: 5e-324,
			},
			events: [{ name: "precision", timeMs: 1.234e-6, attributes: { value: 1e-5 } }],
		},
		{
			...base,
			id: "hostile",
			name: `name${hostile}`,
			startedMs: 5000,
			endedMs: 5000.308,
			attributes: { [`key${hostile}`]: `value\u007f\u009b${hostile}` },
			events: [{ name: `event${hostile}`, timeMs: 0.15400000002, attributes: { tags: ["a", "b"] } }],
			links: [{ traceId: hostile, spanId: `span\u009b${hostile}`, attributes: {} }],
			status: { status: "error", error: { name: `error${hostile}`, message: `message\u007f${hostile}` } },
		},
	];
	const orderedAttributes = {
		"2": "two",
		"10": "ten",
		a: "letter",
		"1": "one",
		"01": "leading",
		"4294967294": "max-index",
		"4294967295": "out-of-range",
		"-1": "negative",
		nested: { "2": "n2", "1": "n1", x: "nx", "10": "n10" },
	};
	const orderedRenderSpan = {
		...base,
		id: "ordered",
		name: "ordered",
		startedMs: 6000,
		endedMs: 6010,
		attributes: orderedAttributes,
	} as unknown as StoredSpan;
	// Scramble array indices only: both renderers must receive the same insertion order for other keys.
	const orderedUnsorted =
		'{"10":"ten","2":"two","a":"letter","1":"one","01":"leading","4294967294":"max-index","4294967295":"out-of-range","-1":"negative","nested":{"x":"nx","10":"n10","2":"n2","1":"n1"}}';
	const orderedRenderJson = JSON.stringify(orderedRenderSpan).replace(
		JSON.stringify(orderedAttributes),
		orderedUnsorted,
	);
	const schema: FixtureSchemaSection = {
		definitions: [
			{
				version: 1,
				spans: {
					"schema.empty": {
						description: "Empty schema defaults",
						parents: { kind: "any" },
						status: { default: "ok", errorWhen: "never" },
					},
					"schema.root": {
						description: "Root",
						parents: { kind: "any" },
						startAttributes: {},
						endAttributes: {},
						events: { "schema.event": { description: "Event", attributes: {} } },
						status: { default: "ok", errorWhen: "never" },
					},
					"schema.child": {
						description: "Child",
						parents: { kind: "spans", spans: ["schema.root"] },
						startAttributes: {
							kind: { type: "string", required: true, values: ["read"], description: "Kind" },
						},
						endAttributes: { ok: { type: "boolean", description: "Ok" } },
						events: {
							used: {
								description: "Used",
								attributes: {
									flags: {
										type: "string[]",
										elementValues: ["a", "b"],
										description: "Flags",
									},
								},
							},
						},
						status: { default: "ok", errorWhen: "never" },
					},
				},
				metrics: {
					"schema.empty": { kind: "counter", description: "", unit: "", attributes: {} },
					"schema.hist": { kind: "histogram", description: "Histogram", unit: "", boundaries: [], attributes: {} },
					"schema.absent": { kind: "upDownCounter", description: "Absent", attributes: {} },
				},
			},
		],
		spans: [
			{ op: "start", as: "sempty", name: "schema.empty", attributes: null },
			{ op: "set", ctx: "sempty", attributes: null },
			{ op: "finish", ctx: "sempty" },
			{ op: "start", as: "sroot", name: "schema.root", attributes: null },
			{ op: "event", ctx: "sroot", name: "schema.event", attributes: null },
			{ op: "start", as: "schild", name: "schema.child", parent: "sroot", attributes: { kind: "read", ignored: undefined } },
			{ op: "event", ctx: "schild", name: "used", attributes: { flags: ["a"], ignored: undefined } },
			{ op: "set", ctx: "schild", attributes: null },
			{ op: "set", ctx: "schild", attributes: { ok: true, ignored: undefined } },
			{ op: "finish", ctx: "schild" },
			{ op: "finish", ctx: "sroot" },
			{ op: "extract", as: "sroot.extracted", source: "sroot" },
			{ op: "start", as: "schild.settled", name: "schema.child", parent: "sroot", attributes: { kind: "read" } },
			{ op: "finish", ctx: "schild.settled" },
			{ op: "start", as: "schild.extracted", name: "schema.child", parent: "sroot.extracted", attributes: { kind: "read" } },
			{ op: "set", ctx: "schild.extracted", attributes: { ok: true } },
			{ op: "finish", ctx: "schild.extracted" },
		],
		metrics: [
			{ name: "schema.empty", value: 1, attributes: null, context: "schild" },
			{ name: "schema.hist", value: 2.5, attributes: { ignored: undefined }, context: "schild" },
			{ name: "schema.absent", value: -2, attributes: null },
		],
	};
	return {
		ops: [
			{ op: "advance", ns: 1_000_250_000 },
			{ op: "start", as: "target", name: "target" },
			{ op: "finish", ctx: "target" },
			{
				op: "start",
				as: "root",
				name: "root",
				attributes: { start: "value", overwrite: "start", tags: ["original"], ignored: undefined },
				links: [{ target: "target", attributes: { reason: ["initial"], ignored: undefined } }],
			},
			{ op: "set", ctx: "root", attributes: { count: 1, overwrite: "middle" } },
			{ op: "set", ctx: "root", attributes: { count: undefined, ignored: undefined } },
			{ op: "event", ctx: "root", name: "first", attributes: { index: 1, ignored: undefined } },
			{ op: "advance", ns: 250_000 },
			{ op: "start", as: "child", name: "child", parent: "root", attributes: { kind: "child" } },
			{ op: "event", ctx: "child", name: "event", attributes: { value: 2, ignored: undefined } },
			{ op: "link", ctx: "child", target: "root", attributes: { reason: "late", ignored: undefined } },
			{ op: "advance", ns: 100_000 },
			{
				op: "status",
				ctx: "child",
				status: "error",
				error: { name: "Expected", message: "failed" },
			},
			{ op: "finish", ctx: "child" },
			{ op: "advance", ns: 500_000 },
			{ op: "finish", ctx: "root" },
			{ op: "start", as: "late", name: "late-child", parent: "root" },
			{ op: "finish", ctx: "late" },
			{ op: "extract", rec: "worker", as: "worker.parent", source: "root" },
			{
				op: "start",
				rec: "worker",
				as: "worker.child",
				name: "worker.child",
				parent: "worker.parent",
				attributes: { worker: true },
			},
			{ op: "event", rec: "worker", ctx: "worker.child", name: "worker.event", attributes: { value: 3, ignored: undefined } },
			{ op: "link", rec: "worker", ctx: "worker.child", target: "root", attributes: { reason: "cross", ignored: undefined } },
			{ op: "advance", ns: 50_000 },
			{ op: "finish", rec: "worker", ctx: "worker.child" },
			{ op: "extract", rec: "origin", as: "origin.remote", source: "worker.child" },
			{
				op: "start",
				rec: "origin",
				as: "origin.grand",
				name: "origin.grand",
				parent: "origin.remote",
				attributes: { hop: 3 },
			},
			{ op: "finish", rec: "origin", ctx: "origin.grand" },
			{ op: "record", rec: "origin", name: "origin.record.fail", message: "boom" },
			{
				op: "record",
				rec: "origin",
				name: "origin.record.explicit.ok",
				message: "ignored",
				status: "ok",
			},
			{
				op: "record",
				rec: "origin",
				name: "origin.record.explicit.error",
				message: "ignored",
				status: "error",
				error: { name: "Explicit", message: "kept" },
			},
			{ op: "record", rec: "origin", name: "origin.record.ok", value: 42, attributes: { recorded: true } },
			{ op: "record", rec: "origin", name: "origin.record.inert", parent: "root", value: 7 },
			{ op: "start", rec: "origin", as: "empty", name: "", attributes: null },
			{ op: "finish", rec: "origin", ctx: "empty" },
			{ op: "extractSpan", rec: "origin", as: "opaque.1e2", source: "root", span: "1e2" },
			{ op: "start", rec: "origin", as: "opaque.child.1e2", name: "opaque.1e2", parent: "opaque.1e2", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.1e2" },
			{ op: "extractSpan", rec: "origin", as: "opaque.1.0", source: "root", span: "1.0" },
			{ op: "start", rec: "origin", as: "opaque.child.1.0", name: "opaque.1.0", parent: "opaque.1.0", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.1.0" },
			{ op: "extractSpan", rec: "origin", as: "opaque.-1", source: "root", span: "-1" },
			{ op: "start", rec: "origin", as: "opaque.child.-1", name: "opaque.-1", parent: "opaque.-1", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.-1" },
			{ op: "extractSpan", rec: "origin", as: "opaque.hex", source: "root", span: "0x10" },
			{ op: "start", rec: "origin", as: "opaque.child.hex", name: "opaque.hex", parent: "opaque.hex", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.hex" },
			{ op: "extractSpan", rec: "origin", as: "opaque.space", source: "root", span: " 2 " },
			{ op: "start", rec: "origin", as: "opaque.child.space", name: "opaque.space", parent: "opaque.space", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.space" },
			{ op: "extractSpan", rec: "origin", as: "opaque.empty", source: "root", span: "" },
			{ op: "start", rec: "origin", as: "opaque.child.empty", name: "opaque.empty", parent: "opaque.empty", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.empty" },
			{ op: "extractSpan", rec: "origin", as: "opaque.abc", source: "root", span: "abc" },
			{ op: "start", rec: "origin", as: "opaque.child.abc", name: "opaque.abc", parent: "opaque.abc", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.abc" },
			{ op: "extractSpan", rec: "origin", as: "opaque.inf", source: "root", span: "1e309" },
			{ op: "start", rec: "origin", as: "opaque.child.inf", name: "opaque.inf", parent: "opaque.inf", attributes: null },
			{ op: "finish", rec: "origin", ctx: "opaque.child.inf" },
			{ op: "inject", rec: "origin", ctx: "root" },
			{ op: "inject", rec: "noop", ctx: "root" },
			{ op: "record", rec: "noop", name: "noop.work", value: 9, attributes: { x: 1 } },
			{ op: "record", rec: "noop", name: "noop.fail", message: "noop failure" },
			{ op: "extract", rec: "noop", as: "noop.parent", source: "root" },
			{ op: "inject", rec: "noop", ctx: "noop.parent" },
			{ op: "record", rec: "noop", name: "noop.child", parent: "noop.parent", value: 3 },
			{ op: "measure", rec: "noop", kind: "counter", name: "noop.metric", value: 3, attributes: { x: 1 } },
			{
				op: "measure",
				kind: "counter",
				name: "hits",
				description: "Encoded bytes",
				unit: "By",
				value: 2,
				attributes: { method: "read", valid: true, tags: ["a"], ignored: undefined },
			},
			{ op: "measure", kind: "upDownCounter", name: "active", value: -1, attributes: {} },
			{
				op: "measure",
				kind: "histogram",
				name: "duration",
				description: "Call duration",
				unit: "ms",
				boundaries: [1, 10],
				value: 5.5,
				attributes: { method: "read" },
				context: "child",
			},
			{
				op: "measure",
				kind: "histogram",
				name: "duration",
				description: "Call duration",
				unit: "ms",
				boundaries: [1, 10],
				value: 6.5,
				attributes: { method: "write" },
				context: "worker.parent",
			},
			{
				op: "measure",
				kind: "counter",
				name: "typed.empty",
				description: "",
				unit: "",
				value: 1,
				attributes: { method: "read" },
				context: "child",
				typed: true,
			},
			{
				op: "measure",
				kind: "histogram",
				name: "typed.hist",
				description: "",
				unit: "",
				boundaries: [],
				value: 2,
				attributes: { method: "read", ignored: undefined },
				context: "child",
				typed: true,
			},
			{
				op: "measure",
				kind: "upDownCounter",
				name: "typed.absent",
				description: "Absent",
				value: 1,
				attributes: {},
				typed: true,
			},
			{ op: "measure", kind: "counter", name: "typed.zero", value: 0, attributes: {}, typed: true },
			{ op: "advance", ns: 20_000_000_000 },
			{ op: "measure", kind: "counter", name: "hits", value: 7, attributes: { method: "read", valid: true } },
		],
		queries: [
			{ limit: 10 },
			{ limit: 1 },
			{ name: "", limit: 10 },
			{ name: "root", errors: true, limit: 10 },
			{ name: "child" },
			{ attributes: { overwrite: "middle", count: 1 } },
			{ startMin: 1000, startMax: 1000, limit: 10 },
			{ startMin: 1000.25, startMax: 1000.25, limit: 10 },
			{ startMin: 1000.25 },
			{ startMax: 1000.25 },
			{ cursor: "", limit: 10 },
			{ errors: true, limit: 1 },
		],
		metricQueries: [
			{ name: "hits", startMin: 0, startMax: 0, attributes: { method: "read", valid: true } },
			{ name: "hits", attributes: { method: "read", valid: true } },
			{ name: "duration", attributes: { method: "read" } },
			{ name: "active" },
			{ name: "typed.empty" },
			{ name: "typed.hist" },
			{ name: "typed.absent" },
			{ name: "typed.zero" },
		],
		traceIds: {
			origin: ["origin:1", "origin:2", "origin:4", "origin:missing"],
			worker: ["worker:1", "origin:2", "worker:missing"],
			noop: [],
		},
		renderSpans,
		orderedRenderSpan,
		orderedRenderJson,
		schema,
	};
}

function normalize(value: unknown, scopes: ReadonlyMap<string, string>): unknown {
	if (typeof value === "string") {
		let result = value;
		for (const [scope, name] of scopes) result = result.split(scope).join(name);
		return result;
	}
	if (Array.isArray(value)) return value.map((item) => normalize(item, scopes));
	if (value !== null && typeof value === "object") {
		return Object.fromEntries(
			Object.entries(value as Record<string, unknown>).map(([key, item]) => [
				normalize(key, scopes),
				normalize(item, scopes),
			]),
		);
	}
	return value;
}

function statusOf(op: { status?: "ok" | "error"; error?: { name: string; message: string } }): SpanStatus {
	if (op.status !== "error") return { status: "ok" };
	return op.error ? { status: "error", error: op.error } : { status: "error" };
}

function normalizeAttributes(attributes: SpanAttributes | null | undefined): SpanAttributes {
	return attributes ?? {};
}

interface ReferenceRecorder {
	name: RecorderName;
	context: TelemetryContext;
	metrics: TelemetryMetrics;
	propagation: TelemetryPropagation;
	getSpans(): readonly RecordedTelemetrySpan[];
	getMetrics(): readonly RecordedTelemetryMeasurement[];
	findTraces(query: TraceQuery): Promise<{ traces: readonly StoredTrace[]; cursor?: string }>;
	findMetrics(query: MetricQuery): Promise<readonly StoredMetric[]>;
	getTrace(traceId: string): Promise<StoredTrace | undefined>;
	inject(context: TelemetryContext): TelemetryCarrier | undefined;
	extract(carrier: TelemetryCarrier | undefined): TelemetryContext;
}

function memoryRecorder(name: RecorderName): ReferenceRecorder {
	const telemetry = new InMemoryTelemetryContext();
	return {
		name,
		context: telemetry,
		metrics: telemetry,
		propagation: telemetry,
		getSpans: () => telemetry.getSpans(),
		getMetrics: () => telemetry.getMetrics(),
		findTraces: (query) => telemetry.findTraces(query),
		findMetrics: (query) => telemetry.findMetrics(query),
		getTrace: (traceId) => telemetry.getTrace(traceId),
		inject: (context) => telemetry.inject(context),
		extract: (carrier) => telemetry.extract(carrier),
	};
}

function noopRecorder(): ReferenceRecorder {
	return {
		name: "noop",
		context: NOOP_TELEMETRY_CONTEXT,
		metrics: NOOP_TELEMETRY_METRICS,
		propagation: NOOP_TELEMETRY_PROPAGATION,
		getSpans: () => [],
		getMetrics: () => [],
		findTraces: () => Promise.resolve({ traces: [] }),
		findMetrics: () => Promise.resolve([]),
		getTrace: () => Promise.resolve(undefined),
		inject: (context) => NOOP_TELEMETRY_PROPAGATION.inject(context),
		extract: (carrier) => NOOP_TELEMETRY_PROPAGATION.extract(carrier),
	};
}

interface ReferenceOutput {
	recorders: Record<RecorderName, unknown>;
	results: unknown[];
	storedRender: string;
	orderedRender: string;
	schema: unknown;
}

async function reference(fixtureData: Fixture, clock: { ns: number }): Promise<unknown> {
	const recorders: Record<RecorderName, ReferenceRecorder> = {
		origin: memoryRecorder("origin"),
		worker: memoryRecorder("worker"),
		noop: noopRecorder(),
	};
	const contexts = new Map<string, TelemetryContext>();
	const spanAt = (name: string): TelemetrySpan | undefined => contexts.get(name) as TelemetrySpan | undefined;
	const pending = new Map<string, { promise: Promise<void>; release: () => void }>();
	const explicit = new Set<string>();
	const scopes = new Map<string, string>();
	const scopesByRecorder = new Map<string, string>();
	const results: unknown[] = [];

	const remember = (recorder: ReferenceRecorder, name: string, span: TelemetrySpan): void => {
		contexts.set(name, span);
		if (recorder.name === "noop" || scopesByRecorder.has(recorder.name)) return;
		const carrier = recorders.origin.inject(span);
		const scope = carrier?.["pi-memory-scope"];
		if (scope) {
			scopes.set(scope, recorder.name);
			scopesByRecorder.set(recorder.name, scope);
		}
	};

	for (const op of fixtureData.ops) {
		if (op.op === "advance") {
			clock.ns += op.ns ?? 0;
			continue;
		}
		const recorder = recorders[op.rec ?? "origin"];
		switch (op.op) {
			case "start": {
				const gate = Promise.withResolvers<void>();
				const options: SpanOptions = { name: op.name ?? "", attributes: normalizeAttributes(op.attributes) };
				if (op.links !== undefined) {
					options.links = op.links.map((link) => ({
						context: contexts.get(link.target) ?? recorder.context,
						...(link.attributes === undefined ? {} : { attributes: link.attributes }),
					}));
				}
				const parent = op.parent === undefined ? recorder.context : (contexts.get(op.parent) ?? recorder.context);
				const promise = parent.startSpan(options, async (span) => {
					remember(recorder, op.as ?? "", span);
					await gate.promise;
				});
				pending.set(op.as ?? "", { promise, release: gate.resolve });
				break;
			}
			case "set":
				spanAt(op.ctx ?? "")?.setAttributes(normalizeAttributes(op.attributes));
				break;
			case "event":
				spanAt(op.ctx ?? "")?.addEvent(op.name ?? "", normalizeAttributes(op.attributes));
				break;
			case "link":
				spanAt(op.ctx ?? "")?.addLink({
					context: contexts.get(op.target ?? "") ?? recorder.context,
					attributes: normalizeAttributes(op.attributes),
				});
				break;
			case "status":
				spanAt(op.ctx ?? "")?.setStatus(statusOf(op));
				explicit.add(op.ctx ?? "");
				break;
			case "finish": {
				const name = op.ctx ?? "";
				if (op.status !== undefined && !explicit.has(name)) {
					spanAt(name)?.setStatus(statusOf(op));
				}
				const entry = pending.get(name);
				if (entry) {
					entry.release();
					await entry.promise;
					pending.delete(name);
				}
				break;
			}
			case "extract": {
				const source = contexts.get(op.source ?? "");
				const carrier = source === undefined ? undefined : recorders.origin.inject(source);
				contexts.set(op.as ?? "", recorder.propagation.extract(carrier));
				break;
			}
			case "extractSpan": {
				const source = contexts.get(op.source ?? "");
				const base = source === undefined ? undefined : recorders.origin.inject(source);
				const carrier =
					base === undefined
						? undefined
						: { ...base, "pi-memory-span": op.span ?? "" };
				contexts.set(op.as ?? "", recorder.propagation.extract(carrier));
				break;
			}
			case "inject": {
				const context = contexts.get(op.ctx ?? "") ?? recorder.context;
				results.push({ inject: recorder.propagation.inject(context) ?? null });
				break;
			}
			case "record": {
				const parent = op.parent === undefined ? recorder.context : (contexts.get(op.parent) ?? recorder.context);
				const options: SpanOptions = { name: op.name ?? "", attributes: normalizeAttributes(op.attributes) };
				try {
					const value = await parent.startSpan(options, (span) => {
						if (op.status !== undefined) span.setStatus(statusOf(op));
						if (op.message !== undefined) throw new Error(op.message);
						return op.value ?? 0;
					});
					results.push({ ok: value });
				} catch (error) {
					results.push({ error: error instanceof Error ? error.message : String(error) });
				}
				break;
			}
			case "measure": {
				const options: InstrumentOptions & { boundaries?: readonly number[] } = {};
				if (op.description !== undefined) options.description = op.description;
				if (op.unit !== undefined) options.unit = op.unit;
				const attributes = normalizeAttributes(op.attributes);
				if (op.kind === "histogram") {
					if (op.boundaries !== undefined) options.boundaries = op.boundaries;
					const context = op.context === undefined ? undefined : contexts.get(op.context);
					recorder.metrics.histogram(op.name ?? "", options).record(op.value ?? 0, attributes, context);
				} else if (op.kind === "upDownCounter") {
					recorder.metrics.upDownCounter(op.name ?? "", options).add(op.value ?? 0, attributes);
				} else {
					recorder.metrics.counter(op.name ?? "", options).add(op.value ?? 0, attributes);
				}
				break;
			}
		}
	}

	const schemaRecorder = memoryRecorder("origin");
	const schemaContexts = new Map<string, TelemetryContext>();
	const schemaSpanAt = (name: string): TelemetrySpan | undefined =>
		schemaContexts.get(name) as TelemetrySpan | undefined;
	const schemaPending = new Map<string, { promise: Promise<void>; release: () => void }>();
	const schemaExplicit = new Set<string>();
	let schemaScope = "";
	for (const op of fixtureData.schema.spans) {
		switch (op.op) {
			case "start": {
				const gate = Promise.withResolvers<void>();
				const options: SpanOptions = { name: op.name ?? "", attributes: normalizeAttributes(op.attributes) };
				const parent = op.parent === undefined ? schemaRecorder.context : (schemaContexts.get(op.parent) ?? schemaRecorder.context);
				const promise = parent.startSpan(options, async (span) => {
					schemaContexts.set(op.as ?? "", span);
					if (schemaScope === "") {
						const carrier = schemaRecorder.inject(span);
						const scope = carrier?.["pi-memory-scope"];
						if (scope) {
							schemaScope = scope;
							scopes.set(scope, "schema");
							scopesByRecorder.set("schema", scope);
						}
					}
					await gate.promise;
				});
				schemaPending.set(op.as ?? "", { promise, release: gate.resolve });
				break;
			}
			case "event":
				schemaSpanAt(op.ctx ?? "")?.addEvent(op.name ?? "", normalizeAttributes(op.attributes));
				break;
			case "set":
				schemaSpanAt(op.ctx ?? "")?.setAttributes(normalizeAttributes(op.attributes));
				break;
			case "finish": {
				const name = op.ctx ?? "";
				if (op.status !== undefined && !schemaExplicit.has(name)) {
					schemaSpanAt(name)?.setStatus(statusOf(op));
				}
				const entry = schemaPending.get(name);
				if (entry) {
					entry.release();
					await entry.promise;
					schemaPending.delete(name);
				}
				break;
			}
			case "extract": {
				const source = schemaContexts.get(op.source ?? "");
				const carrier = source === undefined ? undefined : schemaRecorder.inject(source);
				schemaContexts.set(op.as ?? "", schemaRecorder.propagation.extract(carrier));
				break;
			}
		}
	}
	for (const op of fixtureData.schema.metrics) {
		let definition: FixtureMetricDefinition | undefined;
		for (const candidate of fixtureData.schema.definitions) {
			const found = candidate.metrics?.[op.name];
			if (found) definition = found;
		}
		if (!definition) throw new Error(`Missing schema metric ${op.name}`);
		const options: InstrumentOptions & { boundaries?: readonly number[] } = { description: definition.description };
		if ("unit" in definition) options.unit = definition.unit;
		const attributes = normalizeAttributes(op.attributes);
		if (definition.kind === "histogram") {
			if ("boundaries" in definition) options.boundaries = definition.boundaries;
			const context = op.context === undefined ? undefined : schemaContexts.get(op.context);
			schemaRecorder.metrics.histogram(op.name, options).record(op.value, attributes, context);
		} else if (definition.kind === "upDownCounter") {
			schemaRecorder.metrics.upDownCounter(op.name, options).add(op.value, attributes);
		} else {
			schemaRecorder.metrics.counter(op.name, options).add(op.value, attributes);
		}
	}

	const resolveTraceId = (id: string): string => {
		const separator = id.indexOf(":");
		if (separator < 0) return id;
		const prefix = id.slice(0, separator);
		const scope = scopesByRecorder.get(prefix);
		return scope ? `${scope}${id.slice(separator)}` : id;
	};
	const recorderOutput = async (recorder: ReferenceRecorder): Promise<unknown> => {
		const queries = [];
		for (const q of fixtureData.queries) {
			const query: TraceQuery = {
				...(q.name === undefined ? {} : { name: q.name }),
				...(q.errors ? { errors: true as const } : {}),
				...(q.attributes === undefined ? {} : { attributes: q.attributes }),
				...(q.startMin === undefined ? {} : { startMin: q.startMin }),
				...(q.startMax === undefined ? {} : { startMax: q.startMax }),
				...(q.limit === undefined ? {} : { limit: q.limit }),
				...(q.cursor === undefined ? {} : { cursor: q.cursor }),
			};
			try {
				queries.push(await recorder.findTraces(query));
			} catch {
				queries.push({ error: true });
			}
		}
		const metricQueries = [];
		for (const q of fixtureData.metricQueries) {
			const query: MetricQuery = {
				name: q.name ?? "",
				...(q.attributes === undefined ? {} : { attributes: q.attributes }),
				...(q.startMin === undefined ? {} : { startMin: q.startMin }),
				...(q.startMax === undefined ? {} : { startMax: q.startMax }),
			};
			metricQueries.push(await recorder.findMetrics(query));
		}
		const traceIds = [];
		for (const id of fixtureData.traceIds[recorder.name]) {
			const trace = await recorder.getTrace(resolveTraceId(id));
			traceIds.push(trace ? { traceId: trace.traceId, spans: trace.spans } : null);
		}
		const allSpans = (await recorder.findTraces({ limit: 1000 })).traces.flatMap((trace) => trace.spans);
		return {
			spans: recorder.getSpans(),
			metrics: recorder.getMetrics(),
			queries,
			metricQueries,
			traceIds,
			render: renderTrace(allSpans),
		};
	};

	const schemaOutput = {
		spans: schemaRecorder.getSpans(),
		metrics: schemaRecorder.getMetrics(),
	};
	const output: ReferenceOutput = {
		recorders: {
			origin: await recorderOutput(recorders.origin),
			worker: await recorderOutput(recorders.worker),
			noop: await recorderOutput(recorders.noop),
		},
		results,
		storedRender: renderTrace(fixtureData.renderSpans),
		orderedRender: renderTrace([fixtureData.orderedRenderSpan]),
		schema: schemaOutput,
	};
	return normalize(output, scopes);
}

function runBlood(input: string, output: string, env: NodeJS.ProcessEnv = {}) {
	return spawnSync(
		blood,
		["--frozen", "test", "packages/telemetry/differential_tests.blood", "--timeout", "120"],
		{
			cwd: bloodDir,
			env: { ...process.env, BLOOD_NO_VERDICT_CACHE: "1", ...env },
			encoding: "utf8",
			timeout: 420_000,
		},
	);
}

it("matches the reference memory recorder, metrics, store queries and renderer", async () => {
	const folder = mkdtempSync(join(tmpdir(), "pi-telemetry-"));
	folders.push(folder);
	const input = join(folder, "fixture.json");
	const output = join(folder, "output.json");
	const fixtureData = fixture();
	const clock = { ns: 0 };
	vi.spyOn(Date, "now").mockImplementation(() => Math.floor(clock.ns / 1_000_000));
	vi.spyOn(performance, "now").mockImplementation(() => clock.ns / 1_000_000);
	const expected = await reference(fixtureData, clock);
	// JSON drops undefined properties; map them to null for Blood only, while the reference sees undefined.
	const inputText = JSON.stringify(fixtureData, (_key, value) => (value === undefined ? null : value));
	expect(inputText).toContain('"ignored":null');
	writeFileSync(input, inputText);
	const result = runBlood(input, output, {
		PI_TELEMETRY_DIFF_INPUT: input,
		PI_TELEMETRY_DIFF_OUTPUT: output,
	});
	expect(result.status, result.stderr || result.stdout || result.error?.message).toBe(0);
	expect(JSON.parse(readFileSync(output, "utf8"))).toEqual(JSON.parse(JSON.stringify(expected)));
}, 450_000);

it("fails when only part of the differential fixture environment is set", () => {
	const folder = mkdtempSync(join(tmpdir(), "pi-telemetry-"));
	folders.push(folder);
	const input = join(folder, "fixture.json");
	writeFileSync(input, "{}");
	const result = runBlood(input, join(folder, "output.json"), {
		PI_TELEMETRY_DIFF_INPUT: input,
		PI_TELEMETRY_DIFF_OUTPUT: "",
	});
	expect(result.status, result.stderr || result.stdout).not.toBe(0);
}, 450_000);
