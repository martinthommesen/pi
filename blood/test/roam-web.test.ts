// Drive the installed Blood Web page through a real Chromium, its service worker and a native loopback server.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdirSync, mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { it } from "node:test";
import { Browser, DESKTOP, PHONE } from "../../apps/roam/src/api/v1/testing/browser.ts";
import { askServer } from "../../apps/roam/src/local-socket.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-roam.exe" : "pi-roam");

it("signs in, creates and reopens a session over Chord, signs out and opens the offline shell", {
	timeout: 120000,
}, async (t) => {
	const home = realpathSync(mkdtempSync(join(tmpdir(), "roam-web-")));
	const dir = join(home, "roam");
	mkdirSync(dir, { mode: 0o700 });
	const env: NodeJS.ProcessEnv = { HOME: home, USERPROFILE: home, LOCALAPPDATA: home, PI_OFFLINE: "1" };
	for (const name of ["PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG"]) {
		if (process.env[name] !== undefined) env[name] = process.env[name];
	}
	const child = spawn(exe, ["server", "--stdio", "--http", "--dir", dir], { cwd: home, env });
	const closed = once(child, "close");
	const lines = createInterface({ input: child.stderr });
	const cancel = () => child.kill();
	t.signal.addEventListener("abort", cancel, { once: true });
	try {
		let origin = "";
		const log: string[] = [];
		for await (const line of lines) {
			log.push(line);
			const match = /^pi-roam: listening (http:\/\/127\.0\.0\.1:\d+)$/.exec(line);
			if (match) {
				origin = match[1]!;
				break;
			}
		}
		assert.ok(origin, log.join("\n"));
		const browser = await Browser.start();
		try {
			await browser.size(DESKTOP);
			await browser.open(`${origin}/`);
			await browser.wait(`document.querySelector(".signed-out")`);
			assert.match(await browser.text("main"), /signed out/i);
			// The first install takes control of this tab. Let it finish before navigating to the owner link.
			await browser.wait(`navigator.serviceWorker.controller?.state === "activated"`);

			const link = await askServer(dir, { kind: "command", name: "owner-link" }, 5000);
			assert.ok(link.kind === "answered" && link.answer.kind === "answer" && typeof link.answer.value === "string");
			// The link immediately replaces its document. Wait for the destination, and keep the token out of logs.
			const navigation = (await browser.call("Page.navigate", { url: link.answer.value })) as { errorText?: string };
			assert.equal(navigation.errorText, undefined);
			await browser.wait(`document.querySelector(".pill-online") && document.querySelector(".who .badge")`);
			assert.match(await browser.text(".who"), /Owner/);
			assert.equal(await browser.evaluate(`location.hash`), "");
			assert.equal(await browser.evaluate(`Boolean(localStorage.getItem("pi.sign-in")) &&
				sessionStorage.getItem("pi-roam.page-sign-in") === localStorage.getItem("pi.sign-in")`), true);
			await browser.wait(`!document.querySelector(".sidebar")?.textContent.includes("Loading workspace")`);
			await browser.click(".new-session button");
			await browser.type(".new-name", "Browser session");
			await browser.click(".new-actions .primary");
			await browser.wait(`document.querySelector(".session-head h2")?.textContent === "Browser session"`);
			await browser.type(".composer-input", "Draft for this session");
			await browser.wait(`document.querySelector(".composer button[type=submit]:enabled")`);
			await browser.wait(`document.querySelector(".children .active")?.textContent === "Browser session"`);

			await browser.reload();
			await browser.wait(`document.querySelector(".pill-online") && document.querySelector(".children .child")`);
			await browser.click(".children .child");
			await browser.wait(`document.querySelector(".session-head h2")?.textContent === "Browser session"`);
			await browser.wait(`navigator.serviceWorker.controller?.state === "activated"`);
			const cached = await browser.evaluate<string[]>(`(async () => {
				const paths = [];
				for (const key of await caches.keys()) {
					for (const entry of await (await caches.open(key)).keys()) paths.push(new URL(entry.url).pathname);
				}
				return paths.sort();
			})()`);
			assert.ok(cached.includes("/") && cached.includes("/tokens.css"));
			assert.equal(cached.filter((path) => path.startsWith("/_chord/web/")).length, 4);
			assert.ok(cached.some((path) => path.endsWith(".wasm")));
			assert.ok(cached.every((path) => path === "/" || path === "/tokens.css" || path.startsWith("/fonts/") ||
				/^\/_chord\/web\/(base|styles|roam|blood-core)\.[0-9a-f]{64}\.(css|js|wasm)$/.test(path)));

			await browser.click(".topbar button");
			await browser.wait(`document.querySelector(".signed-out")`);
			assert.equal(await browser.evaluate(`localStorage.getItem("pi.sign-in")`), null);
			assert.equal(await browser.evaluate(`sessionStorage.getItem("pi-roam.page-sign-in")`), null);
			assert.deepEqual(browser.errors, []);
			child.stdin.end();
			assert.deepEqual(await closed, [0, null]);

			// Stop the actual server, including all its WebSockets. The cached shell must start on a deep link.
			await browser.size(PHONE);
			await browser.open(`${origin}/at/w/pi?view=offline`);
			await browser.wait(`document.querySelector(".signed-out")`);
			assert.match(await browser.text("main"), /signed out/i);
			assert.equal(await browser.evaluate(`document.body.scrollWidth <= innerWidth`), true);
			assert.deepEqual(browser.errors, []);
		} finally {
			await browser.close();
		}
	} finally {
		lines.close();
		child.stdin.end();
		await closed;
		t.signal.removeEventListener("abort", cancel);
		rmSync(home, { recursive: true, force: true });
	}
});
