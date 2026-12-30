// Contract fingerprints, identity keys and admission grants have to match Pi before hosts can bind.
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import {
	arr,
	bool,
	byEq,
	byPrefix,
	bytes,
	cached,
	cachedFacts,
	event,
	evolve,
	hostKind,
	int,
	keyed,
	local,
	method,
	obj,
	oneOf,
	opt,
	ordered,
	queries,
	remote,
	str,
	tickMapping,
	whileFollowed,
} from "../../packages/chord/src/contracts/index.ts";
import {
	currentVersion,
	grantedAt,
	grantedMembers,
	grantIndexes,
	memberOrder,
	versionAt,
} from "../../packages/chord/src/contracts/internal.ts";
import { joinKey } from "../../packages/chord/src/contracts/params.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-chord.exe" : "pi-chord");

function describe(kind: "local" | "remote", definition: object, options = {}) {
	return JSON.parse(
		execFileSync(exe, ["contract"], {
			input: JSON.stringify({ name: "test.records", kind, definition, ...options }),
			encoding: "utf8",
			timeout: 5000,
		}),
	);
}

const row = obj({ id: str(), revision: int(), title: str(), archived: bool(), comments: opt(arr(str())) });
const empty = obj({});

it("uses the current version's fingerprint and member order for every visible set", () => {
	const server = hostKind("server");
	const params = { room: str(), mode: oneOf("user", "guest"), seq: int() };
	const args = obj({ input: bytes({ min: 1 }), options: opt(obj({ raw: bool() })) });
	const result = obj({ value: int() });
	const edit = method(args, result);
	const label = { namespace: "access", key: "write", params: ["ø"] };
	const definition = {
		version: 7,
		params,
		state: { rows: arr(row), details: str(), position: int(), alphabet: str() },
		followed: ["rows"],
		methods: { edit: { args, result }, close: {}, clear: { args: empty } },
		events: { touched: str() },
		ticks: { change: { label, gives: ["touched", "edit"] }, all: { gives: ["change", "details", "clear"] }, own: {} },
	};
	const contract = remote("test.records", {
		version: 7,
		params,
		hostAddress: () => server({}),
		state: { ...definition.state, rows: whileFollowed(arr(row)) },
		methods: { edit, close: method(), clear: method(empty) },
		events: definition.events,
		ticks: { change: { label, gives: ["touched", "edit"] }, all: { gives: ["change", "details", "clear"] }, own: {} },
	});
	const version = currentVersion(contract);
	const values = { seq: -2, mode: "user", room: "α|β\\field" };
	const key = joinKey([values.room, values.mode, String(values.seq)]);
	const principalKey = "profile|editor";
	for (const granted of [[], ["change"], ["all", "own"]]) {
		const names = new Set(
			granted.flatMap((name) => {
				const tick = version.ticks.find((tick) => tick.name === name)!;
				return [...tick.closure, ...tick.members];
			}),
		);
		const actual = describe("remote", definition, { granted, params: values, principalKey });
		expect(actual).toEqual({
			name: "test.records",
			version: 7,
			fingerprint: version.fingerprint,
			key,
			identity: joinKey(["test.records", key, principalKey]),
			granted: [...names].sort(),
			indexes: grantIndexes(contract, 7, names),
			...memberOrder(grantedMembers(version, names)),
		});
	}
});

it("matches local queries, ordered rows, keyed state, cached facts and event schemas", () => {
	const owner = hostKind("session", { id: str() });
	const args = { byOwner: obj({ id: str() }) };
	const order = { key: ["id"], order: ["revision"], direction: "desc" } as const;
	const facts = cachedFacts({
		data: {
			row,
			key: ["id"],
			where: { archived: false },
			indexes: { available: byEq("archived"), path: byPrefix("title", { eq: ["revision"] }) },
			ordered: { newest: { by: byEq("archived"), order: ["revision"] } },
		},
	});
	const contract = local("test.records", {
		version: 1,
		params: {},
		members: {
			current: keyed(row, owner),
			all: queries(row, args),
			history: ordered(row, order),
			touched: event(str()),
			clear: method(),
			cache: cached(facts),
		},
	});
	const actual = describe("local", {
		version: 1,
		params: {},
		keyed: { current: { item: row, key: "session" } },
		ordered: { history: { item: row, ...order } },
		queries: { all: { item: row, args } },
		events: { touched: str() },
		methods: { clear: {} },
		cached: {
			cache: {
				data: {
					row,
					key: ["id"],
					where: { archived: false },
					indexes: { available: { eq: ["archived"] }, path: { prefix: "title", eq: ["revision"] } },
					ordered: { newest: { by: { eq: ["archived"] }, order: ["revision"] } },
				},
			},
		},
	});
	const version = currentVersion(contract);
	expect(actual.fingerprint).toEqual(version.fingerprint);
	expect(actual).toMatchObject(memberOrder(version.members));
});

it("projects a split, rename and removal back onto each original caller of the type", () => {
	const server = hostKind("server");
	const v1 = remote("test.records", {
		version: 1,
		params: {},
		hostAddress: () => server({}),
		methods: { update: method(), clear: method() },
		ticks: { edit: { gives: ["update", "clear"] }, owner: { gives: ["edit"] } },
	});
	const v2 = evolve(v1, (e) => e.renameTick("edit", "write"));
	const v3 = evolve(v2, (e) =>
		e.splitTick("write", { editRows: { gives: ["update"] }, clearRows: { gives: ["clear"] } }),
	);
	const now = evolve(v3, (e) => e.removeMethod("clear"));
	const def = {
		version: 1,
		params: {},
		methods: { update: {}, clear: {} },
		ticks: { edit: { gives: ["update", "clear"] }, owner: { gives: ["edit"] } },
	};
	const history = [
		[{ op: "renameTick", name: "edit", value: "write" }],
		[{ op: "splitTick", name: "write", value: { editRows: { gives: ["update"] }, clearRows: { gives: ["clear"] } } }],
		[{ op: "remove", name: "clear" }],
	];
	for (const version of [1, 2, 3, 4]) {
		const old = versionAt(now, version)!;
		for (const granted of [["editRows"], ["editRows", "clearRows"], ["owner"]]) {
			const actual = describe("remote", def, { history, version, granted });
			const names = new Set(
				granted.flatMap((name) => {
					const tick = currentVersion(now).ticks.find((t) => t.name === name)!;
					return [...tick.closure, ...tick.members];
				}),
			);
			const mapped = grantedAt(now, version, names);
			expect(actual).toMatchObject({
				version,
				current: 4,
				fingerprint: old.fingerprint,
				granted: [...mapped].sort(),
				indexes: grantIndexes(now, version, names),
				ticks: Object.fromEntries(tickMapping(now, version)!),
				...memberOrder(grantedMembers(old, mapped)),
			});
		}
	}
});
