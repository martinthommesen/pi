// Compatibility oracle only. The shipping executable never loads this module.
import { readFileSync, writeFileSync } from "node:fs";
import { expect, test } from "vitest";
import { SessionManager } from "../../packages/coding-agent/src/core/session-manager.ts";

test("Pi can read and extend a native session tree", () => {
	const file = process.env.PI_BLOOD_SESSION;
	if (!file) throw new Error("Run this test through blood/scripts/compat.py");
	const session = SessionManager.open(file);
	expect(session.getSessionId()).toBe("interop");
	expect(session.getSessionName()).toBe("From Blood");
	const context = session.buildSessionContext();
	expect(context.model).toEqual({ provider: "fixture", modelId: "echo" });
	expect(context.messages.map((message) => message.role)).toEqual(["user", "assistant", "toolResult", "assistant"]);
	expect(session.getBranch()).toContainEqual(
		expect.objectContaining({
			type: "custom",
			customType: "codemode-store",
			data: { set: { status: "saved" }, delete: [] },
		}),
	);
	session.appendSessionInfo("From reference");
	session.appendCustomEntry("codemode-store", { set: { version: "updated" }, delete: ["status"] });
	session.appendMessage({ role: "user", content: "Added by reference", timestamp: Date.now() });
});

test("two native summaries project the same history as Pi, including later edits", () => {
	const file = process.env.PI_COMPACT_SESSION;
	const reference = process.env.PI_REFERENCE;
	if (!file || !reference) throw new Error("Run this test through blood/scripts/compat.py");
	const session = SessionManager.open(file);
	expect(session.buildSessionContext().messages).toEqual(JSON.parse(readFileSync(reference, "utf-8")));
	const messages = session.getBranch().filter((entry) => entry.type === "message");
	const user = messages.at(-2);
	const assistant = messages.at(-1);
	if (!user || !assistant) throw new Error("No retained pair");
	session.appendContextEdit(user.id, { content: "Corrected request" });
	session.appendContextEdit(assistant.id, null);
	const edited = session.buildSessionContext().messages;
	expect(edited.map((m) => m.role)).toEqual(["compactionSummary", "user"]);
	writeFileSync(reference, JSON.stringify(edited));
});
