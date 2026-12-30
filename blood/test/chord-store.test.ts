// The original Chord reader and its archive fixture exercise both sides of the on-disk boundary.
import { execFileSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { expect, it } from "vitest";
import { BACKGROUND_CONTEXT as context } from "../../packages/chord/src/context/index.ts";
import { openNodeSqliteDatabase } from "../../packages/chord/src/sqlite/node.ts";
import type { ArchivePart } from "../../packages/chord/src/store/archive.ts";
import { sqliteBackend } from "../../packages/chord/src/store/backend.ts";
import { importStore } from "../../packages/chord/src/store/import.ts";
import { encodeCursor } from "../../packages/chord/src/store/query.ts";
import { openStore } from "../../packages/chord/src/store/store.ts";
import { ArchiveTables, archiveStore, exported } from "../../packages/chord/test/support.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-chord.exe" : "pi-chord");
const run = (method: string, path: string, input = "") =>
	execFileSync(exe, [method, path], { input, encoding: "utf8", timeout: 60_000, maxBuffer: 8 * 1024 * 1024 });
const read = (path: string): ArchivePart[] =>
	run("export", path)
		.trim()
		.split("\n")
		.map((line) => JSON.parse(line));
const open = async (path: string) => openStore(sqliteBackend(await openNodeSqliteDatabase(path)), context);

it("opens Pi's SQLite store and restores all archive parts including an interrupted table migration", async () => {
	const dir = await mkdtemp(join(tmpdir(), "pi-chord-reader-"));
	try {
		const path = join(dir, "source.db");
		const source = await open(path);
		let parts: ArchivePart[];
		try {
			await archiveStore(undefined, source);
			parts = await exported(source);
		} finally {
			await source.close(context);
		}
		expect(read(path)).toEqual(parts);
		const copy = join(dir, "copy.db");
		run("import", copy, parts.map((part) => JSON.stringify(part)).join("\n"));
		expect(read(copy)).toEqual(parts);
		const reopened = await open(copy);
		try {
			expect(await exported(reopened)).toEqual(parts);
		} finally {
			await reopened.close(context);
		}
		const memo = parts.find((part) => part.kind === "document.create" && part.record.key === "a");
		if (memo?.kind !== "document.create") throw new Error("fixture lacks memo");
		const [doc] = JSON.parse(run("store", copy, JSON.stringify([{ method: "document", id: memo.record.id }])));
		expect(doc).toMatchObject({ value: { title: "a3" }, version: 1, deltasSinceBase: 2 });
	} finally {
		await rm(dir, { recursive: true, force: true });
	}
}, 120_000);

it("replays Pi’s outbox with schema changes, row stamps, document updates and a retirement", async () => {
	const dir = await mkdtemp(join(tmpdir(), "pi-chord-replay-"));
	const source = await archiveStore({ outbox: true });
	try {
		const path = join(dir, "replica.db");
		const commits = await source.outbox!.read(0, 500, context);
		expect(JSON.parse(run("store", path, JSON.stringify([{ method: "replay", commits }])))).toEqual([source.lastSeq]);
		expect(read(path)).toEqual(await exported(source));
	} finally {
		await source.close(context);
		await rm(dir, { recursive: true, force: true });
	}
}, 120_000);

it("Pi accepts native fingerprints, versioned cells, page cursors and a fresh archive", async () => {
	const dir = await mkdtemp(join(tmpdir(), "pi-chord-writer-"));
	try {
		const path = join(dir, "edits.db");
		const table = "app.store:edits";
		const columns = {
			id: { type: "str" },
			path: { type: "str" },
			at: { type: "int" },
			note: { type: "str", optional: true },
			meta: {
				type: "json",
				optional: true,
				version: 1,
				schema: {
					type: "object",
					properties: { a: { type: "integer" } },
					required: ["a"],
					additionalProperties: false,
				},
			},
		};
		const order = { columns: ["at", "id"], direction: "desc" } as const;
		const row = { id: "b", path: "src/é", at: 7, meta: { a: 3 } };
		const next = encodeCursor(table, order, [7, "b"]);
		const page = { method: "page", table, order: ["at"], desc: true, limit: 1 };
		const request = [
			{
				method: "define",
				owner: "app.store",
				table: "edits",
				definition: { version: 1, columns, key: ["id"], indexes: { by_path: ["path", "at"] } },
			},
			{
				method: "commit",
				writes: [
					{ kind: "put", table, row },
					{ kind: "put", table, row: { ...row, id: "a" } },
				],
			},
			page,
			{ ...page, after: next },
		];
		const [defined, commit, first, second] = JSON.parse(run("store", path, JSON.stringify(request)));
		expect(defined.fingerprint).toEqual(ArchiveTables.EditsV1.fingerprint);
		expect(commit.seq).toBe(2);
		expect(first).toEqual({ items: [row], next });
		expect(second).toEqual({ items: [{ ...row, id: "a" }] });
		const parts = read(path);
		const imported = await importStore(sqliteBackend(await openNodeSqliteDatabase(":memory:")), parts, context);
		try {
			expect(await exported(imported)).toEqual(parts);
		} finally {
			await imported.close(context);
		}
	} finally {
		await rm(dir, { recursive: true, force: true });
	}
}, 120_000);
