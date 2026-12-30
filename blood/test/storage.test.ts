// The reference suite only drives the protocol. All record and delta operations
// under test run in the native Blood process.
import { spawn } from "node:child_process";
import { once } from "node:events";
import { appendFile, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { applyImmutable, decoder, diffRevisions, encoder, type JsonValue, type Op, type WireOp } from "../../packages/chord/src/delta/index.ts";
import { BACKGROUND_CONTEXT } from "../../packages/chord/src/context/index.ts";
import { idFromNumber } from "../../packages/durable/src/ids.ts";
import { DatabaseSync } from "node:sqlite";
import { applySqliteMigrations, SQLITE_MIGRATIONS } from "../../packages/durable/src/storage/sqlite/migrations.ts";
import { openNodeSqliteDatabase, openNodeSqliteStorage } from "../../packages/durable/src/storage/sqlite/node.ts";
import { openNodeJsonlStorage } from "../../packages/durable/src/storage/jsonl/node.ts";
import { commitWrites } from "../../packages/durable/src/testing/commit-writes.ts";
import { registerStorageConformance } from "../../packages/durable/src/testing/runner.ts";
import type { DocumentId, Seq, Storage } from "../../packages/durable/src/types.ts";

const program = fileURLToPath(new URL(process.platform === "win32" ? "../bin/pi-store.exe" : "../bin/pi-store", import.meta.url));

class Peer {
	readonly child = spawn(program, [], { stdio: ["pipe", "pipe", "inherit"] });
	readonly stopped = once(this.child, "exit");
	readonly replies: Array<{ resolve(value: unknown): void; reject(e: Error): void }> = [];

	constructor() {
		createInterface({ input: this.child.stdout }).on("line", (line) => {
			const item = this.replies.shift();
			if (!item) throw new Error("Unsolicited message");
			const reply = JSON.parse(line) as { error?: string; value?: unknown };
			if (reply.error) item.reject(new Error(reply.error));
			else item.resolve(reply.value ?? undefined);
		});
		this.child.stdout.on("end", () => {
			for (const pending of this.replies.splice(0)) pending.reject(new Error("Unexpected EOF"));
		});
	}

	send<T>(method: string, ...args: unknown[]): Promise<T> {
		return new Promise((resolve, reject) => {
			this.replies.push({ resolve: (value) => resolve(value as T), reject });
			this.child.stdin.write(JSON.stringify({ method, args }) + "\n");
		});
	}

	async finish() {
		this.child.stdin.end();
		const [code] = await this.stopped;
		expect(code).toBe(0);
	}

	storage(): Storage {
		return {
			commit: async (batches, receive) => {
				const r = await this.send<{ seqs: Seq[]; stored: number; kind: string; refused: string }>("commit", batches);
				for (const [i, seq] of r.seqs.entries()) receive(i, seq);
				if (r.kind === "refused") return { kind: "refused", stored: r.stored, refused: new Error(r.refused) };
				return { kind: "stored", stored: r.stored };
			},
			mintId: () => this.send("mintId"),
			conversation: (id) => this.send("conversation", id),
			entry: (id: number, second: unknown) => this.send("entry", id, typeof second === "number" ? second : undefined),
			findLatestHeadMarker: (id, to) => this.send("findLatestHeadMarker", id, to),
			task: (id) => this.send("task", id),
			submission: (id) => this.send("submission", id),
			submissionByRequest: (id, key) => this.send("submissionByRequest", id, key),
			findDocument: (addr, at) => this.send("findDocument", addr, at),
			document: (id, at) => this.send("document", id, at),
			scanConversations: (query, limit, cursor) => this.send("scanConversations", query, limit, cursor),
			scanEntries: (query, limit, cursor) => this.send("scanEntries", query, limit, cursor),
			scanDocuments: (query, limit, cursor) => this.send("scanDocuments", query, limit, cursor),
			scanSubmissions: (query, limit, cursor) => this.send("scanSubmissions", query, limit, cursor),
			scanTasks: (query, limit, cursor) => this.send("scanTasks", query, limit, cursor),
			close: () => this.send("close"),
		};
	}
}

for (const backend of ["memory", "jsonl", "sqlite"]) {
	registerStorageConformance({ describe, expect, it }, "Blood " + backend, async (use) => {
		const peer = new Peer();
		const folder = await mkdtemp(join(tmpdir(), "pi-blood-storage-"));
		try {
			if (backend !== "memory") await peer.send("open", backend, backend === "sqlite" ? join(folder, "storage.db") : folder);
			await use(peer.storage());
		} finally {
			await peer.finish();
			await rm(folder, { recursive: true, force: true });
		}
	});
}

it("recovers JSONL sidecars across both implementations and refuses missing committed data", async () => {
	const folder = await mkdtemp(join(tmpdir(), "pi-journal-"));
	const peer = new Peer();
	const dir = join(folder, "records");
	const main = join(dir, "main.jsonl");
	const doc = join(dir, "doc-2.jsonl");
	const id = idFromNumber<DocumentId>(2);
	const record = { id, kind: "sample", scope: { kind: "session" } };
	const base = (n: number) => ({ kind: "base", version: 1, value: { n } });
	try {
		await peer.send("open", "jsonl", dir, { fsync: true });
		expect(await peer.send("commit", [
			[{ type: "document.create", record, content: base(1) }],
			[{ type: "document.change", id, content: base(2) }],
		])).toMatchObject({ stored: 2 });
		await peer.send("close");
		expect((await readFile(doc, "utf8")).trim().split("\n")).toHaveLength(1);
		const reference = await openNodeJsonlStorage(dir, BACKGROUND_CONTEXT);
		try {
			expect((await reference.document(id, "current", BACKGROUND_CONTEXT))?.value).toEqual({ n: 2 });
			await commitWrites(reference, [{
				type: "document.change", id, content: { kind: "delta", version: 1, ops: [["s", ["n"], 3]] },
			}], BACKGROUND_CONTEXT);
		} finally {
			await reference.close(BACKGROUND_CONTEXT);
		}
		const confirmed = await readFile(main);
		const before = await readFile(doc);
		const extra = { type: "record", format: 1, seq: 4, ordinal: 0, payload: { type: "document", id, content: base(99) } };
		await appendFile(doc, JSON.stringify(extra) + "\n{");
		await appendFile(main, '{"format":');
		await peer.send("open", "jsonl", dir, { readOnly: true });
		expect(await peer.send("document", id, "current")).toMatchObject({ value: { n: 3 } });
		await expect(peer.send("commit", [[{ type: "document.retire", id }]])).rejects.toThrow("read-only");
		expect((await readFile(main)).length).toBeGreaterThan(confirmed.length);
		await peer.send("open", "jsonl", dir);
		expect(await readFile(main)).toEqual(confirmed);
		expect(await readFile(doc)).toEqual(before);
		expect(await peer.send("document", id, "current")).toMatchObject({ value: { n: 3 }, deltasSinceBase: 1 });
		await peer.send("close");
		await writeFile(doc, "");
		await expect(peer.send("open", "jsonl", dir)).rejects.toThrow("Missing confirmed");
	} finally {
		await peer.finish();
		await rm(folder, { recursive: true, force: true });
	}
});

it("exchanges prefixed SQLite tables with Pi and refuses a future schema", async () => {
	const folder = await mkdtemp(join(tmpdir(), "pi-sqlite-"));
	const path = join(folder, "store.db");
	const options = { prefix: "session_" };
	const id = idFromNumber<DocumentId>(2);
	const record = { id, kind: "prefs", scope: { kind: "session" } };
	const first = new Peer();
	try {
		try {
			await expect(first.send("open", "sqlite", path, { prefix: "sqlite_x" })).rejects.toThrow("prefix");
			await first.send("open", "sqlite", path, options);
			expect(await first.send("commit", [[
				{ type: "conversation", value: { id: 1 } },
				{ type: "document.create", record, content: { kind: "base", version: 1, value: { notes: "from Blood" } } },
			]])).toMatchObject({ stored: 1 });
		} finally {
			await first.finish();
		}
		const reference = await openNodeSqliteStorage(path, options);
		try {
			expect((await reference.document(id, "current", BACKGROUND_CONTEXT))?.value).toEqual({ notes: "from Blood" });
			await commitWrites(reference, [{
				type: "document.change", id, content: { kind: "delta", version: 1, ops: [["a", ["notes"], " and Pi"]] },
			}], BACKGROUND_CONTEXT);
		} finally {
			await reference.close(BACKGROUND_CONTEXT);
		}
		const second = new Peer();
		try {
			await second.send("open", "sqlite", path, options);
			expect(await second.send("document", id, "current")).toMatchObject({ value: { notes: "from Blood and Pi" }, deltasSinceBase: 1 });
			expect(await second.send("mintId")).toBe(3);
		} finally {
			await second.finish();
		}
		const db = new DatabaseSync(path);
		try {
			expect(db.prepare("PRAGMA integrity_check").get()?.integrity_check).toBe("ok");
			db.exec("UPDATE session_durable_schema SET version=99");
		} finally {
			db.close();
		}
		const third = new Peer();
		try {
			await expect(third.send("open", "sqlite", path, options)).rejects.toThrow("newer");
		} finally {
			await third.finish();
		}
	} finally {
		await rm(folder, { recursive: true, force: true });
	}
});

it("migrates an existing Durable v1 database and preserves the task identity", async () => {
	const folder = await mkdtemp(join(tmpdir(), "pi-v1-"));
	const path = join(folder, "records.db");
	const peer = new Peer();
	const task = { id: 2, conversationId: 1, kind: "spare/task", version: 1, input: null, background: false, abortRequested: false, state: { status: "pending" } };
	try {
		const before = await openNodeSqliteDatabase(path);
		try {
			await applySqliteMigrations(before, SQLITE_MIGRATIONS.slice(0, 1));
			await before.run("INSERT INTO tasks VALUES (2,1,?,'pending',0,0,?)", JSON.stringify(task.kind), JSON.stringify(task));
			await before.run("INSERT INTO record_ids VALUES (2,'task')");
			await before.run("UPDATE durable_metadata SET next_id='3',next_seq=2");
		} finally {
			await before.close();
		}
		await peer.send("open", "sqlite", path);
		expect(await peer.send("task", 2)).toEqual(task);
		const asleep = { ...task, state: { status: "sleeping", until: 1870000000000 } };
		expect(await peer.send("commit", [[{ type: "task", value: asleep }]])).toMatchObject({ stored: 1 });
		await peer.send("close");
		const after = new DatabaseSync(path);
		try {
			expect(after.prepare("SELECT version FROM durable_schema").get()?.version).toBe(3);
			expect(after.prepare("SELECT kind,status FROM tasks").get()).toMatchObject({ kind: task.kind, status: "sleeping" });
		} finally {
			after.close();
		}
	} finally {
		await peer.finish();
		await rm(folder, { recursive: true, force: true });
	}
});

it("Chord Delta and Blood can replay each other's streams and reset dictionaries", async () => {
	const peer = new Peer();
	const receive = decoder();
	const send = encoder();
	let value: JsonValue = { n: 0, t: "", a: [] };
	try {
		for (let i = 1; i <= 150; i++) {
			const next: JsonValue = i % 47 === 0 ? 5 : {
				n: i,
				t: "中𐐷".repeat(i % 17) + "message " + i,
				a: Array.from({ length: i % 13 }, (_, j) => (i + j) % 23),
				b: [{ item: i % 5 }, { item: 2 }],
			};
			const actual = await peer.send<{ ops: Op[]; wire: WireOp[] }>("delta", value, next);
			expect(applyImmutable(value, actual.ops)).toEqual(next);
			expect(receive.decode(actual.wire)).toEqual(actual.ops);
			const wire = send.encode(diffRevisions(value, next));
			expect(await peer.send("replicate", value, wire)).toEqual(next);
			value = next;
		}
	} finally {
		await peer.finish();
	}
});
