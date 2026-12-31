// The minimal browser bridge for the Blood Roam client: sign-in storage, the /chord
// WebSocket and the signed-in/sign-out HTTP calls. Protocol state lives in roam.wasm.
import { loadWasmInstance, mountIsland } from "./blood-core.js";

const SIGN_IN_STORAGE = "pi.sign-in";
const PAGE_SIGN_IN_STORAGE = "pi-roam.page-sign-in";
const SIGNED_IN_PATH = "/_pi-roam/signed-in";
const SIGN_OUT_PATH = "/_pi-roam/sign-out";
const LINK_PROTOCOL = "pi-roam";
const TOKEN_PROTOCOL = "pi.token.";

const K_WS_OPEN = 1;
const K_WS_MESSAGE = 2;
const K_WS_CLOSE = 3;
const K_TICK = 4;

const C_WS_SEND = 1;
const C_SIGN_OUT = 2;

const EMPTY = new Uint8Array(0);
const encoder = new TextEncoder();

/** Forgets `token` only while this origin still keeps it; another tab may have saved a newer one. */
function forgetSignIn(token) {
	if (localStorage.getItem(SIGN_IN_STORAGE) === token) localStorage.removeItem(SIGN_IN_STORAGE);
}

function fallbackUuid() {
	const bytes = new Uint8Array(16);
	if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(bytes);
	else for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256);
	bytes[6] = (bytes[6] & 0x0f) | 0x40;
	bytes[8] = (bytes[8] & 0x3f) | 0x80;
	const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
	return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

class Transport {
	constructor(rt, handle, token) {
		this.rt = rt;
		this.ex = rt.ex;
		this.h = handle;
		this.token = token;
		this.ws = null;
		this.timer = null;
		this.ticker = null;
		this.attempt = 0;
		this.stopped = false;
		this.root = null;
	}

	setRoot(root) {
		this.root = root;
	}

	/** Calls rw_push with one transport event, drains outbound commands and wakes the view. */
	push(kind, bytes = EMPTY) {
		let ptr = 0;
		if (bytes.length > 0) {
			ptr = this.ex.blood_alloc(bytes.length, 16) >>> 0;
			new Uint8Array(this.ex.memory.buffer, ptr, bytes.length).set(bytes);
		}
		try {
			this.ex.rw_push(this.h, kind, BigInt(Date.now()), ptr, bytes.length);
		} finally {
			if (ptr !== 0) this.ex.blood_free(ptr, bytes.length);
		}
		this.drain();
		this.wake();
	}

	/** Drains length-prefixed commands from rw_take and runs them. */
	drain() {
		const cap = 65536;
		const ptr = this.ex.blood_alloc(cap, 16) >>> 0;
		try {
			for (let round = 0; round < 128; round++) {
				const n = Number(this.ex.rw_take(this.h, ptr, cap));
				if (n === 0) break;
				const chunk = new Uint8Array(this.ex.memory.buffer, ptr, n).slice();
				this.run(chunk);
			}
		} finally {
			this.ex.blood_free(ptr, cap);
		}
	}

	run(bytes) {
		const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
		let at = 0;
		while (at + 5 <= bytes.byteLength) {
			const kind = bytes[at];
			const len = view.getUint32(at + 1, false);
			const end = at + 5 + len;
			if (end > bytes.byteLength) break;
			const payload = bytes.subarray(at + 5, end);
			if (kind === C_WS_SEND) this.sendFrame(payload);
			else if (kind === C_SIGN_OUT) void this.signOut();
			at = end;
		}
	}

	sendFrame(payload) {
		const ws = this.ws;
		if (ws && ws.readyState === 1) {
			try {
				ws.send(payload);
			} catch {
				// The close handler reconnects.
			}
		}
	}

	/** Hands the bridge handle to the app through the hidden input and refreshes its snapshot. */
	wake() {
		const input = this.root?.querySelector('input[name="rw-bridge"]');
		if (!input) return false;
		input.value = this.h.toString();
		input.dispatchEvent(new Event("input", { bubbles: true }));
		return true;
	}

	start() {
		this.ticker = setInterval(() => {
			if (this.ws && this.ws.readyState === 1) this.push(K_TICK);
		}, 5000);
		this.schedule(0);
	}

