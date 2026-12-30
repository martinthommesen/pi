// Compare the native planner, report importer and paired summary with Pi's published evaluation format.
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { stripVTControlCharacters } from "node:util";
import { afterEach, expect, it } from "vitest";
import { createTaskPlan, type EvalTask, parseDiscoveredCases } from "../../packages/evals/src/plan.ts";
import {
	type EvalObservation,
	formatEvalComparisonReport,
	readTaskObservation,
	summarizeEvalObservations,
} from "../../packages/evals/src/report.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-evals.exe" : "pi-evals");
const folders: string[] = [];
const cases = [
	{ name: "Coding > load", file: "models.docs.eval.ts" },
	{ name: "Coding > write", file: "provider.docs.eval.ts" },
	{ name: "Scope > project", file: "prompts.docs.eval.ts" },
];

function folder() {
	const path = mkdtempSync(join(tmpdir(), "pi-evals-"));
	folders.push(path);
	return path;
}

afterEach(() => {
	for (const path of folders.splice(0)) rmSync(path, { recursive: true, force: true });
});

function run(args: string[], status = 0): unknown {
	const result = spawnSync(exe, args, { encoding: "utf8", timeout: 15000 });
	expect(result.status, result.stderr || result.error?.message).toBe(status);
	return JSON.parse(result.stdout);
}

function plan(dir: string): EvalTask[] {
	const file = join(dir, "cases.json");
	writeFileSync(file, JSON.stringify(cases));
	const expected = createTaskPlan(parseDiscoveredCases(cases), "fixture/model", 3);
	const args = ["plan", "--cases", file, "--provider=fixture", "--model", "model", "--runs-per-variant", "3"];
	expect(run(args)).toEqual(expected);
	return expected;
}

it("pairs the same runs, including late, duplicate, missing, flaky and unscored arms", () => {
	const dir = folder();
	const tasks = plan(dir);
	const expected = join(dir, "plan.json");
	const observations = join(dir, "observations.jsonl");
	writeFileSync(expected, JSON.stringify(tasks));
	const all: EvalObservation[] = tasks.map(({ evalSet, caseId, model, runNumber, variant }, i) => ({
		evalSet,
		caseId,
		model,
		runNumber,
		variant,
		outcome: "scored",
		score: i % 3 === 0 || variant === "with_docs" ? 1 : 0.5,
		totalTokens: i * 91,
		toolCalls: i % 3,
		estimatedCostUsd: i * 0.015,
		...(i % 5 === 0 ? {} : { totalMs: i * 57 }),
	}));
	const args = [
		"report",
		"--digest",
		"test",
		"--expected",
		expected,
		"--observations",
		observations,
		"--json",
		"--artifact-dir",
		dir,
	];
	const bad: EvalObservation = { ...all[2], outcome: "errored" };
	const late: EvalObservation = { ...all[5], runNumber: 4 };
	for (const runs of [all, [all[0], all[1], bad, ...all.slice(3, -1), all[1], late].reverse(), []]) {
		writeFileSync(observations, runs.map((item) => JSON.stringify(item)).join("\n"));
		const ref = summarizeEvalObservations("test", tasks, runs);
		expect(run(args, ref.blockedPairs.length ? 1 : 0)).toEqual(ref);
		expect(JSON.parse(readFileSync(join(dir, "report.json"), "utf8"))).toEqual(ref);
		expect(readFileSync(join(dir, "report.txt"), "utf8").trim()).toBe(
			stripVTControlCharacters(formatEvalComparisonReport(ref)),
		);
	}
});

it("imports session artifacts and telemetry from Vitest even on partial runs", async () => {
	const dir = folder();
	const task = plan(dir)[0];
	const path = join(dir, "vitest.json");
	const expected = join(dir, "task.json");
	writeFileSync(expected, JSON.stringify(task));
	for (const status of ["passed", "failed", "skipped", "pending"]) {
		const session = '{"type":"session"}\n';
		const assertion = {
			ancestorTitles: [task.evalSet],
			fullName: "Coding load",
			title: "load",
			status,
			failureMessages: [],
			meta: {
				eval: { avgScore: 0.5, scores: [{ name: "judge", score: 0.5 }], thresholdFailed: false },
				harness: {
					name: task.variant,
					run: {
						output: "ok",
						errors: [],
						session: { events: [] },
						timings: { totalMs: 32 },
						usage: { model: "model", provider: "fixture", totalTokens: 50, metadata: { estimatedCostUsd: 0.03 } },
						artifacts: { piSessionJsonl: session },
					},
				},
			},
		};
		writeFileSync(
			path,
			JSON.stringify({
				numFailedTests: Number(status === "failed"),
				numPassedTests: Number(status === "passed"),
				numPendingTests: Number(status === "skipped" || status === "pending"),
				numTodoTests: 0,
				numTotalTests: 1,
				startTime: 0,
				success: status !== "failed",
				testResults: [
					{
						status: status === "failed" ? "failed" : "passed",
						name: task.file,
						message: "",
						assertionResults: [assertion],
					},
				],
			}),
		);
		const outcome = await readTaskObservation(task, path, join(dir, "reference"));
		expect(run(["observe", "--task", expected, "--report", path, "--artifact-dir", dir])).toEqual(outcome);
	}
});
