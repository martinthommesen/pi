// Pi AI publishes only dist exports. Resolve its source paths for the same clean-checkout client as Vitest.
import { registerHooks } from "node:module";

registerHooks({
	resolve(name, context, next) {
		const match = /^@earendil-works\/pi-ai(?:\/([\w/-]+))?$/.exec(name);
		if (!match) return next(name, context);
		const file = match[1] ?? "index";
		return next(new URL(`../../packages/ai/src/${file}.ts`, import.meta.url).href, context);
	},
});
