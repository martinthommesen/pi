// The original pi-env client drives both native binaries through a real PTY or ConPTY.
import { mkdtemp, mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { stripVTControlCharacters } from "node:util";
import { expect, test } from "vitest";
import { Connection } from "../../packages/env/src/connection.ts";
import { openTerminal } from "../../packages/env/src/terminal.ts";

const windows = process.platform === "win32";

async function screen(mode: string) {
	const daemon = process.env.PI_ENV_DAEMON;
	if (!daemon) throw new Error("Run this test through blood/scripts/compat.py");
	const pi = join(dirname(daemon), windows ? "pi.exe" : "pi");
	const dir = await mkdtemp(join(tmpdir(), "pi-screen-"));
	const agent = join(dir, "config");
	const sessions = join(dir, "sessions");
	const requests: string[] = [];
	const server = createServer(async (req, res) => {
		const chunks = [];
		for await (const chunk of req) chunks.push(chunk);
		requests.push(Buffer.concat(chunks).toString("utf8"));
		res.writeHead(200, { "content-type": "text/event-stream" });
		const text = requests.length === 1 ? "**FirstReply**" : "NextReply";
		for (const choice of [{ delta: { role: "assistant", content: text } }, { delta: {}, finish_reason: "stop" }]) {
			res.write("data: " + JSON.stringify({ id: "fixture", model: "echo", choices: [{ index: 0, ...choice }] }) + "\n\n");
		}
		res.end("data: [DONE]\n\n");
	});
	const connection = new Connection({ command: [daemon] });
	let bytes = Buffer.alloc(0);
	const visible = () => stripVTControlCharacters(bytes.toString("utf8")).replace(/\s+/g, " ");
	async function until(predicate: () => boolean | Promise<boolean>, message: string) {
		const deadline = Date.now() + 12000;
		while (!(await predicate())) {
			if (Date.now() > deadline) throw new Error(message + "\n" + visible().slice(-2000));
			await delay(20);
		}
	}
	try {
		await mkdir(agent);
		await mkdir(sessions);
		await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
		const fixture = {
			baseUrl: "http://127.0.0.1:" + (server.address() as AddressInfo).port + "/v1",
			api: "openai-completions",
			apiKey: "private-loopback-fixture",
			models: [{ id: "echo" }],
		};
		await writeFile(join(agent, "models.json"), JSON.stringify({ providers: { fixture } }));
		await writeFile(join(agent, "keybindings.json"), JSON.stringify({ "app.tools.expand": "ctrl+r" }));
		const tty = await openTerminal(connection, {
			cwd: dir,
			argv: [pi, "--agent-dir", agent, "--session-dir", sessions, "--session-id", mode,
				"--offline", "--model", "fixture/echo", "--tui-mode", mode],
			env: { TERM: "xterm-256color", COLORTERM: "truecolor" },
			cols: 100,
			rows: 26,
			onData(chunk) {
				bytes = Buffer.concat([bytes, chunk]);
			},
		});
		try {
			await until(() => visible().includes("Message Pi"), "No input prompt");
			expect(visible()).toContain("ctrl+r");
			tty.write("/name NativeSession\r");
			await until(() => visible().includes("NativeSession"), "Name did not update");
			tty.resize(83, 19);
			tty.write(windows ? "hello from console\r" : "\x1b[200~hello 世界\nsecond line\x1b[201~\r");
			await until(() => visible().includes("FirstReply"), "No streamed response");
			expect(requests[0]).toContain(windows ? "hello from console" : "hello 世界\\nsecond line");
			const [file] = await readdir(sessions);
			const history = () => readFile(join(sessions, file), "utf8");
			await until(async () => (await history()).includes("FirstReply"), "Assistant message was not saved");
			tty.write("!!echo private-shell-output\r");
			await until(async () => (await history()).includes('"excludeFromContext":true'), "Shell output was not recorded");
			tty.write("another turn\r");
			await until(async () => (await history()).includes("NextReply"), "Second turn did not finish");
			expect(requests[1]).toContain("FirstReply");
			expect(requests[1]).not.toContain("private-shell-output");
			tty.write("/quit\r");
			expect(await tty.exited).toBe(0);
			expect(visible()).toContain("Resume with pi --session " + mode);
			expect(visible()).not.toContain("private-loopback-fixture");
			if (!windows && mode === "fullscreen") {
				expect(bytes.toString()).toContain("\x1b[?1049h");
				expect(bytes.toString()).toContain("\x1b[?1049l");
			}
		} finally {
			tty.close();
		}
	} finally {
		server.closeAllConnections();
		server.close();
		await connection.close();
		await rm(dir, { recursive: true, force: true, maxRetries: 5 });
	}
}

test("interactive fullscreen session via the native daemon", () => screen("fullscreen"), 60000);
test("interactive regular session via the native daemon", () => screen("regular"), 60000);
