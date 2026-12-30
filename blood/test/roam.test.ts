// Exercise Roam through the existing Chord host and preference contract, including a process restart.
// The adapter only splits complete binary messages on a pair of OS pipes.

import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { it } from "node:test";
import { Project } from "../../apps/roam/plugins/coding/contract.ts";
import { MyPreferences } from "../../apps/roam/plugins/preferences/contract.ts";
import { AgentKind, SessionDefaultsKind, SessionWorkspace } from "../../apps/roam/plugins/sessions/contract.ts";
import { Me, NO_KIND, PI_WORKSPACE, ThingsList, Workspace, withTicks } from "../../apps/roam/src/api/v1/index.ts";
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
