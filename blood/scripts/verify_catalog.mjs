// Validate that packages/ai/src/providers/data is exactly the hydration of the pinned catalog.
// It copies the provider id files to a temporary package root, runs the reference hydrator there,
// and compares bytes with the checkout's current data. Nothing in the checkout is modified.

import { cpSync, existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { hydrateModelCatalog } from "../../packages/ai/scripts/hydrate-model-catalog.ts";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const repository = resolve(scriptDir, "..", "..");
const packageRoot = join(repository, "packages", "ai");
const actual = join(packageRoot, "src", "providers", "data");
const catalog = process.argv[2];
if (!catalog) {
	console.error("Usage: node blood/scripts/verify_catalog.mjs <catalog.json>");
	process.exit(2);
}

function filesUnder(root) {
	const found = [];
	const walk = (folder) => {
		for (const entry of readdirSync(folder, { withFileTypes: true })) {
			const path = join(folder, entry.name);
			if (entry.isDirectory()) walk(path);
			else if (entry.isFile()) found.push(relative(root, path).split(sep).join("/"));
		}
	};
	walk(root);
	return found.sort();
}

if (!existsSync(actual) || !statSync(actual).isDirectory()) {
	console.error(`Reference model data directory is missing: ${actual}`);
	process.exit(1);
}

const temp = mkdtempSync(join(tmpdir(), "pi-catalog-check-"));
try {
	const tempPackage = join(temp, "ai");
	const tempSource = join(tempPackage, "src");
	cpSync(join(packageRoot, "src"), tempSource, {
		recursive: true,
		filter: (source) => {
			const path = resolve(source);
			return path !== resolve(actual) && !path.startsWith(resolve(actual) + sep);
		},
	});
	hydrateModelCatalog(tempPackage, resolve(catalog));
	const generated = join(tempSource, "providers", "data");
	const expectedFiles = filesUnder(generated);
	const actualFiles = filesUnder(actual);
	const missing = expectedFiles.filter((name) => !actualFiles.includes(name));
	const extra = actualFiles.filter((name) => !expectedFiles.includes(name));
	const different = expectedFiles.filter(
		(name) =>
			actualFiles.includes(name) &&
			!readFileSync(join(actual, name)).equals(readFileSync(join(generated, name))),
	);
	if (missing.length || extra.length || different.length) {
		const details = [
			missing.length ? `missing: ${missing.join(", ")}` : "",
			extra.length ? `extra: ${extra.join(", ")}` : "",
			different.length ? `different: ${different.join(", ")}` : "",
		]
			.filter(Boolean)
			.join("; ");
		console.error(`Reference model data does not match the pinned catalog hydration (${details})`);
		process.exit(1);
	}
	console.log(`Verified reference model data from pinned catalog (${expectedFiles.length} files)`);
} catch (error) {
	console.error(error instanceof Error ? error.message : String(error));
	process.exit(1);
} finally {
	rmSync(temp, { recursive: true, force: true });
}