	schedule(ms) {
		if (this.stopped) return;
		clearTimeout(this.timer);
		this.timer = setTimeout(() => {
			this.timer = null;
			void this.connect();
		}, ms);
	}

	/** Asks whether the page's token still signs in; a 401 forgets it and loads the page again. */
	async stillSignedIn() {
		let response;
		try {
			response = await fetch(SIGNED_IN_PATH, {
				headers: { Authorization: `Bearer ${this.token}` },
				cache: "no-store",
			});
		} catch {
			return true;
		}
		if (response.status === 401) {
			forgetSignIn(this.token);
			location.reload();
			return false;
		}
		return true;
	}

	async connect() {
		if (this.stopped || this.token === null) return;
		if (!(await this.stillSignedIn())) return;
		if (this.stopped) return;
		this.open();
	}

	open() {
		if (this.ws) return;
		const scheme = location.protocol === "https:" ? "wss:" : "ws:";
		let ws;
		try {
			ws = new WebSocket(`${scheme}//${location.host}/chord`, [
				LINK_PROTOCOL,
				`${TOKEN_PROTOCOL}${this.token}`,
			]);
		} catch {
			this.schedule(this.backoff());
			return;
		}
		ws.binaryType = "arraybuffer";
		this.ws = ws;
		ws.addEventListener("open", () => {
			if (this.ws !== ws) return;
			this.attempt = 0;
			this.push(K_WS_OPEN);
		});
		ws.addEventListener("message", (event) => {
			if (this.ws !== ws) return;
			if (typeof event.data === "string") return;
			this.push(K_WS_MESSAGE, new Uint8Array(event.data));
		});
		const lost = () => {
			if (this.ws !== ws) return;
			this.ws = null;
			this.push(K_WS_CLOSE);
			this.schedule(this.backoff());
		};
		ws.addEventListener("close", lost);
		ws.addEventListener("error", () => {
			try {
				ws.close();
			} catch {
				// Closing triggers the close handler.
			}
		});
	}

	backoff() {
		this.attempt = Math.min(this.attempt + 1, 6);
		const base = Math.min(500 * 2 ** (this.attempt - 1), 10000);
		return base + Math.floor(Math.random() * 250);
	}

	async signOut() {
		this.stopped = true;
		clearTimeout(this.timer);
		clearInterval(this.ticker);
		const ws = this.ws;
		this.ws = null;
		if (ws) {
			try {
				ws.close();
			} catch {
				// Already closed.
			}
		}
		try {
			await fetch(SIGN_OUT_PATH, {
				method: "POST",
				headers: { Authorization: `Bearer ${this.token}` },
				cache: "no-store",
			});
		} catch {
			// Sign out locally even when the server is unreachable.
		}
		forgetSignIn(this.token);
		location.reload();
	}
}

async function boot() {
	const root = document.getElementById("pi-roam-app");
	if (!root) return;
	const token = localStorage.getItem(SIGN_IN_STORAGE);
	if (token !== null) sessionStorage.setItem(PAGE_SIGN_IN_STORAGE, token);
	else sessionStorage.removeItem(PAGE_SIGN_IN_STORAGE);

	const src = root.getAttribute("data-bw-src") || "./roam.wasm";
	const rt = await loadWasmInstance(src);
	const ex = rt.ex;
	const uuid = globalThis.crypto?.randomUUID ? globalThis.crypto.randomUUID() : fallbackUuid();
	const config = encoder.encode(`${uuid}\n${token !== null ? "1" : "0"}`);
	const ptr = ex.blood_alloc(config.length, 16) >>> 0;
	new Uint8Array(ex.memory.buffer, ptr, config.length).set(config);
	let handle;
	try {
		handle = ex.rw_init(ptr, config.length);
	} finally {
		ex.blood_free(ptr, config.length);
	}
	const transport = new Transport(rt, handle, token);
	transport.setRoot(root);
	mountIsland(root, rt, 1, "roam", EMPTY);
	transport.wake();
	if (token !== null) transport.start();
	window.__piRoam = { transport, handle };
}

if (document.readyState === "loading") {
	document.addEventListener("DOMContentLoaded", () => void boot(), { once: true });
} else {
	void boot();
}
