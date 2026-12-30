// The native Blood daemon keeps detached terminals across connections through the reference client.
import { spawn } from "node:child_process";
import { mkdtempSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { Connection, RemoteError } from "../../packages/env/src/connection.ts";
import {
	attachTerminal,
	closeTerminal,
	listTerminals,
	openTerminal,
	type TerminalOptions,
} from "../../packages/env/src/terminal.ts";

const windows = process.platform === "win32";
const daemon = process.env.PI_ENV_DAEMON;
if (!daemon) throw new Error("Run this test with PI_ENV_DAEMON naming the built pi-env binary");

interface Place {
	tmpdir: string;
	scopes: Set<string>;
}

const places: Place[] = [];
const connections: Connection[] = [];

afterEach(async () => {
	for (const place of places.splice(0)) {
		const connection = connectTo(place);
		for (const scope of place.scopes) {
			for (const terminal of await listTerminals(connection, scope).catch(() => [])) {
				await closeTerminal(connection, scope, terminal.id).catch(() => {});
			}
		}
		await connection.close();
		rmSync(place.tmpdir, { recursive: true, force: true });
	}
	await Promise.all(connections.splice(0).map((connection) => connection.close()));
});

function newPlace(): Place {
	const place = {
		tmpdir: mkdtempSync(windows ? join(tmpdir(), "pi-env-kept-") : "/tmp/pi-env-kept-"),
		scopes: new Set<string>(),
	};
	places.push(place);
	return place;
}

function connectTo(place: Place): Connection {
	const command = windows
		? [process.execPath, join(import.meta.dirname, "../../packages/env/test/with-tmpdir.ts"), place.tmpdir, daemon!]
		: ["/usr/bin/env", `TMPDIR=${place.tmpdir}`, daemon!];
	const connection = new Connection({ command });
	connections.push(connection);
	return connection;
}

function collector() {
	const chunks: Buffer[] = [];
	const offsets: number[] = [];
	const waiting: { text: string; resolve: () => void }[] = [];
	const text = () => Buffer.concat(chunks).toString("latin1");
	return {
		offsets,
		text,
		onData: (data: Uint8Array, offset: number) => {
			chunks.push(Buffer.from(data));
			offsets.push(offset);
			for (const wait of waiting.splice(0)) {
				if (text().includes(wait.text)) wait.resolve();
				else waiting.push(wait);
			}
		},
		waitFor: (wanted: string) =>
			text().includes(wanted)
				? Promise.resolve()
				: new Promise<void>((resolve) => waiting.push({ text: wanted, resolve })),
	};
}

function options(place: Place, scope: string, argv: string[], onData: TerminalOptions["onData"], tag?: unknown): TerminalOptions {
	place.scopes.add(scope);
	return {
		cwd: place.tmpdir,
		argv,
		env: { PS1: "$ ", TERM: "xterm-256color" },
		cols: 80,
		rows: 24,
		keep: { scope, ...(tag === undefined ? {} : { tag }) },
		onData,
	};
}

async function until<T>(read: () => Promise<T>, done: (value: T) => boolean): Promise<T> {
	for (let tries = 0; tries < 250; tries++) {
		const value = await read();
		if (done(value)) return value;
		await new Promise((resolve) => setTimeout(resolve, 20));
	}
	throw new Error("timed out");
}

const node = (script: string) => [process.execPath, "-e", script];
const shell = windows ? ["cmd.exe"] : ["/bin/sh"];

function alive(pid: number): boolean {
	try {
		process.kill(pid, 0);
		return true;
	} catch {
		return false;
	}
}

describe("kept terminals in Blood", () => {
	it.skipIf(windows)(
		"ignores SIGPIPE so a dead holder cannot kill the daemon",
		async () => {
			const place = newPlace();
			const connection = connectTo(place);
			const info = await connection.info();
			expect(info.features).toContain("keptPty");
			process.kill(info.pid, "SIGPIPE");
			await new Promise((resolve) => setTimeout(resolve, 25));
			expect(await listTerminals(connection, "s")).toEqual([]);
			expect((await connection.info()).pid).toBe(info.pid);
		},
		20000,
	);

	it("survives connection loss, lists, and replays with offsets", async () => {
		const place = newPlace();
		const first = connectTo(place);
		const output = collector();
		const terminal = await openTerminal(
			first,
			options(
				place,
				"s",
				node("console.log('first'); setTimeout(() => console.log('second'), 500); setInterval(() => {}, 100000)"),
				output.onData,
				{ name: "t1" },
			),
		);
		expect(terminal.kept).toMatch(/^[a-z2-7]{12}$/);
		await output.waitFor("first");
		const seen = Buffer.byteLength(output.text(), "latin1");
		expect(output.offsets[0]).toBe(0);
		await first.close();
		await expect(terminal.exited).rejects.toBeInstanceOf(RemoteError);

		const second = connectTo(place);
		const [listed] = await until(
			() => listTerminals(second, "s"),
			(terminals) => terminals[0] !== undefined && terminals[0].end > seen,
		);
		expect(listed).toMatchObject({
			id: terminal.kept,
			pid: terminal.pid,
			tag: { name: "t1" },
			cols: 80,
			rows: 24,
			exitCode: null,
		});
		const replay = collector();
		const attached = await attachTerminal(second, {
			scope: "s",
			id: terminal.kept!,
			from: seen,
			onData: replay.onData,
		});
		expect(attached.attached).toMatchObject({ from: seen, skipped: 0, cols: 80, rows: 24 });
		await replay.waitFor("second");
		expect(replay.offsets[0]).toBe(seen);
		expect(replay.text()).not.toContain("first");

		await closeTerminal(second, "s", terminal.kept!);
		expect(await listTerminals(second, "s")).toEqual([]);
		await expect(attachTerminal(second, { scope: "s", id: terminal.kept!, onData: () => {} })).rejects.toMatchObject({
			code: "ENOENT",
		});
	}, 20000);

	it("bounds replay to the last 4 MiB and reports skipped bytes", async () => {
		const place = newPlace();
		const connection = connectTo(place);
		const size = 5_000_000;
		const terminal = await openTerminal(
			connection,
			options(place, "s", node(`process.stdout.write("x".repeat(${size})); setInterval(() => {}, 100000)`), () => {}),
		);
		const [listed] = await until(
			() => listTerminals(connection, "s"),
			(terminals) => (windows ? (terminals[0]?.end ?? 0) >= size : terminals[0]?.end === size),
		);
		const end = listed!.end;
		const kept = 4 * 1024 * 1024;
		const output = collector();
		const attached = await attachTerminal(connection, {
			scope: "s",
			id: terminal.kept!,
			from: 0,
			onData: output.onData,
		});
		expect(attached.attached).toEqual({ from: end - kept, skipped: end - kept, cols: 80, rows: 24, end });
		await until(async () => output.text().length, (length) => length === kept);
		expect(output.offsets[0]).toBe(end - kept);
	}, 30000);

	it("delivers to several attachments, takes input and resize, and reports exit", async () => {
		const place = newPlace();
		const connection = connectTo(place);
		const opened = collector();
		const terminal = await openTerminal(connection, options(place, "s", shell, opened.onData));
		const other = connectTo(place);
		const attached = collector();
		const attachment = await attachTerminal(other, { scope: "s", id: terminal.kept!, onData: attached.onData });
		attachment.write(windows ? "echo HELLO-42\r" : "echo HELLO-$((6 * 7))\n");
		await opened.waitFor("HELLO-42");
		await attached.waitFor("HELLO-42");
		attachment.resize(100, 30);
		attachment.write(windows ? `"${process.execPath}" -e "console.log('COLUMNS=' + process.stdout.columns)"\r` : "stty size\n");
		await opened.waitFor(windows ? "COLUMNS=100" : "30 100");
		expect(await listTerminals(connection, "s")).toMatchObject([{ cols: 100, rows: 30 }]);
		terminal.write(`exit 3${windows ? "\r" : "\n"}`);
		expect(await terminal.exited).toBe(3);
		expect(await attachment.exited).toBe(3);
		expect(attached.text()).toBe(opened.text());
	}, 20000);

	it.skipIf(windows)(
		"reports the foreground job",
		async () => {
			const place = newPlace();
			const connection = connectTo(place);
			const output = collector();
			const terminal = await openTerminal(connection, options(place, "s", ["/bin/sh", "-i"], output.onData));
			terminal.write("echo READY\n");
			await output.waitFor("READY");
			expect(await terminal.foreground()).toEqual({ kind: "program" });
			terminal.write("sleep 100\n");
			const foreground = await until(
				() => terminal.foreground(),
				(front) => front.kind === "job" && front.name === "sleep",
			);
			expect(foreground.kind === "job" && foreground.pid).not.toBe(terminal.pid);
		},
		20000,
	);

	it("closes a backlogged terminal without dropping its killed exit", async () => {
		const place = newPlace();
		const connection = connectTo(place);
		let seen = 0;
		const script = "const chunk = 'x'.repeat(65536); setInterval(() => process.stdout.write(chunk), 1)";
		const terminal = await openTerminal(
			connection,
			options(place, "s", node(script), (bytes) => {
				seen += bytes.byteLength;
			}),
		);
		await until(async () => seen, (bytes) => bytes > 0);
		const closing = closeTerminal(connection, "s", terminal.kept!);
		expect(await terminal.exited).toBe(windows ? 1 : 137);
		await closing;
		expect(await listTerminals(connection, "s")).toEqual([]);
	}, 20000);

	it("kills a background job when the program exits on its own, leaving other sessions alone", async () => {
		const place = newPlace();
		const connection = connectTo(place);
		const survivor = spawn(process.execPath, ["-e", "setInterval(() => {}, 100_000)"], { stdio: "ignore" });
		try {
			const output = collector();
			const background = [
				"const job = require('node:child_process').spawn(process.execPath, ['-e', 'setInterval(() => {}, 100_000)'], { stdio: 'ignore' });",
				"console.log('JOB=' + job.pid);",
				"setTimeout(() => process.exit(3), 100);",
			].join(" ");
			const terminal = await openTerminal(
				connection,
				options(place, "s", windows ? node(background) : ["/bin/sh", "-i"], output.onData),
			);
			if (!windows) terminal.write("sleep 100 >/dev/null 2>&1 & echo JOB=$!\n");
			const job = await until(
				async () => /JOB=(\d+)/.exec(output.text())?.[1],
				(match) => match !== undefined,
			);
			expect(alive(Number(job))).toBe(true);
			expect(alive(survivor.pid!)).toBe(true);
			if (!windows) terminal.write("exit 3\n");
			expect(await terminal.exited).toBe(3);
			await until(
				async () => alive(Number(job)),
				(running) => !running,
			);
			expect(alive(survivor.pid!)).toBe(true);
			await closeTerminal(connection, "s", terminal.kept!);
		} finally {
			survivor.kill();
		}
	}, 20000);

	it("keeps an ended program until close and removes its scope folder", async () => {
		const place = newPlace();
		const connection = connectTo(place);
		const terminal = await openTerminal(
			connection,
			options(place, "s", node("console.log('bye'); process.exitCode = 7"), () => {}),
		);
		expect(await terminal.exited).toBe(7);
		await expect(terminal.foreground()).rejects.toMatchObject({ code: "EBADF" });
		const [listed] = await listTerminals(connection, "s");
		expect(listed).toMatchObject({ id: terminal.kept, exitCode: 7 });
		const output = collector();
		const attached = await attachTerminal(connection, { scope: "s", id: terminal.kept!, onData: output.onData });
		expect(await attached.exited).toBe(7);
		if (!windows) expect(output.text()).toBe("bye\r\n");
		await closeTerminal(connection, "s", terminal.kept!);
		expect(await listTerminals(connection, "s")).toEqual([]);
		const root = join(place.tmpdir, readdirSync(place.tmpdir).find((entry) => entry.startsWith("pi-env-"))!);
		expect(readdirSync(root)).toEqual([]);
	}, 20000);
});
