// Exercise both directions of Pi's persisted conversation and document formats.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";
import { createModels } from "../../packages/ai/src/models.ts";
import { BACKGROUND_CONTEXT } from "../../packages/chord/src/context/index.ts";
import {
	AgentDoc,
	createRegistry,
	Harness,
	InboxDoc,
	LiveDoc,
	ProviderDoc,
	UsageDoc,
} from "../../packages/durable/src/index.ts";
import { openNodeJsonlStorage } from "../../packages/durable/src/storage/jsonl/node.ts";
import { openNodeSqliteStorage } from "../../packages/durable/src/storage/sqlite/node.ts";

const context = BACKGROUND_CONTEXT;

for (const backend of ["jsonl", "sqlite"]) {
	test(`Pi can read and extend a Blood ${backend} conversation`, async () => {
		const folder = process.env.PI_DURABLE_FIXTURES;
		if (!folder) throw new Error("Run through scripts/compat.py");
		const path = join(folder, backend);
		const fixture = `${path}.json`;
		const expected = JSON.parse(readFileSync(fixture, "utf8")) as { docs: Record<string, unknown>; context: unknown };
		const storage = backend === "sqlite" ? await openNodeSqliteStorage(path) : await openNodeJsonlStorage(path, context);
		const harness = await Harness.open(storage, { models: createModels(), registry: createRegistry() }, context);
		try {
			const root = await harness.root(context);
			const view = await root.context(context);
			expect(view).toEqual(expected.context);
			expect(await harness.snapshot(AgentDoc, root.id, context)).toEqual(expected.docs["pi.agent"]);
			expect(await harness.snapshot(ProviderDoc, root.id, context)).toEqual(expected.docs["pi.provider"]);
			expect(await harness.snapshot(UsageDoc, root.id, context)).toEqual(expected.docs["pi.usage"]);
			expect(await harness.snapshot(InboxDoc, root.id, context)).toEqual(expected.docs["pi.inbox"]);
			expect(await harness.snapshot(LiveDoc, root.id, context)).toEqual(expected.docs["pi.live"]);
			const call = view.entries.find((e) => e.model?.some((m) => m.role === "assistant" && m.stopReason === "toolUse"));
			if (!call) throw new Error("Missing assistant call");
			const fork = await root.fork(call.id, { ownership: { kind: "ownerless" } }, context);
			await root.configure({ instructions: "From Pi", maxTurns: 4 }, context);
			await root.commit(
				(tx) => tx.appendEntry(root.id, {
					kind: "pi.user",
					model: [{ role: "user", content: "Written by the reference harness", timestamp: 123 }],
				}),
				context,
			);
			writeFileSync(fixture, JSON.stringify({
				context: await root.context(context),
				branch: fork.id,
				fork: await fork.context(context),
			}));
		} finally {
			await harness.close(context);
		}
	});
}
