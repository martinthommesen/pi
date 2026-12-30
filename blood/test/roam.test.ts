// Exercise Roam through the existing Chord host and preference contract, including a process restart.
// The adapter only splits complete binary messages on a pair of OS pipes.

import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { it } from "node:test";
import { MyPreferences } from "../../apps/roam/plugins/preferences/contract.ts";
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
