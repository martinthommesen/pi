// Keep the compatibility client on workspace sources, even when local dist folders exist.
import { fileURLToPath } from "node:url";
import { defineConfig, mergeConfig } from "vitest/config";
import base from "../vitest.base.ts";

export default mergeConfig(
	base,
	defineConfig({
		resolve: {
			conditions: ["source"],
			alias: [
				{
					find: "@earendil-works/pi-ai/session-resources",
					replacement: fileURLToPath(new URL("../packages/ai/src/session-resources.ts", import.meta.url)),
				},
			],
		},
		ssr: { resolve: { conditions: ["source"] } },
		test: { environment: "node", env: { PI_OFFLINE: "1" } },
	}),
);
