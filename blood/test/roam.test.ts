// Exercise Roam through the existing Chord host and preference contract, including a process restart.
// The adapter only splits complete binary messages on a pair of OS pipes.

import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { it } from "node:test";
import { Project } from "../../apps/roam/plugins/coding/contract.ts";
import { DocumentKind } from "../../apps/roam/plugins/markdown-documents/contract.ts";
import { MyPreferences } from "../../apps/roam/plugins/preferences/contract.ts";
import {
	AgentKind,
	ConversationChoice,
	ROOT_MAIN,
	SessionDefaultsKind,
	SessionHere,
	SessionPresence,
	SessionWorkspace,
} from "../../apps/roam/plugins/sessions/contract.ts";
import { RecentFolders } from "../../apps/roam/plugins/sessions/own.ts";
import {
	Me,
	NO_KIND,
	PI_WORKSPACE,
	sessionOf,
	type ThingId,
	ThingsList,
	Workspace,
	type WorkspaceId,
	withTicks,
} from "../../apps/roam/src/api/v1/index.ts";
import { TextClient } from "../../apps/roam/src/things/text-client.ts";
import { changeOf } from "../../apps/roam/src/things/text-mutations.ts";
import { BACKGROUND_CONTEXT as context } from "../../packages/chord/src/context/index.ts";
import { createHost, type Host } from "../../packages/chord/src/host/index.ts";
import { LinkEnd } from "../../packages/chord/src/link/link.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-roam.exe" : "pi-roam");

class Pipe extends LinkEnd {
	readonly process;
	readonly exit;
	error = "";

	constructor(dir: string) {
		super();
		const child = spawn(exe, ["server", "--stdio", "--dir", dir], { stdio: "pipe" });
		this.process = child;
		this.exit = once(child, "close");
		let buffer = Buffer.alloc(0);
		child.stdout.on("data", (chunk: Buffer) => {
			buffer = Buffer.concat([buffer, chunk]);
			while (buffer.length >= 4) {
				const end = 4 + buffer.readUInt32BE();
				if (buffer.length < end) return;
				const frame = buffer.subarray(4, end);
				buffer = buffer.subarray(end);
				this.deliver(frame);
			}
		});
		child.stderr.setEncoding("utf8").on("data", (text) => {
			this.error += text;
		});
		child.once("close", () => this.ended());
	}

	send(message: Uint8Array) {
		if (this.closed) return;
		const size = Buffer.alloc(4);
		size.writeUInt32BE(message.byteLength);
		this.process.stdin.write(Buffer.concat([size, message]));
	}

	close() {
		this.process.stdin.end();
		this.ended();
	}
}

async function run(dir: string, test: (host: Host) => Promise<void>) {
	const errors: unknown[] = [];
	const client = createHost({ onError: (e) => errors.push(e), readyTimeout: 5000 });
	const pipe = new Pipe(dir);
	try {
		await client.load([], context);
		client.connect(pipe, { principal: { kind: "server" } }, context);
		await test(client);
	} finally {
		await client.close(context);
		pipe.close();
		assert.equal((await pipe.exit)[0], 0, pipe.error);
	}
	assert.deepEqual(errors, []);
}

