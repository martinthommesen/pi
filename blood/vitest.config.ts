// Keep the compatibility client on workspace sources, even when local dist folders exist.
import { defineConfig, mergeConfig } from "vitest/config";
import base from "../vitest.base.ts";

export default mergeConfig(
	base,
	defineConfig({
		resolve: { conditions: ["source"] },
		ssr: { resolve: { conditions: ["source"] } },
		test: { environment: "node", env: { PI_OFFLINE: "1" } },
	}),
);
