// Exercise both sides of the local command channel with the reference client and server.
import assert from "node:assert/strict";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { chmodSync, mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { it } from "node:test";
import { promisify } from "node:util";
import { askServer, serverSocket, takeSocket } from "../../apps/roam/src/local-socket.ts";
import { BACKGROUND_CONTEXT } from "../../packages/chord/src/context/index.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-roam.exe" : "pi-roam");
const run = promisify(execFile);

it("answers the original command client and redeems a CLI owner link once", { timeout: 35000 }, async (t) => {
	const dir = realpathSync(mkdtempSync(join(tmpdir(), "roam-command-")));
	const args = ["--dir", dir, "--public-host", "Pi.Example.com:08443"];
	const child = spawn(exe, ["server", "--stdio", "--http", ...args], { signal: t.signal });
	const closed = once(child, "close");
	const lines = createInterface({ input: child.stderr });
	try {
		let origin = "";
		const log: string[] = [];
		for await (const line of lines) {
			log.push(line);
			const found = /^pi-roam: listening (http:\/\/127\.0\.0\.1:\d+)$/.exec(line);
			if (found) {
				origin = found[1]!;
				break;
			}
		}
		assert.ok(origin, log.join("\n"));
		const state = await askServer(dir, { kind: "status" }, 5000);
		assert.ok(state.kind === "answered" && state.answer.kind === "running");
		const { pid, port, publicHosts, startedAt } = state.answer;
		assert.equal(pid, child.pid);
		assert.equal(origin, `http://127.0.0.1:${port}`);
		assert.deepEqual(publicHosts, ["pi.example.com:8443"]);
		const { stdout } = await run(exe, ["status", "--dir", dir], { signal: t.signal });
		assert.ok(stdout.includes(`  started         ${new Date(startedAt).toISOString()}`), stdout);
		for (const host of ["localhost", "127.1", "0", "user@something.invalid"]) {
			await assert.rejects(run(exe, ["login", "--link", "--dir", dir, "--public-host", host], { signal: t.signal }), {
				code: 2,
				stdout: "",
			});
		}
		assert.deepEqual(await askServer(dir, { kind: "command", name: "absent" }, 5000), {
			kind: "answered",
			answer: { kind: "unknown", name: "absent" },
		});
		const first = await askServer(dir, { kind: "command", name: "owner-link" }, 5000);
		assert.ok(first.kind === "answered" && first.answer.kind === "answer" && typeof first.answer.value === "string");
		const login = await run(exe, ["login", "--link", ...args], { signal: t.signal });
		const [open, proxy, again] = login.stdout.trim().split(/\r?\n/);
		assert.ok(open?.startsWith(`Open ${origin}/_pi-roam/sign-in/owner/#`));
		const link = new URL(open.slice(5));
		assert.equal(proxy, `or through the proxy: https://pi.example.com:8443${link.pathname}${link.hash}`);
		assert.equal(again, `It works once, for 10 minutes. \`pi-roam login --dir ${JSON.stringify(dir)}\` makes a new one.`);
		const redeem = (url: URL) =>
			fetch(`${origin}${link.pathname}`, {
				method: "POST",
				headers: { "content-type": "application/json", origin },
				body: JSON.stringify({ token: url.hash.slice(1) }),
			});
		assert.equal((await redeem(new URL(first.answer.value))).status, 403);
		assert.equal((await redeem(link)).status, 200);
		assert.equal((await redeem(link)).status, 403);
		assert.deepEqual(await askServer(dir, { kind: "command", name: "stop" }, 5000), {
			kind: "answered",
			answer: { kind: "answer", value: "stopping" },
		});
		assert.deepEqual(await closed, [0, null]);
		assert.deepEqual(await askServer(dir, { kind: "status" }, 5000), { kind: "none" });
	} finally {
		lines.close();
		child.stdin.end();
		await closed;
		rmSync(dir, { recursive: true, force: true });
	}
});

it("refuses to start in the home directory, and leaves a non-private directory alone on status", {
	skip: process.platform === "win32",
	timeout: 15000,
}, async (t) => {
	const dir = realpathSync(mkdtempSync(join(tmpdir(), "roam-private-")));
	try {
		chmodSync(dir, 0o755);
		await assert.rejects(
			run(exe, ["server", "--stdio", "--http", "--dir", dir], {
				env: { ...process.env, HOME: dir },
				signal: t.signal,
			}),
			{ code: 1, stdout: "", stderr: `pi-roam: the directory ${dir} must be a directory of Pi Roam's own\n` },
		);
		await assert.rejects(run(exe, ["status", "--dir", dir], { signal: t.signal }), {
			code: 1,
			stdout: "",
			stderr: `pi-roam: the data directory ${dir} is not private (mode 755; Pi Roam makes it 0700 at every start)\n`,
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("asks a reference holder for a link and reports its refusal", { timeout: 15000 }, async (t) => {
	const dir = realpathSync(mkdtempSync(join(tmpdir(), "roam-holder-")));
	const requests: unknown[] = [];
	try {
		const held = await takeSocket(serverSocket(dir), BACKGROUND_CONTEXT, async (request) => {
			requests.push(request);
			if (requests.length === 1) {
				return {
					kind: "running", pid: process.pid, workers: [], port: 8799, host: "127.0.0.1",
					publicHosts: [], version: "fixture", build: null, startedAt: Date.now(),
					applying: null, failedStarts: [], failing: [],
				};
			}
			return { kind: "failed", error: "pi-roam: owner links are disabled" };
		});
		assert.equal(held.kind, "taken");
		try {
			await assert.rejects(run(exe, ["login", "--link", "--dir", dir], { signal: t.signal }), {
				code: 1,
				stderr: "pi-roam: owner links are disabled\n",
			});
			assert.deepEqual(requests, [{ kind: "status" }, { kind: "command", name: "owner-link" }]);
		} finally {
			await held.socket.release();
		}
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});