it(
	"binds Pi's own preference object, rejects invalid writes, and persists across restarts",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam blood-"));
		try {
			const paths = JSON.parse(execFileSync(exe, ["paths", "--dir", dir, "--json"], { encoding: "utf8" }));
			assert.deepEqual(paths, {
				config: dir,
				plugins: [join(dir, "plugins")],
				data: dir,
				state: dir,
				cache: join(dir, "cache"),
				log: join(dir, "logs", "server.log"),
				sources: join(dir, "plugin-sources"),
				copies: join(dir, "plugin-copies"),
			});
			const params = { key: "pi.chrome.theme" };
			await run(dir, async (client) => {
				const theme = await client.get(MyPreferences, params, context);
				assert.deepEqual(theme.current.value, { version: 1, value: "system" });
				await assert.rejects(theme.set({ version: 1, value: "purple" }, context), {
					code: "invalid",
					reason: "args",
				});
				await theme.set({ version: 1, value: "dark" }, context);
				assert.deepEqual(theme.current.value, { version: 1, value: "dark" });
				theme.release();
			});
			await run(dir, async (client) => {
				const theme = await client.get(MyPreferences, params, context);
				assert.deepEqual(theme.current.value, { version: 1, value: "dark" });
				const missing = await client.get(MyPreferences, { key: "plugin.withdrawn" }, context);
				assert.deepEqual(missing.current.value, { version: 0, value: null });
				missing.release();
				theme.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it(
	"publishes a project, session, and fixed things to the original Roam contracts before each reply",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-project-"));
		try {
			await run(dir, async (client) => {
				const me = await client.get(Me, {}, context);
				assert.deepEqual(me.me.value, { kind: "person", person: "local", name: "Owner", owner: true });
				const root = withTicks(
					await client.get(Workspace, { workspace: PI_WORKSPACE }, context, { follow: "all" }),
					"make",
					"move",
					"present",
				);
				assert.ok(root);
				assert.equal(root.info.value.name, "Root");
				assert.equal(root.children.value.rows.length, 0);
				assert.ok(root.makes.value.includes(Project.name));
				const project = await root.makeWorkspace(
					{ kind: Project.name, name: "My project", input: { folder: dir } },
					context,
				);
				assert.equal(root.children.value.rows[0]?.workspace, project.workspace);
				const here = withTicks(
					await client.get(Workspace, project, context, { follow: ["children"] }),
					"make",
					"rename",
				);
				assert.ok(here);
				const session = await here.makeWorkspace(
					{ kind: SessionWorkspace.name, name: "Debug", input: {} },
					context,
				);
				assert.equal(here.children.value.rows[0]?.workspace, session.workspace);
				const things = await client.get(ThingsList, { ...session, from: "here", kind: NO_KIND }, context, {
					follow: "all",
				});
				assert.deepEqual(
					things.list.value.rows.map((row) => [row.kind, row.name, row.fixed]),
					[[AgentKind.name, "Agent", true]],
				);
				const inherited = await client.get(
					ThingsList,
					{ ...session, from: "above", kind: SessionDefaultsKind.name },
					context,
					{ follow: "all" },
				);
				assert.equal(inherited.list.value.rows.length, 1);
				const settings = withTicks(
					await client.get(
						SessionDefaultsKind.contract,
						{ ...session, thing: inherited.list.value.rows[0]!.thing },
						context,
					),
					"read",
				);
				assert.ok(settings);
				const location = settings.defaults.value.location;
				assert.equal(location?.kind, "folder");
				assert.equal(location.location.folder, dir);
				settings.release();
				inherited.release();
				things.release();
				await here.setName({ name: "Renamed" }, context);
				assert.equal(root.children.value.rows[0]?.name, "Renamed");
				here.release();
				await root.archiveWorkspace({ ...project, archived: true }, context);
				assert.equal(root.children.value.rows.length, 0);
				await root.archiveWorkspace({ ...project, archived: false }, context);
				assert.equal(root.children.value.rows[0]?.name, "Renamed");
				root.release();
				me.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it(
	"merges two live Pi TextClients and preserves their batch receipts across a process restart",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-text-"));
		try {
			let saved: { workspace: WorkspaceId; thing: ThingId; client: number; markdown: string } | undefined;
			await run(dir, async (client) => {
				const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
				assert.ok(root);
				const workspace = root.info.value.workspace;
				const initial = "Body 𐐀 text";
				const { thing } = await root.makeThing(
					{ kind: DocumentKind.name, name: "Draft", input: { markdown: initial } },
					context,
				);
				const doc = withTicks(await client.get(DocumentKind.contract, { workspace, thing }, context), "write");
				assert.ok(doc);
				const a = new TextClient(await doc.textOpen({}, context));
				const b = new TextClient(await doc.textOpen({}, context));
				a.edit(changeOf(initial, `Title\n${initial}`));
				b.edit(changeOf(initial, `${initial} and more`));
				const first = a.send();
				const second = b.send();
				assert.ok(first && second);
				assert.deepEqual(await doc.textEdit(first, context), { kind: "applied" });
				assert.deepEqual(await doc.textEdit(first, context), { kind: "applied" });
				assert.deepEqual(await doc.textEdit(second, context), { kind: "applied" });
				a.answered(first.seq);
				b.answered(second.seq);
				for (const viewer of [a, b]) {
					assert.equal(viewer.receive(doc.text.value).kind, "changes");
					assert.equal(viewer.text.toString(), `Title\n${initial} and more`);
					assert.equal(viewer.pending, false);
				}
				await doc.edit(
					{
						edits: [
							{ old: "Body", new: "Editing" },
							{ old: "more", new: "notes" },
						],
					},
					context,
				);
				await assert.rejects(
					doc.edit(
						{
							edits: [
								{ old: "Editing", new: "Lost" },
								{ old: "missing", new: "x" },
							],
						},
						context,
					),
				);
				assert.equal(a.receive(doc.text.value).kind, "changes");
				const markdown = a.text.toString();
				assert.equal(markdown, "Title\nEditing 𐐀 text and notes");
				assert.deepEqual(await doc.readText({}, context), { markdown });
				const snap = await doc.textOpen({ client: a.client }, context);
				assert.deepEqual(new TextClient(snap).ids.saveCompact(), a.ids.saveCompact());
				saved = { workspace, thing, client: a.client, markdown };
				doc.release();
				root.release();
			});
			await run(dir, async (client) => {
				assert.ok(saved);
				const doc = withTicks(
					await client.get(DocumentKind.contract, { workspace: saved.workspace, thing: saved.thing }, context),
					"read",
				);
				assert.ok(doc);
				const opened = await doc.textOpen({ client: saved.client }, context);
				assert.equal(opened.taken, 1);
				assert.equal(opened.client, saved.client);
				assert.equal(opened.snapshot.text, saved.markdown);
				doc.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it(
	"keeps session choices separate from worker observations and derives presence from live holds",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-session-"));
		const folder = join(dir, "cache");
		let workspace!: WorkspaceId;
		let thing!: ThingId;
		try {
			await run(dir, async (client) => {
				const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
				assert.ok(root);
				const made = await root.makeWorkspace({ kind: SessionWorkspace.name, name: "Local", input: {} }, context);
				workspace = made.workspace;
				const session = sessionOf(workspace);
				const things = await client.get(ThingsList, { workspace, from: "here", kind: AgentKind.name }, context, {
					follow: "all",
				});
				thing = things.list.value.rows[0]!.thing;
				const a = withTicks(
					await client.get(AgentKind.contract, { workspace, thing }, context, { follow: "all" }),
					"read",
					"configure",
				);
				assert.ok(a);
				assert.equal(a.main.value, ROOT_MAIN);
				assert.equal(a.conversations.value.rows.length, 0);
				assert.deepEqual(a.settings.value.rows, []);
				const present = await client.get(SessionPresence, { session }, context);
				const here = await client.get(SessionHere, { session }, context, { follow: "all" });
				assert.equal(present.count.value, 1);
				assert.deepEqual(
					here.list.value.rows.map((p) => p.name),
					["Owner"],
				);
				const choice = await client.get(ConversationChoice, { session, conversation: ROOT_MAIN }, context);
				assert.equal(choice.archived.value, false);
				assert.equal(choice.model.value, null);
				const machine = a.location.value!.machine;
				const recent = await client.get(RecentFolders, { machine }, context, { follow: "all" });
				mkdirSync(folder, { recursive: true });
				const location = { folder, machine };
				assert.deepEqual(await a.moveLocation({ conversation: ROOT_MAIN, location }, context), location);
				assert.deepEqual(a.location.value, location);
				assert.equal(recent.folders.value.rows[0], folder);
				await a.setCompaction({ conversation: ROOT_MAIN, compaction: { enabled: false } }, context);
				assert.deepEqual(a.settings.value.rows, [
					{ conversation: ROOT_MAIN, location, compaction: { enabled: false } },
				]);
				await assert.rejects(a.moveLocation({ location: { machine, folder: join(dir, "missing") } }, context));
				assert.deepEqual(a.location.value, location);
				recent.release();
				choice.release();
				here.release();
				present.release();
				a.release();
				things.release();
				root.release();
			});
			await run(dir, async (client) => {
				const a = withTicks(
					await client.get(AgentKind.contract, { workspace, thing }, context, { follow: "all" }),
					"read",
					"configure",
				);
				assert.ok(a);
				assert.equal(a.location.value?.folder, folder);
				assert.deepEqual(a.settings.value.rows[0]?.compaction, { enabled: false });
				assert.equal(await a.moveLocation({ conversation: ROOT_MAIN, location: null }, context), null);
				assert.deepEqual(a.settings.value.rows, [{ conversation: ROOT_MAIN, compaction: { enabled: false } }]);
				a.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);
