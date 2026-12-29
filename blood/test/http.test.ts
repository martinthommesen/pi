// Verify byte-for-byte framing through pi-env serve and its child pi-env http.
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, test } from "vitest";
import { Connection } from "../../packages/env/src/connection.ts";
import { openHttp } from "../../packages/env/src/http.ts";

test("other streams make progress while two responses are stalled, then drain intact", async () => {
	const daemon = process.env.PI_ENV_DAEMON;
	if (!daemon) throw new Error("Run this test through blood/scripts/compat.py");
	const data = Buffer.allocUnsafe(16 * 1024 * 1024 + 379);
	for (let i = 0; i < data.length; i++) data[i] = (i * 17 + (i >>> 13)) & 255;
	const connection = new Connection({ command: [daemon] });
	const server = createServer((req, res) => {
		const body = req.url === "/ready" ? Buffer.from("ready") : data.subarray(req.url === "/first" ? 0 : 3);
		res.writeHead(200, { "content-length": body.length });
		res.end(body);
	});
	try {
		await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
		const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
		const http = await openHttp(connection);
		try {
			const [first, second] = await Promise.all([http.fetch(`${url}/first`), http.fetch(`${url}/second`)]);
			expect(await (await http.fetch(`${url}/ready`)).text()).toBe("ready");
			const [a, b] = await Promise.all([first.arrayBuffer(), second.arrayBuffer()]);
			expect(Buffer.from(a).equals(data)).toBe(true);
			expect(Buffer.from(b).equals(data.subarray(3))).toBe(true);
			expect(await (await http.fetch(`${url}/ready`)).text()).toBe("ready");
		} finally {
			http.close();
		}
	} finally {
		server.closeAllConnections();
		server.close();
		await connection.close();
	}
}, 60000);
