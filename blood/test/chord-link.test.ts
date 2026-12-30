// Pass every Chord message in both directions through the standalone Blood executable.
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";
import { deflateRawSync } from "node:zlib";
import { expect, it } from "vitest";
import { binaryCodec } from "../../packages/chord/src/link/binary.ts";
import { textCodec } from "../../packages/chord/src/link/text.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-chord.exe" : "pi-chord");
const peer = "01234567-89ab-7cde-8012-3456789abcde";
const fingerprint = "fedcba9876543210";
const error = { kind: "plugin", code: "busy", message: "Retry later", details: { time: 300 } };
const trace = { traceparent: "p", "custom-field": "a value" };
const principal = { kind: "guest", session: "active" };
const part = [0, { name: "日本語", state: [1, 2, null], count: 123456789 }];
const deflated = [1, deflateRawSync(JSON.stringify("compress me".repeat(8000))).toString("base64")];

function blood(mode: "encode" | "decode", input: Uint8Array) {
	const result = spawnSync(exe, [mode], { input, timeout: 5000 });
	expect(result.status, result.stderr?.toString()).toBe(0);
	return result.stdout;
}

function compare(tuple: unknown[], tail?: number[]) {
	const text = Buffer.from(JSON.stringify(tuple));
	const bytes = tail === undefined ? text : Buffer.concat([text, Buffer.from([10, ...tail])]);
	const msg = textCodec.decode(bytes);
	const binary = Buffer.from(binaryCodec.encode(msg));
	const encoded = blood("encode", bytes);
	expect(encoded.equals(binary), JSON.stringify(tuple).slice(0, 120)).toBe(true);
	expect(textCodec.encode(binaryCodec.decode(encoded))).toEqual(textCodec.encode(msg));
	const decoded = blood("decode", binary);
	expect(decoded.equals(Buffer.from(textCodec.encode(msg)))).toBe(true);
	expect(binaryCodec.encode(textCodec.decode(decoded))).toEqual(binaryCodec.encode(msg));
}

it("preserves all binary and text fields, including routes, follows, rebinds, events and old work", () => {
	for (const tuple of [
		["h", 6, peer],
		["h", 6, peer, 100],
		["H", 1, "example.type", 1, fingerprint, part, ["server", {}]],
		[
			"@",
			8,
			[
				"H",
				45000,
				"example.type",
				5,
				fingerprint,
				deflated,
				["child", null],
				principal,
				peer,
				[peer],
				65536,
				trace,
				[[0, 1], 4],
				true,
			],
		],
		["R", Number.MAX_SAFE_INTEGER],
		["F", 0, [0, 1, 255], 8],
		["c", 4, 80, 27],
		["c", 10000, 3, 0, part],
		["c", 1, 0, 0, null, null, null, true],
		["x", 1000],
		[
			"b",
			[
				[2, [0], [[1, part]]],
				[5, [], [[3, deflated]], [[2, error]], 1],
			],
		],
		[
			"s",
			[
				[2, [[1, part]]],
				[
					3,
					[],
					[[0, error]],
					[1, 2],
					[
						[0, 2],
						[3, 4],
					],
				],
			],
		],
		["f", 4, "w", error],
		["f", 5, "b", error, 0],
		["f", 6, "d", error],
		["@", 15, ["f", 7, "t", error, 3600000]],
		["r", 4],
		["r", 8, deflated],
		["e", 7, error],
		["g", 65, { kind: "chord", error: { code: "gone" } }],
		["T", 8192, 16],
		["l", 3],
		["a"],
		["@", 2, ["a", 999]],
		["@", 6, ["C"]],
		["p"],
		["P"],
		["V", { id: 1 }],
		[
			"E",
			[
				[6, 0, 1725000000000, part],
				[1, 1, 0, deflated],
			],
		],
		["A", [3, 4], principal],
	])
		compare(tuple);
}, 30000);

it("keeps raw segment lengths and content even for a zero-length segment", () => {
	compare(["@", 11, ["c", 3, 4, 5, [0, [{ $bytes: 2 }, { $bytes: 1 }]], [0, 1, 3], trace, true]], [10, 255, 0, 10]);
	compare(["r", 4, [0, { bytes: { $bytes: 0 } }], [3]], [9, 0, 254]);
	compare(["c", 9, 0, 1, part, []], []);
});
