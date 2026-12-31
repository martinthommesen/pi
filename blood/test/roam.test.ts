// Exercise Roam through the existing Chord host and preference contract, including a process restart.
// The adapter only splits complete binary messages on a pair of OS pipes.

import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createServer, request } from "node:http";
import { createConnection } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { it } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { NetworkInEffect, SessionInbox } from "../../apps/roam/plugins/agent-to-agent/own.ts";
import {
	type BoardId,
	BoardKind,
	BoardTextView,
	BoardViewer,
	type TabId,
} from "../../apps/roam/plugins/canvas/contract.ts";
import { Project } from "../../apps/roam/plugins/coding/contract.ts";
import { Machines } from "../../apps/roam/plugins/environments/contract.ts";
import { FileShown, Files, FolderListing } from "../../apps/roam/plugins/files/contract.ts";
import { FileMention } from "../../apps/roam/plugins/files/file-mention.ts";
import { Terminals } from "../../apps/roam/plugins/terminals/own.ts";
import { Vcs } from "../../apps/roam/plugins/vcs/contract.ts";
import { Onboarding } from "../../apps/roam/plugins/onboarding/contract.ts";
import { FileVaultKind, VaultRecovery } from "../../apps/roam/plugins/secrets/contract.ts";
import { VaultSettings, VaultSettingsKind } from "../../apps/roam/plugins/secrets/vault-settings.ts";
import { CodemodeKind } from "../../apps/roam/plugins/harness/codemode-kind.ts";
import { ShownThings } from "../../apps/roam/plugins/harness/contract.ts";
import { type FrameId, WidgetFrame, type WidgetId, WidgetKind } from "../../apps/roam/plugins/html-widgets/contract.ts";
import { DocumentKind } from "../../apps/roam/plugins/markdown-documents/contract.ts";
import {
	Mentions,
	mentionPart,
	PartyMention,
	thingMentionType,
	WorkspaceMention,
} from "../../apps/roam/plugins/mentions/contract.ts";
import { ModelToolsKind } from "../../apps/roam/plugins/model-tools/contract.ts";
import { MyPreferences } from "../../apps/roam/plugins/preferences/contract.ts";
import { AgentsFilesList } from "../../apps/roam/plugins/prompt/agents-files-list.ts";
import { AgentsFilesKind, SkillsKind, TemplatesKind } from "../../apps/roam/plugins/prompt/contract.ts";
import { SkillMention } from "../../apps/roam/plugins/prompt/skill-mention.ts";
import { SkillsList } from "../../apps/roam/plugins/prompt/skills-list.ts";
import { TemplatesList } from "../../apps/roam/plugins/prompt/templates-list.ts";
import {
	type ModelId,
	type ProviderId,
	SessionModels,
} from "../../apps/roam/plugins/providers/contract.ts";
import { ModelMention, ThinkingMention } from "../../apps/roam/plugins/providers/model-mention.ts";
import { ModelProviderModels } from "../../apps/roam/plugins/providers/own.ts";
import { PublicAddressKind } from "../../apps/roam/plugins/public-address/contract.ts";
import { SessionSearch } from "../../apps/roam/plugins/search/contract.ts";
import {
	AgentConversation,
	AgentKind,
	ConversationChoice,
	ROOT_MAIN,
	SessionDefaultsKind,
	SessionHere,
	SessionPresence,
	SessionSpend,
	SessionWorkspace,
} from "../../apps/roam/plugins/sessions/contract.ts";
import { RecentFolders } from "../../apps/roam/plugins/sessions/own.ts";
import { MySignIns, PeopleSignIns, signInOf } from "../../apps/roam/plugins/sign-in/contract.ts";
import { CodingToolsKind } from "../../apps/roam/plugins/tools/contract.ts";
import {
	AgentsPicker,
	ArchivedList,
	InviteLink,
	InviteLinks,
	Locate,
	Me,
	MovePreview,
	NO_KIND,
	NO_WORKSPACE,
	NOT_ASKED,
	PI_WORKSPACE,
	PublicBase,
	RequestInbox,
	Request as RoamRequest,
	RolePlaces,
	sessionOf,
	TargetNames,
	type ThingId,
	ThingsList,
	Workspace,
	type WorkspaceId,
	withTicks,
} from "../../apps/roam/src/api/v1/index.ts";
import { TextClient } from "../../apps/roam/src/things/text-client.ts";
import { changeOf } from "../../apps/roam/src/things/text-mutations.ts";
import { BACKGROUND_CONTEXT as context } from "../../packages/chord/src/context/index.ts";
import { createHost, type Host } from "../../packages/chord/src/host/index.ts";
import { LinkEnd } from "../../packages/chord/src/link/link.ts";

const exe = resolve(import.meta.dirname, "../bin", process.platform === "win32" ? "pi-roam.exe" : "pi-roam");

class Pipe extends LinkEnd {
	readonly process;
	readonly exit;
	error = "";

	constructor(dir: string, args: string[] = []) {
		super();
		const child = spawn(exe, ["server", "--stdio", "--dir", dir, ...args], { stdio: "pipe" });
		this.process = child;
		this.exit = once(child, "close");
		let buffer = Buffer.alloc(0);
		child.stdout.on("data", (chunk: Buffer) => {
			buffer = Buffer.concat([buffer, chunk]);
			while (buffer.length >= 4) {
				const end = 4 + buffer.readUInt32BE();
				if (buffer.length < end) return;
				const frame = buffer.subarray(4, end);
				buffer = buffer.subarray(end);
				this.deliver(frame);
			}
		});
		child.stderr.setEncoding("utf8").on("data", (text) => {
			this.error += text;
		});
		child.once("close", () => this.ended());
	}

	send(message: Uint8Array) {
		if (this.closed) return;
		const size = Buffer.alloc(4);
		size.writeUInt32BE(message.byteLength);
		this.process.stdin.write(Buffer.concat([size, message]));
	}

	close() {
		this.process.stdin.end();
		this.ended();
	}
}

async function run(dir: string, test: (host: Host) => Promise<void>) {
	const errors: unknown[] = [];
	const client = createHost({ onError: (e) => errors.push(e), readyTimeout: 5000 });
	const pipe = new Pipe(dir);
	try {
		await client.load([], context);
		client.connect(pipe, { principal: { kind: "server" } }, context);
		await test(client);
	} finally {
		await client.close(context);
		pipe.close();
		assert.equal((await pipe.exit)[0], 0, pipe.error);
	}
	assert.deepEqual(errors, []);
}

async function runHttp(dir: string, test: (host: Host, port: number) => Promise<void>, options: string[] = []) {
	const errors: unknown[] = [];
	const client = createHost({ onError: (e) => errors.push(e), readyTimeout: 5000 });
	const pipe = new Pipe(dir, ["--http", "--port", "0", ...options]);
	try {
		await client.load([], context);
		client.connect(pipe, { principal: { kind: "server" } }, context);
		const deadline = Date.now() + 10000;
		let port = 0;
		while (port === 0 && Date.now() < deadline) {
			const match = /listening http:\/\/127\.0\.0\.1:(\d+)/.exec(pipe.error);
			if (match) port = Number(match[1]);
			else await delay(20);
		}
		assert.ok(port > 0, `HTTP listener did not start: ${pipe.error}`);
		await test(client, port);
	} finally {
		await client.close(context);
		pipe.close();
		assert.equal((await pipe.exit)[0], 0, pipe.error);
	}
	assert.deepEqual(errors, []);
}

it(
	"binds Pi's own preference object, rejects invalid writes, and persists across restarts",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam blood-"));
		try {
			const paths = JSON.parse(execFileSync(exe, ["paths", "--dir", dir, "--json"], { encoding: "utf8" }));
			assert.deepEqual(paths, {
				config: dir,
				plugins: [join(dir, "plugins")],
				data: dir,
				state: dir,
				cache: join(dir, "cache"),
				log: join(dir, "logs", "server.log"),
				sources: join(dir, "plugin-sources"),
				copies: join(dir, "plugin-copies"),
			});
			const params = { key: "pi.chrome.theme" };
			await run(dir, async (client) => {
				const theme = await client.get(MyPreferences, params, context);
				assert.deepEqual(theme.current.value, { version: 1, value: "system" });
				await assert.rejects(theme.set({ version: 1, value: "purple" }, context), {
					code: "invalid",
					reason: "args",
				});
				await theme.set({ version: 1, value: "dark" }, context);
				assert.deepEqual(theme.current.value, { version: 1, value: "dark" });
				theme.release();
			});
			await run(dir, async (client) => {
				const theme = await client.get(MyPreferences, params, context);
				assert.deepEqual(theme.current.value, { version: 1, value: "dark" });
				const missing = await client.get(MyPreferences, { key: "plugin.withdrawn" }, context);
				assert.deepEqual(missing.current.value, { version: 0, value: null });
				missing.release();
				theme.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it(
	"publishes a project, session, and fixed things to the original Roam contracts before each reply",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-project-"));
		try {
			await run(dir, async (client) => {
				const me = await client.get(Me, {}, context);
				assert.deepEqual(me.me.value, { kind: "person", person: "local", name: "Owner", owner: true });
				const root = withTicks(
					await client.get(Workspace, { workspace: PI_WORKSPACE }, context, { follow: "all" }),
					"make",
					"move",
					"present",
				);
				assert.ok(root);
				assert.equal(root.info.value.name, "Root");
				assert.equal(root.children.value.rows.length, 0);
				assert.ok(root.makes.value.includes(Project.name));
				const project = await root.makeWorkspace(
					{ kind: Project.name, name: "My project", input: { folder: dir } },
					context,
				);
				assert.equal(root.children.value.rows[0]?.workspace, project.workspace);
				const here = withTicks(
					await client.get(Workspace, project, context, { follow: ["children"] }),
					"make",
					"rename",
				);
				assert.ok(here);
				const session = await here.makeWorkspace(
					{ kind: SessionWorkspace.name, name: "Debug", input: {} },
					context,
				);
				assert.equal(here.children.value.rows[0]?.workspace, session.workspace);
				const things = await client.get(ThingsList, { ...session, from: "here", kind: NO_KIND }, context, {
					follow: "all",
				});
				assert.deepEqual(
					things.list.value.rows.map((row) => [row.kind, row.name, row.fixed]),
					[[AgentKind.name, "Agent", true]],
				);
				const inherited = await client.get(
					ThingsList,
					{ ...session, from: "above", kind: SessionDefaultsKind.name },
					context,
					{ follow: "all" },
				);
				assert.equal(inherited.list.value.rows.length, 1);
				const settings = withTicks(
					await client.get(
						SessionDefaultsKind.contract,
						{ ...session, thing: inherited.list.value.rows[0]!.thing },
						context,
					),
					"read",
				);
				assert.ok(settings);
				const location = settings.defaults.value.location;
				assert.equal(location?.kind, "folder");
				assert.equal(location.location.folder, dir);
				const places = await client.get(
					RolePlaces,
					{ under: PI_WORKSPACE, kind: SessionWorkspace.name, containers: false, makes: NO_KIND, activity: true },
					context,
					{ follow: "all" },
				);
				const names = await client.get(
					TargetNames,
					{ workspaces: project.workspace, things: inherited.list.value.rows[0]!.thing, at: session.workspace },
					context,
					{ follow: "all" },
				);
				const focus = await client.get(
					Locate,
					{ ...NOT_ASKED, ...session, thing: inherited.list.value.rows[0]!.thing },
					context,
				);
				assert.equal(focus.located.value.kind, "ready");
				assert.equal(focus.located.value.placement, "above");
				assert.deepEqual(
					focus.located.value.path.map((x) => x.name),
					["Root", "My project", "Debug"],
				);
				assert.equal(places.list.value.rows[0]!.workspace, session.workspace);
				assert.equal(places.list.value.rows[0]!.role, "admin");
				assert.equal(names.things.value.rows[0]!.workspace, project.workspace);
				settings.release();
				inherited.release();
				things.release();
				await here.setName({ name: "Renamed" }, context);
				assert.equal(root.children.value.rows[0]?.name, "Renamed");
				assert.equal(focus.located.value.path[1]!.name, "Renamed");
				assert.equal(places.list.value.rows[0]!.path[1]!.name, "Renamed");
				assert.equal(names.workspaces.value.rows[0]!.name, "Renamed");
				focus.release();
				here.release();
				await root.archiveWorkspace({ ...project, archived: true }, context);
				assert.deepEqual(places.list.value.rows, []);
				assert.deepEqual(names.workspaces.value.rows, []);
				assert.deepEqual(names.things.value.rows, []);
				names.release();
				places.release();
				assert.equal(root.children.value.rows.length, 0);
				await root.archiveWorkspace({ ...project, archived: false }, context);
				assert.equal(root.children.value.rows[0]?.name, "Renamed");
				root.release();
				me.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it(
	"merges two live Pi TextClients and preserves their batch receipts across a process restart",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-text-"));
		try {
			let saved: { workspace: WorkspaceId; thing: ThingId; client: number; markdown: string } | undefined;
			await run(dir, async (client) => {
				const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
				assert.ok(root);
				const workspace = root.info.value.workspace;
				const initial = "Body 𐐀 text";
				const { thing } = await root.makeThing(
					{ kind: DocumentKind.name, name: "Draft", input: { markdown: initial } },
					context,
				);
				const doc = withTicks(await client.get(DocumentKind.contract, { workspace, thing }, context), "write");
				assert.ok(doc);
				const a = new TextClient(await doc.textOpen({}, context));
				const b = new TextClient(await doc.textOpen({}, context));
				a.edit(changeOf(initial, `Title\n${initial}`));
				b.edit(changeOf(initial, `${initial} and more`));
				const first = a.send();
				const second = b.send();
				assert.ok(first && second);
				assert.deepEqual(await doc.textEdit(first, context), { kind: "applied" });
				assert.deepEqual(await doc.textEdit(first, context), { kind: "applied" });
				assert.deepEqual(await doc.textEdit(second, context), { kind: "applied" });
				a.answered(first.seq);
				b.answered(second.seq);
				for (const viewer of [a, b]) {
					assert.equal(viewer.receive(doc.text.value).kind, "changes");
					assert.equal(viewer.text.toString(), `Title\n${initial} and more`);
					assert.equal(viewer.pending, false);
				}
				await doc.edit(
					{
						edits: [
							{ old: "Body", new: "Editing" },
							{ old: "more", new: "notes" },
						],
					},
					context,
				);
				await assert.rejects(
					doc.edit(
						{
							edits: [
								{ old: "Editing", new: "Lost" },
								{ old: "missing", new: "x" },
							],
						},
						context,
					),
				);
				assert.equal(a.receive(doc.text.value).kind, "changes");
				const markdown = a.text.toString();
				assert.equal(markdown, "Title\nEditing 𐐀 text and notes");
				assert.deepEqual(await doc.readText({}, context), { markdown });
				const snap = await doc.textOpen({ client: a.client }, context);
				assert.deepEqual(new TextClient(snap).ids.saveCompact(), a.ids.saveCompact());
				saved = { workspace, thing, client: a.client, markdown };
				doc.release();
				root.release();
			});
			await run(dir, async (client) => {
				assert.ok(saved);
				const doc = withTicks(
					await client.get(DocumentKind.contract, { workspace: saved.workspace, thing: saved.thing }, context),
					"read",
				);
				assert.ok(doc);
				const opened = await doc.textOpen({ client: saved.client }, context);
				assert.equal(opened.taken, 1);
				assert.equal(opened.client, saved.client);
				assert.equal(opened.snapshot.text, saved.markdown);
				doc.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it(
	"keeps session choices separate from worker observations and derives presence from live holds",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-session-"));
		const folder = join(dir, "cache");
		let workspace!: WorkspaceId;
		let thing!: ThingId;
		try {
			await run(dir, async (client) => {
				const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
				assert.ok(root);
				const made = await root.makeWorkspace({ kind: SessionWorkspace.name, name: "Local", input: {} }, context);
				workspace = made.workspace;
				const session = sessionOf(workspace);
				const things = await client.get(ThingsList, { workspace, from: "here", kind: AgentKind.name }, context, {
					follow: "all",
				});
				thing = things.list.value.rows[0]!.thing;
				const a = withTicks(
					await client.get(AgentKind.contract, { workspace, thing }, context, { follow: "all" }),
					"read",
					"configure",
				);
				assert.ok(a);
				assert.equal(a.main.value, ROOT_MAIN);
				assert.equal(a.conversations.value.rows.length, 0);
				assert.deepEqual(a.settings.value.rows, []);
				const present = await client.get(SessionPresence, { session }, context);
				const here = await client.get(SessionHere, { session }, context, { follow: "all" });
				assert.equal(present.count.value, 1);
				assert.deepEqual(
					here.list.value.rows.map((p) => p.name),
					["Owner"],
				);
				const choice = await client.get(ConversationChoice, { session, conversation: ROOT_MAIN }, context);
				assert.equal(choice.archived.value, false);
				assert.equal(choice.model.value, null);
				const machine = a.location.value!.machine;
				const recent = await client.get(RecentFolders, { machine }, context, { follow: "all" });
				mkdirSync(folder, { recursive: true });
				const location = { folder, machine };
				assert.deepEqual(await a.moveLocation({ conversation: ROOT_MAIN, location }, context), location);
				assert.deepEqual(a.location.value, location);
				assert.equal(recent.folders.value.rows[0], folder);
				await a.setCompaction({ conversation: ROOT_MAIN, compaction: { enabled: false } }, context);
				assert.deepEqual(a.settings.value.rows, [
					{ conversation: ROOT_MAIN, location, compaction: { enabled: false } },
				]);
				await assert.rejects(a.moveLocation({ location: { machine, folder: join(dir, "missing") } }, context));
				assert.deepEqual(a.location.value, location);
				recent.release();
				choice.release();
				here.release();
				present.release();
				a.release();
				things.release();
				root.release();
			});
			await run(dir, async (client) => {
				const a = withTicks(
					await client.get(AgentKind.contract, { workspace, thing }, context, { follow: "all" }),
					"read",
					"configure",
				);
				assert.ok(a);
				assert.equal(a.location.value?.folder, folder);
				assert.deepEqual(a.settings.value.rows[0]?.compaction, { enabled: false });
				assert.equal(await a.moveLocation({ conversation: ROOT_MAIN, location: null }, context), null);
				assert.deepEqual(a.settings.value.rows, [{ conversation: ROOT_MAIN, compaction: { enabled: false } }]);
				a.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

async function eventually(ready: () => boolean, state: () => unknown) {
	const deadline = Date.now() + 12000;
	while (!ready()) {
		if (Date.now() > deadline)
			assert.fail(`Expected live worker state, received ${JSON.stringify(state()).slice(-2500)}`);
		await delay(20);
	}
}

it(
	"runs PsychoScript in a Blood Roam worker, stops an in-flight stream and restores the transcript",
	{ timeout: 50000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam worker-"));
		const requests: { messages: { role: string; content: unknown }[]; tools?: { function: { name: string } }[] }[] =
			[];
		function event(delta: object, finish: string | null = null, usage?: object) {
			return (
				"data: " +
				JSON.stringify({
					id: "test",
					model: "echo",
					object: "chat.completion.chunk",
					choices: [{ index: 0, delta, finish_reason: finish }],
					usage,
				}) +
				"\n\n"
			);
		}
		const server = createServer(async (req, res) => {
			let body = "";
			req.setEncoding("utf8");
			for await (const chunk of req) body += chunk;
			requests.push(JSON.parse(body));
			res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
			res.write(event({ role: "assistant" }));
			if (requests.length === 1) {
				const code = `const file=await tools.read({path:"sample.txt"});
text(file);store("answer", 6*7);
text(await tools.pi__sessions__session__config({}));
text(await tools.pi__sessions__session__configure({thinking:"off"}));
text(await api("pi__markdown_documents__document"));
const {document}=await tools.pi__markdown_documents__document__make({name:"Review",markdown:"First"});
await tools.pi__markdown_documents__document__edit({document,edits:[{old:"First",new:"Edited by agent"}]});
text(await tools.pi__markdown_documents__document__read({document}));
text(await tools.pi__things__workspace__open({thing:document}));
text(await tools.pi__things__workspace__rename({thing:document,name:"Draft note"}));
text(await tools.pi__things__workspace__things({kind:"pi__markdown_documents__document"}));
text(await tools.pi__things__workspace__workspaces({}));
text(await tools.pi__things__workspace__ask({question:"Which branch?",choices:["alpha","beta"]}));return load("answer")`;
				res.write(
					event({
						tool_calls: [
							{
								id: "t1",
								index: 0,
								type: "function",
								function: { name: "codemode", arguments: JSON.stringify({ code }) },
							},
						],
					}),
				);
				res.write(event({}, "tool_calls"));
			} else if (requests.length === 2) {
				res.write(event({ content: "The answer is 42." }));
				res.write(event({}, "stop", { prompt_tokens: 42, completion_tokens: 4, total_tokens: 46 }));
			} else if (requests.length === 5) {
				res.write(event({ content: "Saw the note." }));
				res.write(event({}, "stop"));
			} else if (requests.length === 4) {
				res.write(event({ content: "Received beta." }));
				res.write(event({}, "stop"));
			} else {
				res.write(event({ content: "stream is open" }));
				return;
			}
			res.end("data: [DONE]\n\n");
		});
		let workspace!: WorkspaceId;
		let note!: ThingId;
		const input = { parts: ["read sample"], whenBusy: "followUp", requestId: "question" } as const;
		try {
			server.listen(0, "127.0.0.1");
			await once(server, "listening");
			const address = server.address();
			assert.ok(address && typeof address === "object");
			mkdirSync(join(dir, "agent"));
			const fixture = {
				api: "openai-completions",
				apiKey: "fixture-only",
				baseUrl: `http://127.0.0.1:${address.port}/v1`,
				models: [{ id: "echo" }],
			};
			writeFileSync(join(dir, "agent", "models.json"), JSON.stringify({ providers: { fixture } }));
			writeFileSync(join(dir, "sample.txt"), "unique-local-file");
			await run(dir, async (client) => {
				const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
				assert.ok(root);
				const project = await root.makeWorkspace(
					{ kind: Project.name, name: "Demo", input: { folder: dir } },
					context,
				);
				const here = withTicks(await client.get(Workspace, project, context, { follow: "all" }), "make", "present");
				assert.ok(here);
				const offers = await client.get(SessionModels, { workspace: project.workspace, agents: "new" }, context, {
					follow: "all",
				});
				assert.equal(offers.complete.value, true);
				assert.ok(offers.listed.value.rows.some((row) => row.name === "fixture"));
				assert.equal(offers.granted.has("worker"), false);
				offers.release();
				const made = await here.makeWorkspace(
					{
						kind: SessionWorkspace.name,
						name: "A",
						input: { nameFromFirstMessage: true, model: { provider: "fixture", model: "echo", thinking: "off" } },
					},
					context,
				);
				workspace = made.workspace;
				const session = sessionOf(workspace);
				const chat = withTicks(
					await client.get(AgentConversation, { session, conversation: ROOT_MAIN }, context, { follow: "all" }),
					"send",
					"read",
					"stop",
					"configure",
				);
				assert.ok(chat);
				const shows = withTicks(await client.get(ShownThings, { session }, context), "read");
				assert.ok(shows);
				const heard: ThingId[] = [];
				const watch = await shows.shown.on(({ value }) => {
					heard.push(value.thing);
				}, context);
				const spending = withTicks(await client.get(SessionSpend, { session }, context), "read");
				assert.ok(spending);
				await chat.submit(
					{ parts: ["old discussion"], whenBusy: "followUp", to: "people", requestId: "aside" },
					context,
				);
				assert.equal(requests.length, 0);
				assert.equal(here.children.value.rows[0]?.name, "A");
				await chat.submit({ ...input, parts: [...input.parts] }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("The answer is 42."),
					() => chat.view.value,
				);
				assert.equal(requests.length, 2);
				assert.equal(here.children.value.rows[0]?.name, "read sample");
				assert.match(JSON.stringify(requests[0]?.messages), /old discussion/);
				assert.ok(requests[0]?.tools?.some((t) => t.function.name === "codemode"));
				const result = requests[1]?.messages.find((m) => m.role === "tool");
				assert.match(JSON.stringify(result), /unique-local-file/);
				assert.match(JSON.stringify(result), /42/);
				assert.match(JSON.stringify(result), /Settings written/);
				assert.match(JSON.stringify(result), /pi__markdown_documents__document__read/);
				assert.match(JSON.stringify(result), /Edited by agent/);
				assert.match(JSON.stringify(result), /Draft note/);
				assert.match(JSON.stringify(result), /toolsIn/);
				assert.match(JSON.stringify(result), /inert/);
				const docs = await client.get(ThingsList, { workspace, from: "here", kind: DocumentKind.name }, context, {
					follow: "all",
				});
				note = docs.list.value.rows[0]!.thing;
				assert.equal(docs.list.value.rows[0]!.name, "Draft note");
				assert.deepEqual(heard, [note]);
				await watch.stop();
				shows.release();
				const doc = withTicks(await client.get(DocumentKind.contract, { workspace, thing: note }, context), "read");
				assert.ok(doc);
				assert.deepEqual(await doc.readText({}, context), { markdown: "Edited by agent" });
				doc.release();
				docs.release();
				assert.match(JSON.stringify(result), /open/);
				const inbox = await client.get(RequestInbox, {}, context, { follow: "all" });
				const question = (await inbox.actionablePage({ limit: 2 }, context)).rows[0]!;
				assert.equal(question.description, "Which branch?");
				assert.equal(question.conversation?.session, session);
				assert.ok(question.conversation?.entry);
				inbox.release();
				const page = await chat.entries({ limit: 2 }, context);
				assert.equal(page.more, true);
				assert.equal(page.items.length, 2);
				assert.match(JSON.stringify(page.items.at(-1)), /The answer is 42/);
				await eventually(
					() => !!spending.spend.value?.conversations[0]?.last,
					() => spending.spend.value,
				);
				await chat.submit({ parts: ["wait"], whenBusy: "followUp", requestId: "next" }, context);
				await eventually(
					() => requests.length >= 3,
					() => chat.view.value,
				);
				await chat.submit({ parts: ["put back"], whenBusy: "followUp", requestId: "queued" }, context);
				await chat.abort(context);
				await eventually(
					() => chat.returned.value.length === 1,
					() => chat.view.value,
				);
				assert.equal(chat.returned.value[0]?.said, "put back");
				assert.equal(here.children.value.rows.length, 1);
				spending.release();
				chat.release();
				here.release();
				root.release();
			});
			await run(dir, async (client) => {
				const session = sessionOf(workspace);
				const chat = withTicks(
					await client.get(AgentConversation, { session, conversation: ROOT_MAIN }, context, { follow: "all" }),
					"send",
					"read",
				);
				assert.ok(chat);
				assert.match(JSON.stringify(chat.view.value), /The answer is 42/);
				const item = chat.returned.value[0]!.item;
				assert.equal(await chat.take({ item }, context), true);
				assert.equal(await chat.take({ item }, context), false);
				await chat.submit({ ...input, parts: [...input.parts] }, context);
				const page = await chat.entries({ limit: 100 }, context);
				assert.equal(
					page.items.filter(
						(e) =>
							typeof e === "object" &&
							e !== null &&
							"kind" in e &&
							e.kind === "pi.harness.input" &&
							JSON.stringify(e).includes("read sample"),
					).length,
					1,
				);
				assert.equal(requests.length, 3);
				const inbox = await client.get(RequestInbox, {}, context, { follow: "all" });
				const question = (await inbox.actionablePage({ limit: 2 }, context)).rows[0]!;
				const sheet = withTicks(
					await client.get(RoamRequest, { request: question.request }, context),
					"respond",
					"view",
				);
				assert.ok(sheet);
				await sheet.answer({ answer: { text: "beta" } }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("Received beta."),
					() => chat.view.value,
				);
				const settled = await sheet.read({}, context);
				assert.equal(settled.delivery, "delivered");
				assert.match(JSON.stringify(requests[3]?.messages.at(-1)), /Question status update/);
				assert.match(JSON.stringify(requests[3]?.messages.at(-1)), /beta/);
				const mentions = withTicks(
					await client.get(Mentions, { session, conversation: ROOT_MAIN }, context),
					"send",
				);
				assert.ok(mentions);
				const review = mentionPart(thingMentionType(DocumentKind), { workspace, thing: note }, "R&D");
				const me = mentionPart(PartyMention, { kind: "agent", session }, "Pi");
				const place = mentionPart(WorkspaceMention, { workspace }, "Here");
				const checked = [review, me, place].map(({ type, subject }) => ({ type, subject }));
				assert.deepEqual(
					await mentions.check(
						{
							mentions: [
								...checked,
								{ type: review.type, subject: { thing: note } },
								{ type: review.type, subject: { workspace, thing: "not-here" } },
							],
						},
						context,
					),
					["readable", "readable", "readable", "unavailable", "unavailable"],
				);
				await chat.submit(
					{
						requestId: "references",
						whenBusy: "followUp",
						to: "people",
						parts: [me, " review ", review, " in ", place],
					},
					context,
				);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("Saw the note."),
					() => chat.view.value,
				);
				const sent = JSON.stringify(requests[4]?.messages.at(-1));
				assert.match(sent, /Text now:.*Edited by agent/);
				assert.match(sent, /R&amp;D/);
				assert.match(sent, /You: this session's agent/);
				assert.match(sent, /pi__things__workspace__things/);
				const original = (await chat.entries({ limit: 100 }, context)).items.find((e) =>
					JSON.stringify(e).includes("@Pi review @R&D in @Here"),
				);
				assert.ok(original);
				assert.doesNotMatch(JSON.stringify(original), /Edited by agent/);
				mentions.release();
				sheet.release();
				inbox.release();
				chat.release();
			});
			await run(dir, async (client) => {
				const chat = withTicks(
					await client.get(
						AgentConversation,
						{ session: sessionOf(workspace), conversation: ROOT_MAIN },
						context,
						{ follow: "all" },
					),
					"read",
				);
				assert.ok(chat);
				const page = await chat.entries({ limit: 100 }, context);
				assert.equal(page.items.filter((e) => JSON.stringify(e).includes("pi.things.reply")).length, 1);
				assert.equal(page.items.filter((e) => JSON.stringify(e).includes("pi.things.request")).length, 1);
				assert.equal(requests.length, 5);
				chat.release();
			});
		} finally {
			server.closeAllConnections();
			server.close();
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

it("keeps invitation secrets out of shared snapshots and revokes a persisted link", { timeout: 30000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-invite-"));
	const place = { workspace: PI_WORKSPACE };
	try {
		let url = "";
		await run(dir, async (client) => {
			const home = withTicks(await client.get(Workspace, place, context), "share");
			assert.ok(home);
			const all = await client.get(InviteLinks, place, context, { follow: "all" });
			assert.equal(all.list.value.rows.length, 0);
			const group = await home.makeGroup({ name: "Readers" }, context);
			const issued = await home.invite(
				{ group, note: "Participant", role: "participant", uses: "unlimited" },
				context,
			);
			url = issued.url;
			assert.ok(url.startsWith(`/_pi-roam/invite/#${issued.invite}.`));
			const link = all.list.value.rows[0]!;
			assert.equal(link.invite, issued.invite);
			assert.equal(link.group?.name, "Readers");
			assert.deepEqual(link.by, { kind: "person", person: "local", name: "Owner" });
			assert.equal(JSON.stringify(link).includes(url.split(".").at(-1)!), false);
			const people = await client.get(InviteLink, { ...place, invite: issued.invite }, context, { follow: "all" });
			assert.deepEqual(people.people.value.rows, []);
			people.release();
			all.release();
			home.release();
		});
		await run(dir, async (client) => {
			const home = withTicks(await client.get(Workspace, place, context), "share");
			assert.ok(home);
			const all = await client.get(InviteLinks, place, context, { follow: "all" });
			const { invite } = all.list.value.rows[0]!;
			assert.deepEqual(await home.inviteLink({ invite }, context), { url });
			await home.revokeInvite({ invite, removePeople: true }, context);
			assert.deepEqual(all.list.value.rows, []);
			assert.equal(await home.inviteLink({ invite }, context), null);
			all.release();
			home.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("settles a Pi question across a restart and returns a receipt on retry", { timeout: 30000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-inbox-"));
	const params = { workspace: PI_WORKSPACE };
	const args = {
		type: "pi.things.question",
		input: { question: "Which file?", choices: ["a", "b"] },
		why: "To open it",
		key: "pick",
	};
	try {
		let id = "";
		await run(dir, async (client) => {
			const home = withTicks(await client.get(Workspace, params, context), "request");
			assert.ok(home);
			const inbox = await client.get(RequestInbox, {}, context, { follow: "all" });
			const before = inbox.revision.value;
			const result = await home.raise(args, context);
			id = result.request;
			assert.equal(result.status, "open");
			assert.notEqual(inbox.revision.value, before);
			assert.equal(await inbox.count({}, context), 1);
			const page = await inbox.actionablePage({ limit: 5 }, context);
			assert.equal(page.rows[0]?.request, id);
			assert.equal(page.rows[0]?.description, "Which file?");
			assert.ok(page.rows[0]?.canAnswer);
			home.release();
			inbox.release();
		});
		await run(dir, async (client) => {
			const inbox = await client.get(RequestInbox, {}, context, { follow: "all" });
			const { rows } = await inbox.page({ limit: 5, closed: false }, context);
			const request = rows[0]!.request;
			assert.equal(request, id);
			const sheet = withTicks(await client.get(RoamRequest, { request }, context), "view", "respond", "ask");
			assert.ok(sheet);
			assert.equal((await sheet.read({}, context)).canWithdraw, true);
			await assert.rejects(sheet.answer({ answer: { text: "c" } }, context));
			const final = await sheet.answer({ answer: { text: "b" } }, context);
			assert.equal(final?.kind, "resolved");
			assert.equal(await inbox.count({}, context), 0);
			const closed = await inbox.page({ limit: 5, closed: true }, context);
			assert.deepEqual(closed.rows[0]?.yourAnswer, { text: "b" });
			assert.deepEqual(closed.rows[0]?.outcome, final);
			const home = withTicks(await client.get(Workspace, params, context), "request");
			assert.ok(home);
			assert.deepEqual(await home.raise(args, context), { request, status: "resolved" });
			home.release();
			sheet.release();
			inbox.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it(
	"filters the agent picker by screen and previews moves and nested archives using Pi's v1 lists",
	{ timeout: 30000 },
	async () => {
		const dir = mkdtempSync(join(tmpdir(), "roam-lists-"));
		try {
			await run(dir, async (client) => {
				const root = withTicks(
					await client.get(Workspace, { workspace: PI_WORKSPACE }, context),
					"make",
					"present",
				);
				assert.ok(root);
				const a = await root.makeWorkspace({ kind: Project.name, name: "Alpha", input: { folder: dir } }, context);
				const b = await root.makeWorkspace({ kind: Project.name, name: "Other", input: { folder: dir } }, context);
				const parent = withTicks(await client.get(Workspace, a, context), "make", "move");
				assert.ok(parent);
				const bot = await parent.makeWorkspace({ kind: SessionWorkspace.name, name: "Work", input: {} }, context);
				const note = await parent.makeThing(
					{ kind: DocumentKind.name, name: "Policy", input: { markdown: "Notes" } },
					context,
				);
				const key = { workspace: a.workspace, screen: "one", parent: NO_WORKSPACE };
				const agents = await client.get(AgentsPicker, key, context, { follow: "all" });
				const other = await client.get(AgentsPicker, { ...key, screen: "two" }, context, { follow: "all" });
				assert.equal(agents.list.value.rows[0]!.name, "Work");
				await agents.search({ query: "nobody" }, context);
				assert.equal(agents.list.value.rows.length, 0);
				assert.equal(other.list.value.rows.length, 1);
				await agents.search({ query: "alp" }, context);
				assert.equal(agents.list.value.rows[0]!.name, "Work");
				const preview = await client.get(MovePreview, { parent: a.workspace, ...bot, to: b.workspace }, context);
				assert.deepEqual(
					preview.report.value.things.map((t) => t.thing),
					[note.thing],
				);
				preview.release();
				const history = await client.get(ArchivedList, { workspace: PI_WORKSPACE, screen: "trash" }, context, {
					follow: "all",
				});
				await parent.archiveWorkspace({ ...bot, archived: true }, context);
				assert.equal(history.list.value.rows[0]!.workspace, bot.workspace);
				assert.equal(other.list.value.rows.length, 0);
				await parent.archiveWorkspace({ ...bot, archived: false }, context);
				assert.equal(history.list.value.rows.length, 0);
				const moved = await parent.moveWorkspace({ ...bot, to: b.workspace }, context);
				assert.deepEqual(moved, { roles: 0, invites: 0 });
				assert.equal(agents.list.value.rows.length, 0);
				assert.equal(other.list.value.rows[0]!.place?.name, "Other");
				history.release();
				agents.release();
				other.release();
				parent.release();
				root.release();
			});
		} finally {
			rmSync(dir, { recursive: true, force: true });
		}
	},
);

type ModelTurn = {
	messages: { role: string; content: unknown }[];
	tools?: { function: { name: string; parameters: unknown } }[];
};
type FixtureAnswer = string | { tool: string; args: object };

async function scriptedSession(
	respond: (request: ModelTurn, index: number, path: string, authorization: string) => FixtureAnswer,
	exercise: (client: Host, workspace: WorkspaceId, turns: ModelTurn[], dir: string, baseUrl: string) => Promise<void>,
	reopen?: (client: Host, workspace: WorkspaceId, turns: ModelTurn[]) => Promise<void>,
) {
	const dir = mkdtempSync(join(tmpdir(), "roam-agent-"));
	const turns: ModelTurn[] = [];
	const server = createServer(async (req, res) => {
		let body = "";
		req.setEncoding("utf8");
		for await (const chunk of req) body += chunk;
		if (req.url === "/v1/decision" || req.url === "/v1/image") {
			const payload = JSON.parse(body) as { model: string };
			res.writeHead(200, { "Content-Type": "application/json" });
			const usage = { input: 5, output: 2 };
			const answer =
				payload.model === "judge"
					? { answers: { q: { type: "bool", probability: 0.875 } } }
					: {
							output: ["YQ==", "Yg=="].map((data) => ({ type: "image", mimeType: "image/png", data })),
						};
			res.end(JSON.stringify({ ...answer, usage }));
			return;
		}
		const request = JSON.parse(body) as ModelTurn;
		const reply = respond(request, turns.length, req.url ?? "", req.headers.authorization ?? "");
		turns.push(request);
		res.writeHead(200, { "Content-Type": "text/event-stream" });
		function emit(delta: object, finish_reason: string | null = null) {
			const event = {
				id: "test",
				model: "echo",
				object: "chat.completion.chunk",
				choices: [{ index: 0, delta, finish_reason }],
			};
			res.write(`data: ${JSON.stringify(event)}\n\n`);
		}
		emit({ role: "assistant" });
		if (typeof reply === "string") {
			emit({ content: reply });
			emit({}, "stop");
		} else {
			emit({
				tool_calls: [
					{
						id: `t${turns.length}`,
						index: 0,
						type: "function",
						function: { name: reply.tool, arguments: JSON.stringify(reply.args) },
					},
				],
			});
			emit({}, "tool_calls");
		}
		res.end("data: [DONE]\n\n");
	});
	try {
		server.listen(0, "127.0.0.1");
		await once(server, "listening");
		const address = server.address();
		assert.ok(address && typeof address === "object");
		mkdirSync(join(dir, "agent"));
		const fixture = {
			api: "openai-completions",
			apiKey: "fixture-only",
			baseUrl: `http://127.0.0.1:${address.port}/v1`,
			models: [
				{ id: "echo", name: "Echo Model" },
				{ id: "judge", type: "classifier", api: "pi-decision" },
				{ id: "draw", type: "image", api: "pi-image", output: ["image"] },
			],
		};
		writeFileSync(join(dir, "agent", "models.json"), `// Local test provider\n{"providers":{"fixture":${JSON.stringify(fixture)},},}`);
		let workspace!: WorkspaceId;
		await run(dir, async (client) => {
			const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
			assert.ok(root);
			const project = await root.makeWorkspace(
				{ kind: Project.name, name: "Fixture", input: { folder: dir } },
				context,
			);
			const home = withTicks(await client.get(Workspace, project, context), "make");
			assert.ok(home);
			workspace = (
				await home.makeWorkspace(
					{
						kind: SessionWorkspace.name,
						name: "Review",
						input: { model: { provider: "fixture", model: "echo", thinking: "off" } },
					},
					context,
				)
			).workspace;
			await exercise(client, workspace, turns, dir, fixture.baseUrl);
			home.release();
			root.release();
		});
		if (reopen) await run(dir, (client) => reopen(client, workspace, turns));
	} finally {
		server.closeAllConnections();
		server.close();
		rmSync(dir, { recursive: true, force: true });
	}
}

async function agentView(client: Host, workspace: WorkspaceId) {
	const list = await client.get(ThingsList, { workspace, from: "here", kind: AgentKind.name }, context, {
		follow: "all",
	});
	const thing = list.list.value.rows[0]!.thing;
	list.release();
	const view = withTicks(
		await client.get(AgentKind.contract, { workspace, thing }, context, { follow: "all" }),
		"read",
	);
	assert.ok(view);
	return view;
}

async function mainChat(client: Host, workspace: WorkspaceId) {
	const chat = withTicks(
		await client.get(AgentConversation, { session: sessionOf(workspace), conversation: ROOT_MAIN }, context, {
			follow: "all",
		}),
		"read",
		"send",
		"stop",
	);
	assert.ok(chat);
	return chat;
}

it("updates held model lists and an existing worker after models.json edits, refusals and recovery", {
	timeout: 60000,
}, async () => {
	const received: [string, string][] = [];
	await scriptedSession(
		(_request, index, path, authorization) => {
			received.push([path, authorization]);
			return `Fixture answer ${index + 1}`;
		},
		async (client, workspace, _turns, dir, baseUrl) => {
			const file = join(dir, "agent", "models.json");
			const save = (providers: object) => writeFileSync(file, JSON.stringify({ providers }));
			const offers = await client.get(SessionModels, { workspace, agents: "own" }, context, { follow: "all" });
			assert.equal(offers.complete.value, true);
			assert.equal(offers.granted.has("worker"), false);
			const provider = offers.listed.value.rows.find((row) => row.name === "fixture")?.provider;
			assert.ok(provider);
			const held = await client.get(ModelProviderModels, { provider }, context, { follow: "all" });
			const state = () => ({ listed: offers.listed.value, models: held.models.value, defined: held.defined.value });
			const present = () => offers.providers.value.includes(provider);
			assert.equal(present(), true);
			assert.deepEqual(held.models.value.rows.map((row) => row.model), ["echo"]);
			const chat = await mainChat(client, workspace);
			const ask = async (n: number) => {
				await chat.submit({ requestId: `live-${n}`, parts: [`question ${n}`], whenBusy: "followUp" }, context);
				await eventually(() => JSON.stringify(chat.view.value).includes(`Fixture answer ${n}`), () => chat.view.value);
			};
			await ask(1);
			const updated = {
				api: "openai-completions",
				apiKey: "fixture-replaced",
				baseUrl: `${baseUrl}/new`,
				models: [{ id: "echo", name: "Echo Model" }, { id: "other", name: "Other" }],
			};
			save({ fixture: updated, another: updated });
			await eventually(
				() => held.models.value.rows.length === 2 && offers.listed.value.rows.some((row) => row.name === "another"),
				state,
			);
			assert.deepEqual(held.models.value.rows.map((row) => row.model), ["echo", "other"]);
			await ask(2);

			// A destination change leaves every displayed row the same. The definition must still be renewed.
			const revision = held.defined.value;
			const moved = { ...updated, baseUrl: `${baseUrl}/moved` };
			save({ fixture: moved, another: updated });
			await eventually(() => held.defined.value !== revision, state);
			await ask(3);
			save({ fixture: { ...moved, baseUrl: 42 }, another: updated });
			await eventually(() => !present() && held.models.value.rows.length === 0, state);
			assert.ok(offers.listed.value.rows.some((row) => row.name === "another"));
			assert.equal(held.defined.value, "");
			save({ fixture: moved });
			await eventually(() => present() && offers.listed.value.rows.length === 1 && held.models.value.rows.length === 2, state);
			rmSync(file);
			await eventually(() => !present() && held.models.value.rows.length === 0, state);
			save({ fixture: updated });
			await eventually(() => present() && held.models.value.rows.length === 2, state);
			await ask(4);
			assert.deepEqual(received, [
				["/v1/chat/completions", "Bearer fixture-only"],
				["/v1/new/chat/completions", "Bearer fixture-replaced"],
				["/v1/moved/chat/completions", "Bearer fixture-replaced"],
				["/v1/new/chat/completions", "Bearer fixture-replaced"],
			]);
			chat.release();
			held.release();
			offers.release();
		},
	);
});

it(
	"passes a structured one-shot reply back to PsychoScript and keeps the archived conversation on reopen",
	{ timeout: 35000 },
	async () => {
		const code = `const report=await tools.pi__subagents__tools__spawn({name:"reviewer",task:"Classify this text",once:true,tools:[],schema:{type:"object",properties:{category:{type:"string"}},required:["category"],additionalProperties:false}});
 text(report);
 text(await tools.pi__subagents__tools__answer({name:"reviewer"}));
 text(await tools.pi__subagents__tools__list({archived:true}));`;
		await scriptedSession(
			(_request, i) => {
				if (i === 0) return { tool: "codemode", args: { code } };
				if (i === 1) return { tool: "reply", args: { category: "purple" } };
				return "All classified.";
			},
			async (client, workspace, turns) => {
				const chat = await mainChat(client, workspace);
				const view = await agentView(client, workspace);
				await chat.submit({ requestId: "test", parts: ["Classify a sample."], whenBusy: "followUp" }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("All classified.") || turns.length > 3,
					() => ({ turns, chat: chat.view.value, agents: view.subagents.value }),
				);
				assert.equal(turns.length, 3);
				assert.deepEqual(
					turns[1]!.tools?.map((t) => t.function.name),
					["reply"],
				);
				assert.match(JSON.stringify(turns[1]!.tools), /category/);
				assert.match(JSON.stringify(turns[1]!.messages), /Classify this text/);
				assert.doesNotMatch(JSON.stringify(turns[1]!.messages), /Classify a sample/);
				const outcome = JSON.stringify(turns[2]!.messages.find((m) => m.role === "tool"));
				assert.match(outcome, /purple/);
				assert.match(outcome, /reviewer/);
				assert.equal(view.subagents.value.rows.length, 0);
				assert.equal(view.archivedSubagents.value.rows[0]?.name, "reviewer");
				chat.release();
				view.release();
			},
			async (client, workspace, turns) => {
				const view = await agentView(client, workspace);
				const row = view.archivedSubagents.value.rows[0]!;
				assert.equal(row.name, "reviewer");
				const chat = withTicks(
					await client.get(
						AgentConversation,
						{ session: sessionOf(workspace), conversation: row.conversation },
						context,
						{ follow: "all" },
					),
					"read",
				);
				assert.ok(chat);
				assert.match(JSON.stringify(await chat.entries({ limit: 100 }, context)), /purple/);
				assert.equal(turns.length, 3);
				chat.release();
				view.release();
			},
		);
	},
);

it(
	"forks before the calling run, waits for a reply and restores a stopped helper on send",
	{ timeout: 30000 },
	async () => {
		const code = `const first=await tools.pi__subagents__tools__spawn({name:"notes",task:"review-notes",context:"fork",wait:true,tools:["codemode"]});
 text(first);
 text(await tools.pi__subagents__tools__stop({name:"notes",archive:true}));
 text(await tools.pi__subagents__tools__update({name:"notes",tools:[]}));
 text(await tools.pi__subagents__tools__send({to:"notes",message:"finish-notes",wait:true}));`;
		await scriptedSession(
			(_request, i) => {
				switch (i) {
					case 0:
						return "baseline response";
					case 1:
						return { tool: "codemode", args: { code } };
					case 2:
						return "first notes";
					case 3:
						return "last notes";
					default:
						return "notes complete";
				}
			},
			async (client, workspace, turns) => {
				const chat = await mainChat(client, workspace);
				const view = await agentView(client, workspace);
				await chat.submit({ requestId: "seed", parts: ["common context"], whenBusy: "followUp" }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("baseline response"),
					() => chat.view.value,
				);
				await chat.submit({ requestId: "fork", parts: ["unshared instruction"], whenBusy: "followUp" }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("notes complete") || turns.length > 5,
					() => ({
						chat: chat.view.value,
						agents: view.subagents.value,
						turns: turns.map((t) => t.messages.at(-1)),
					}),
				);
				assert.equal(turns.length, 5);
				assert.match(JSON.stringify(turns[2]!.messages), /common context/);
				assert.match(JSON.stringify(turns[2]!.messages), /review-notes/);
				assert.doesNotMatch(JSON.stringify(turns[2]!.messages), /unshared instruction/);
				assert.deepEqual(
					turns[2]!.tools?.map((t) => t.function.name),
					["codemode"],
				);
				assert.equal(turns[3]!.tools?.length ?? 0, 0);
				assert.match(JSON.stringify(turns[3]!.messages), /finish-notes/);
				const result = JSON.stringify(turns[4]!.messages.find((m) => m.role === "tool"));
				assert.match(result, /first notes/);
				assert.match(result, /last notes/);
				assert.equal(view.subagents.value.rows[0]?.forked, true);
				assert.equal(view.archivedSubagents.value.rows.length, 0);
				chat.release();
				view.release();
			},
		);
	},
);

it("delivers a background helper's answer exactly once, including after a restart", { timeout: 30000 }, async () => {
	const code = `text(await tools.pi__subagents__tools__spawn({name:"searcher",task:"independent-task",tools:[]}))`;
	await scriptedSession(
		(request, i) => {
			if (i === 0) return { tool: "codemode", args: { code } };
			if (JSON.stringify(request.messages.at(-1)).includes("independent-task")) return "worker finding";
			if (JSON.stringify(request.messages).includes("worker finding")) return "received report";
			return "queued";
		},
		async (client, workspace, turns) => {
			const chat = await mainChat(client, workspace);
			await chat.submit({ requestId: "background", parts: ["Background review"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("received report"),
				() => ({ chat: chat.view.value, tail: turns.map((t) => t.messages.at(-1)) }),
			);
			const msg = turns
				.at(-1)
				?.messages.find((m) => m.role === "user" && JSON.stringify(m).includes("worker finding"));
			assert.match(JSON.stringify(msg), /searcher/);
			assert.match(JSON.stringify(msg), /answered/);
			chat.release();
		},
		async (client, workspace) => {
			const chat = await mainChat(client, workspace);
			const entries = await chat.entries({ limit: 100 }, context);
			assert.equal(entries.items.filter((e) => JSON.stringify(e).includes("worker finding")).length, 1);
			chat.release();
		},
	);
});

it(
	"applies inherited tool switches and output budgets in the model request and in PsychoScript",
	{ timeout: 30000 },
	async () => {
		let coding: ThingId, mode: ThingId;
		await scriptedSession(
			(_r, i) => {
				if (i === 0)
					return {
						tool: "codemode",
						args: {
							code: `text(await tools.pi__tools__coding__config({thing:${JSON.stringify(coding)}}));
text(await tools.pi__harness__codemode__config({thing:${JSON.stringify(mode)}}));
text(await tools.read({path:"long.txt"}));`,
						},
					};
				if (i === 1) return { tool: "codemode", args: { code: `text("oversized-"+"a".repeat(5000)+"-end")` } };
				return "budget checked";
			},
			async (client, workspace, turns, dir) => {
				writeFileSync(join(dir, "long.txt"), Array.from({ length: 151 }, (_, i) => `line-${i + 1}`).join("\n"));
				const place = withTicks(await client.get(Workspace, { workspace }, context), "make");
				assert.ok(place);
				coding = (
					await place.makeThing(
						{
							kind: CodingToolsKind.name,
							name: "Special",
							input: { disabled: ["bash"], maxLines: 100, maxBytes: 4096 },
						},
						context,
					)
				).thing;
				mode = (
					await place.makeThing(
						{ kind: CodemodeKind.name, name: "Short replies", input: { maxOutputTokens: 500 } },
						context,
					)
				).thing;
				const chat = await mainChat(client, workspace);
				await chat.submit({ requestId: "test", parts: ["Check limits"], whenBusy: "followUp" }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("budget checked"),
					() => chat.view.value,
				);
				const direct = turns[0]!.tools!.map((t) => t.function.name);
				assert.ok(direct.includes("read") && !direct.includes("bash") && !direct.includes("powershell"));
				const read = JSON.stringify(turns[1]!.messages.at(-1));
				assert.match(read, /maxLines/);
				assert.match(read, /maxOutputTokens/);
				assert.match(read, /line-100/);
				assert.doesNotMatch(read, /line-101/);
				assert.match(read, /offset=101/);
				const clipped = JSON.stringify(turns[2]!.messages.at(-1));
				assert.ok(clipped.length < 3500, clipped.slice(-300));
				assert.match(clipped, /truncat|limit|omitted/i);
				chat.release();
				place.release();
			},
		);
	},
);

it(
	"reads project instructions, lists live skills and expands typed templates with mentions",
	{ timeout: 30000 },
	async () => {
		await scriptedSession(
			(_request, i) => `Read resources ${i}`,
			async (client, workspace, turns, dir) => {
				const holder = await agentView(client, workspace);
				const place = withTicks(await client.get(Workspace, { workspace }, context), "make");
				assert.ok(place);
				const params = { workspace, machine: holder.location.value!.machine, folder: dir };
				const skills = join(dir, ".pi", "skills"),
					prompts = join(dir, ".pi", "prompts");
				mkdirSync(join(skills, "hidden"), { recursive: true });
				mkdirSync(join(skills, "bad"), { recursive: true });
				mkdirSync(prompts);
				const instructions = join(dir, "AGENTS.override.md");
				writeFileSync(join(dir, "AGENTS.md"), "ordinary-ignore");
				writeFileSync(instructions, "override-custom");
				writeFileSync(
					join(prompts, "check.md"),
					"---\nargument-hint: task\ndescription: Check a task\n---\nApply $2 before $1 then $2",
				);
				writeFileSync(
					join(skills, "hidden", "SKILL.md"),
					"---\ndescription: never advertised\ndisable-model-invocation: true\n---\nprivate skill text",
				);
				writeFileSync(join(skills, "visible.md"), "---\ndescription: offered skill\n---\nvisible details");
				writeFileSync(join(skills, "bad", "SKILL.md"), "no description");
				const files = await client.get(AgentsFilesList, params, context);
				const found = await client.get(SkillsList, params, context);
				const templates = await client.get(TemplatesList, params, context);
				assert.equal(files.looked.value.kind, "found");
				assert.ok(files.looked.value.files.some((f) => f.path === instructions));
				assert.equal(templates.looked.value.kind, "found");
				assert.equal(templates.looked.value.templates.find((t) => t.name === "check")?.argumentHint, "task");
				assert.equal(found.looked.value.kind, "found");
				assert.ok(found.looked.value.skills.some((s) => s.disableModelInvocation && s.name === "hidden"));
				assert.ok(found.looked.value.skipped.some((s) => s.path.endsWith(join("bad", "SKILL.md"))));
				const chat = await mainChat(client, workspace);
				const preview = withTicks(
					await client.get(Mentions, { session: sessionOf(workspace), conversation: ROOT_MAIN }, context),
					"send",
				);
				assert.ok(preview);
				const skill = mentionPart(SkillMention, { name: "hidden" }, "helper name");
				const check = { mentions: [{ type: skill.type, subject: skill.subject }] };
				assert.deepEqual(await preview.check(check, context), ["readable"]);
				const send = {
					requestId: "read",
					whenBusy: "followUp" as const,
					parts: ['/check "the file" ', skill, " left"],
				};
				await chat.submit(send, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("Read resources 0"),
					() => chat.view.value,
				);
				const first = JSON.stringify(turns[0]!.messages);
				assert.match(first, /override-custom/);
				assert.doesNotMatch(first, /ordinary-ignore/);
				assert.match(first, /offered skill/);
				assert.doesNotMatch(first, /never advertised/);
				assert.match(first, /Apply @helper name before the file then @helper name\\nleft/);
				assert.equal(first.split("private skill text").length, 2);
				writeFileSync(join(skills, "new.md"), "---\ndescription: recent\n---\nnew body");
				await eventually(
					() => found.looked.value.kind === "found" && found.looked.value.skills.some((s) => s.name === "new"),
					() => found.looked.value,
				);
				for (const kind of [SkillsKind, TemplatesKind])
					await place.makeThing({ kind: kind.name, name: "Off", input: { project: false, user: false } }, context);
				await place.makeThing(
					{ kind: AgentsFilesKind.name, name: "No files", input: { workingFolder: false } },
					context,
				);
				assert.deepEqual(await preview.check(check, context), ["unavailable"]);
				await chat.submit({ ...send, requestId: "switched" }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("Read resources 1"),
					() => chat.view.value,
				);
				const second = JSON.stringify(turns[1]!.messages.at(-1));
				assert.match(second, /\/check /);
				assert.doesNotMatch(second, /private skill text/);
				for (const ref of [preview, chat, files, found, templates, place, holder]) ref.release();
			},
		);
	},
);

it(
	"searches its own messages in PsychoScript after a direct handoff and searches the index after restart",
	{ timeout: 30000 },
	async () => {
		const lookup = async (client: Host, workspace: WorkspaceId) => {
			const search = await client.get(SessionSearch, {}, context);
			const results = await search.search({ query: "bramble nebula", limit: 5 }, context);
			assert.equal(results.length, 1);
			const hit = results[0]!;
			assert.equal(hit.session, workspace);
			assert.equal(hit.conversation, ROOT_MAIN);
			assert.equal(hit.role, "user");
			assert.equal(hit.place.title, "Review");
			assert.ok(hit.place.path.some((p) => p.name === "Fixture"));
			assert.match(hit.snippet, /bramble nebula/);
			assert.deepEqual(await search.search({ query: "handoffonly", limit: 5 }, context), []);
			search.release();
		};
		await scriptedSession(
			(_request, i) => {
				if (i === 0) return { tool: "handoff", args: { text: "handoffonly. Find the earlier nebula request." } };
				if (i === 1)
					return {
						tool: "codemode",
						args: {
							code: `const r=await tools.pi__context__tools__search({query:"nebu*"});
text(r);
text(await tools.pi__context__tools__read({mode:"items",entries:r.hits.map(h=>h.entry)}));
text(await tools.pi__context__tools__read({mode:"tail"}));
text(typeof tools.handoff);`,
						},
					};
				return "history checked";
			},
			async (client, workspace, turns) => {
				const chat = await mainChat(client, workspace);
				await chat.submit(
					{ requestId: "history", parts: ["Remember bramble nebula. Please hand off."], whenBusy: "followUp" },
					context,
				);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("history checked"),
					() => chat.view.value,
				);
				assert.equal(turns.length, 3);
				assert.ok(turns[0]!.tools?.some((t) => t.function.name === "handoff"));
				assert.doesNotMatch(JSON.stringify(turns[1]!.messages), /bramble/);
				assert.match(JSON.stringify(turns[1]!.messages), /handoffonly/);
				const result = JSON.stringify(turns[2]!.messages.at(-1));
				assert.match(result, /bramble nebula/);
				assert.match(result, /boundary/);
				assert.match(result, /undefined/);
				await lookup(client, workspace);
				chat.release();
			},
			lookup,
		);
	},
);

it("delivers across Roam sessions and spends exactly one reply grant", { timeout: 45000 }, async () => {
	let a: WorkspaceId, b: WorkspaceId;
	await scriptedSession(
		(request, i) => {
			const last = request.messages.at(-1)!;
			if (i === 0)
				return {
					tool: "codemode",
					args: {
						code: `text(await tools.pi__agent_to_agent__messages__send({session:${JSON.stringify(b)},message:"deliver-one"}));`,
					},
				};
			if (last.role === "tool")
				return JSON.stringify(last).includes("reply-list") ? "recipient done" : "sender done";
			if (JSON.stringify(last).includes("deliver-one"))
				return {
					tool: "codemode",
					args: {
						code: `text("reply-list");
text(await tools.pi__agent_to_agent__messages__list({}));
text(await tools.pi__agent_to_agent__messages__send({session:${JSON.stringify(a)},message:"return-one"}));
try {await tools.pi__agent_to_agent__messages__send({session:${JSON.stringify(a)},message:"second-attempt"})} catch (error){text("second rejected")}
text(await tools.pi__agent_to_agent__messages__list({}));`,
					},
				};
			if (JSON.stringify(last).includes("return-one")) return "reply observed";
			return "unexpected input";
		},
		async (client, workspace, turns) => {
			a = workspace;
			const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
			assert.ok(root);
			b = (
				await root.makeWorkspace(
					{
						kind: SessionWorkspace.name,
						name: "Recipient",
						input: { model: { provider: "fixture", model: "echo", thinking: "off" } },
					},
					context,
				)
			).workspace;
			const main = await mainChat(client, a);
			const inbox = withTicks(await client.get(SessionInbox, { session: sessionOf(a) }, context), "edit");
			assert.ok(inbox);
			assert.deepEqual(inbox.inbox.value, { inbox: "open", set: false, private: false });
			assert.equal((await inbox.setInbox({ inbox: "replies" }, context)).set, true);
			const network = await client.get(NetworkInEffect, { workspace: a }, context);
			assert.equal(network.network.value.kind, "network");
			const target = await mainChat(client, b);
			await main.submit({ requestId: "a2a", parts: ["start exchange"], whenBusy: "followUp" }, context);
			await eventually(
				() =>
					JSON.stringify(main.view.value).includes("reply observed") &&
					JSON.stringify(target.view.value).includes("recipient done"),
				() => ({
					turns: turns.map((t) => JSON.stringify(t.messages.at(-1)).slice(-470)),
					main: main.view.value,
					target: target.view.value,
				}),
			);
			assert.equal(turns.length, 5);
			const results = turns
				.filter((t) => t.messages.at(-1)?.role === "tool")
				.map((t) => JSON.stringify(t.messages.at(-1)));
			const returned = results.find((item) => item.includes("reply-list"));
			assert.ok(returned);
			assert.match(returned, /second rejected/);
			assert.match(returned, /reply/);
			assert.match(returned, /sessions.*\[\]/);
			assert.doesNotMatch(JSON.stringify(main.view.value), /second-attempt/);
			assert.match(JSON.stringify(target.view.value), /deliver-one/);
			for (const ref of [main, target, root, inbox, network]) ref.release();
		},
		async (client, workspace) => {
			const inbox = await client.get(SessionInbox, { session: sessionOf(workspace) }, context);
			assert.equal(inbox.inbox.value.inbox, "replies");
			const main = await mainChat(client, workspace);
			assert.match(JSON.stringify(main.view.value), /return-one/);
			assert.doesNotMatch(JSON.stringify(main.view.value), /second-attempt/);
			main.release();
			inbox.release();
		},
	);
});

it("uses typed model tools with Roam switches and per-session image files", { timeout: 30000 }, async () => {
	await scriptedSession(
		(_request, i) => {
			if (i === 0)
				return {
					tool: "codemode",
					args: {
						code: `
            const listed = await tools.pi__model_tools__tools__models({type:"classifier",query:"judge"})
            text(listed[0].models[0].model)
            const verdict = await tools.pi__model_tools__tools__classify({
              provider:listed[0].provider,model:listed[0].models[0].model,
              state:{text:"an answer"},questions:{q:{type:"bool",instructions:"ok?",criteria:{true:"yes",false:"no"}}}
            })
            text(verdict.answers.q.probability)
            const saved = await tools.pi__model_tools__tools__generate_images({
              provider:"fixture",model:"draw",input:[{type:"text",text:"two points"}],name:"points"
            })
            text(saved.images)
            text(typeof models.classify)`,
					},
				};
			if (i === 2)
				return {
					tool: "codemode",
					args: {
						code: `
            text(typeof tools.pi__model_tools__tools__generate_images)
            text(typeof tools.pi__model_tools__tools__classify)
            text((await tools.pi__model_tools__tools__models({type:"image"})).length)`,
					},
				};
			return i === 1 ? "typed finished" : "limited finished";
		},
		async (client, workspace, turns, dir) => {
			const chat = await mainChat(client, workspace);
			await chat.submit({ requestId: "typed", parts: ["classify and draw"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("typed finished"),
				() => chat.view.value,
			);
			const result = JSON.stringify(turns[1]!.messages.at(-1));
			assert.match(result, /judge/);
			assert.match(result, /0\.875/);
			assert.match(result, /undefined/);
			assert.doesNotMatch(result, /fixture-only|YQ==/);
			const uploads = join(dir, "blood", "uploads", workspace);
			const images = readdirSync(uploads);
			assert.equal(images.length, 2);
			for (const name of images) {
				assert.match(name, /^[a-f0-9]{8}-points(-2)?\.png$/);
				assert.match(result, new RegExp(name));
				assert.equal(readFileSync(join(uploads, name), "utf8"), name.endsWith("-2.png") ? "b" : "a");
			}
			const place = withTicks(await client.get(Workspace, { workspace }, context), "make");
			assert.ok(place);
			await place.makeThing(
				{ kind: ModelToolsKind.name, name: "No images", input: { disabled: ["images"] } },
				context,
			);
			await chat.submit({ requestId: "typed-2", parts: ["check switches"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("limited finished"),
				() => chat.view.value,
			);
			const limited = JSON.stringify(turns[3]!.messages.at(-1));
			assert.match(limited, /undefined.*function.*0/);
			place.release();
			chat.release();
		},
	);
});

it("reads the packaged Roam manual by key, page and section and rejects paths", { timeout: 45000 }, async () => {
	const code = `
 const list=await tools.pi__docs__tools__list({prefix:"pi.canvas"})
 const read=tools.pi__docs__tools__read
 const outline=await read({doc:"pi:target-api",outline:true})
 const first=outline.headings.find(row=>row.title==="1. The model in one page")
 text([list.base[0].doc,list.plugins.length,list.plugins[0].plugin,first.title,outline.pages>1])
 const section=await read({doc:"pi:target-api",section:first.key,part:1})
 text([section.section,section.text.startsWith("## 1."),section.chars>100])
 const plugin=await read({doc:"pi.canvas"})
 text([plugin.title,plugin.text.startsWith("#"),!!plugin.path])
 const intro=await read({doc:"pi:blood",section:"Build and verify"})
 text(intro.text.slice(0,20))
 for(const doc of ["pi:target-api","pi:../agent/models.json","pi.canvas:../../agent/settings"]){
   try{await read({doc});text("unexpected success")}
   catch{ text("refused "+doc) }
 }`;
	await scriptedSession(
		(_request, i) => (i === 0 ? { tool: "codemode", args: { code } } : "manual checked"),
		async (client, workspace, turns) => {
			const chat = await mainChat(client, workspace);
			await chat.submit({ requestId: "manual", parts: ["inspect manual"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("manual checked"),
				() => chat.view.value,
			);
			const answer = JSON.stringify(turns[1]!.messages.at(-1));
			assert.match(answer, /pi:pi-roam.*pi.canvas.*1. The model in one page/);
			assert.match(answer, /h\d+.*true,true/);
			assert.match(answer, /Canvas.*true,true/);
			assert.match(answer, /## Build and verify/);
			assert.equal(answer.split("refused ").length - 1, 3);
			assert.doesNotMatch(answer, /fixture-only|unexpected success/);
			chat.release();
		},
	);
});

it(
	"draws with PsychoScript and exchanges labels, cursors and selections with a live Pi board",
	{ timeout: 60000 },
	async () => {
		const code = `
const {board}=await tools.pi__canvas__board__make({name:"Plan <A>"})
const {items}=await tools.pi__canvas__board__draw({board,items:[
 {kind:"text",x:2,y:3,text:"Oak",size:16},{kind:"line",x1:2,y1:26,x2:60,y2:26,arrow:"both"},
 {kind:"pencil",points:[25,68,29,70,44,77],color:"blue"}]})
await tools.pi__canvas__board__change({board,items:[{item:items[0],text:"Elm"}]})
const clip=await tools.pi__canvas__board__read({board,after:1})
const view=await tools.pi__canvas__board__view({board,region:{x:0,y:0,w:120,h:80}})
text([view.image.mimeType,view.image.data.slice(0,8),view.items[0].text,view.items[0].by.kind,clip.items.length,clip.items[0].points])
await tools.pi__canvas__board__erase({board,items:[items[2]]})
`;
		let saved: ThingId;
		await scriptedSession(
			(_request, i) =>
				i === 0 ? { tool: "codemode", args: { code } } : i === 1 ? "board finished" : "region received",
			async (client, workspace, turns) => {
				const chat = await mainChat(client, workspace);
				await chat.submit({ requestId: "boards", parts: ["make a board"], whenBusy: "followUp" }, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("board finished"),
					() => chat.view.value,
				);
				assert.match(JSON.stringify(turns[1]!.messages.at(-1)), /image\/png.*iVBORw0K.*Elm.*agent.*1,3/);
				const list = await client.get(ThingsList, { workspace, from: "here", kind: BoardKind.name }, context, {
					follow: "all",
				});
				saved = list.list.value.rows[0]!.thing;
				const board = saved as BoardId;
				const tab = "tab_1" as TabId;
				const open = withTicks(
					await client.get(BoardKind.contract, { workspace, thing: saved }, context, { follow: "all" }),
					"draw",
					"wipe",
				);
				assert.ok(open);
				assert.equal(open.items.value.rows.length, 2);
				const item = open.items.value.rows[0]!.id;
				const editor = await client.get(BoardTextView, { workspace, board, item }, context, { follow: "all" });
				const clientText = new TextClient(await editor.textOpen({}, context));
				assert.equal(clientText.text.toString(), "Elm");
				clientText.edit(changeOf("Elm", "Elm 𐐀"));
				const edit = clientText.send();
				assert.ok(edit);
				assert.deepEqual(await editor.textEdit(edit, context), { kind: "applied" });
				const words = (await open.readItems({ first: 1 }, context)).items[0]!.body;
				assert.ok(words.kind === "text");
				assert.equal(words.text, "Elm 𐐀");
				const watcher = await client.get(BoardViewer, { workspace, board, tab }, context);
				const region = { x: 0, y: 0, w: 120, h: 80 };
				await watcher.look({ viewport: region, cursor: { x: 4, y: 6 } }, context);
				await eventually(
					() => open.here.value.some((row) => row.tab === tab),
					() => open.here.value,
				);
				const motion: string[] = [];
				const watch = await open.motion.on(({ value }) => {
					motion.push(`${value.kind}-${value.who.kind}`);
				}, context);
				await open.point({ x: 22, y: 16 }, context);
				await open.sketch({ kind: "end", item }, context);
				await eventually(
					() => motion.length === 2,
					() => motion,
				);
				assert.deepEqual(motion, ["cursor-person", "end-person"]);
				await watch.stop();
				await watcher.leave(context);
				await eventually(
					() => !open.here.value.length,
					() => open.here.value,
				);
				watcher.release();
				editor.release();
				const selection = { region, requestId: "selected", note: "is <that> right?" };
				await open.send(selection, context);
				await eventually(
					() => JSON.stringify(chat.view.value).includes("region received"),
					() => chat.view.value,
				);
				await open.send(selection, context);
				const last = JSON.stringify(turns[2]!.messages);
				assert.match(last, /canvas-send.*Plan &lt;A&gt;.*region.*is &lt;that&gt; right/);
				await open.erase({ items: [item] }, context);
				await open.restore({ items: [item] }, context);
				assert.equal(open.items.value.rows[0]?.id, item);
				assert.equal(turns.length, 3);
				open.release();
				list.release();
				chat.release();
			},
			async (client, workspace) => {
				const open = withTicks(await client.get(BoardKind.contract, { workspace, thing: saved }, context), "read");
				assert.ok(open);
				const body = (await open.readItems({}, context)).items[0]!.body;
				assert.ok(body.kind === "text");
				assert.equal(body.text, "Elm 𐐀");
				open.release();
			},
		);
	},
);

it("keeps a widget version history and relays frame requests only to the open view", { timeout: 60000 }, async () => {
	const make = `
 const {widget}=await tools.pi__html_widgets__widget__make({name:"Choose",html:"<b>Tea</b>"})
 const {version}=await tools.pi__html_widgets__widget__edit({widget,edits:[{old:"Tea",new:"Juice"}]})
 const first=await tools.pi__html_widgets__widget__read({widget,version:1})
 const state=await tools.pi__html_widgets__widget__change_state({widget,ops:[["s",["menu"],["Tea","Juice"]]]})
 text([version,first.html,state.revision])
 `;
	let widget: WidgetId;
	await scriptedSession(
		(_request, i) => {
			if (i === 0) return { tool: "codemode", args: { code: make } };
			if (i === 2)
				return {
					tool: "codemode",
					args: {
						code: `
   const widget=${JSON.stringify(widget)}
   const {frames}=await tools.pi__html_widgets__widget__frames({widget})
   const state=await tools.pi__html_widgets__widget__state({widget})
   const answer=await tools.pi__html_widgets__widget__run({widget,frame:frames[0].frame,code:"selected()"})
   text([frames[0].width,state.revision,answer.ok,answer.value])
   `,
					},
				};
			return i === 1 ? "widget ready" : i === 3 ? "selection checked" : "choice received";
		},
		async (client, workspace, turns) => {
			const chat = await mainChat(client, workspace);
			await chat.submit({ requestId: "widget", parts: ["make"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("widget ready"),
				() => chat.view.value,
			);
			assert.match(JSON.stringify(turns[1]!.messages.at(-1)), /2,.*Tea.*1/);
			const widgets = await client.get(ThingsList, { workspace, from: "here", kind: WidgetKind.name }, context, {
				follow: "all",
			});
			widget = widgets.list.value.rows[0]!.thing as WidgetId;
			const view = withTicks(
				await client.get(WidgetKind.contract, { workspace, thing: widget }, context, { follow: "all" }),
				"write",
			);
			assert.ok(view);
			assert.equal(view.newest.value.version, 2);
			await assert.rejects(view.frame({}, context), { code: "forbidden" });
			const state = await view.changeState({ ops: [["s", ["selected"], "Tea"]] }, context);
			assert.equal(state.revision, 2);
			await assert.rejects(view.changeState({ ops: [["r", {}]] }, context));
			assert.deepEqual(view.widgetState.value.value.menu, ["Tea", "Juice"]);
			const frame = "view-1" as FrameId;
			const hold = await client.get(WidgetFrame, { workspace, widget, version: 2, frame }, context, {
				follow: "all",
			});
			const absent = await view.run({ frame, code: "selected()" }, context);
			assert.equal(absent.ok, false);
			await hold.seen({ visible: true, width: 320, height: 100 }, context);
			await hold.present({ json: '{"hover":1}' }, context);
			await eventually(
				() => view.present.value.length === 1,
				() => view.present.value,
			);
			assert.deepEqual(view.present.value[0]?.value, { hover: 1 });
			const wait = view.run({ frame, code: "sum()" }, context);
			await eventually(
				() => hold.asks.value.length === 1,
				() => hold.asks.value,
			);
			const first = hold.asks.value[0]!;
			assert.equal(first.code, "sum()");
			await hold.answer({ id: first.id, ok: true, json: "42" }, context);
			assert.deepEqual(await wait, { ok: true, value: 42 });
			const timeout = await view.run({ frame, code: "nop()", waitMs: 100 }, context);
			assert.ok(!timeout.ok);
			assert.match(timeout.error, /time/);
			await chat.submit({ requestId: "widget-read", parts: ["check"], whenBusy: "followUp" }, context);
			await eventually(
				() => hold.asks.value.some((row) => row.code === "selected()"),
				() => [hold.asks.value, turns.at(-1)?.messages.at(-1)],
			);
			const wanted = hold.asks.value.find((row) => row.code === "selected()")!;
			await hold.answer({ id: wanted.id, ok: true, json: '"Tea"' }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("selection checked"),
				() => chat.view.value,
			);
			assert.match(JSON.stringify(turns[3]!.messages.at(-1)), /320,2,true,.*Tea/);
			await view.send({ version: 2, json: '{"choice":"Tea"}', requestId: "one" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("choice received"),
				() => chat.view.value,
			);
			assert.match(JSON.stringify(turns[4]!.messages), /widget-send.*choice.*Tea/);
			const closed = view.run({ frame, code: "probe()" }, context);
			await eventually(
				() => hold.asks.value.length === 1,
				() => hold.asks.value,
			);
			await hold.closed(context);
			assert.equal((await closed).ok, false);
			await eventually(
				() => view.frames.value.length === 0 && view.present.value.length === 0,
				() => view.frames.value,
			);
			hold.release();
			view.release();
			widgets.release();
			chat.release();
		},
		async (client, workspace) => {
			const view = withTicks(await client.get(WidgetKind.contract, { workspace, thing: widget }, context), "write");
			assert.ok(view);
			assert.equal(view.newest.value.version, 2);
			assert.equal(view.widgetState.value.revision, 2);
			assert.equal(view.frames.value.length, 0);
			view.release();
		},
	);
});

it("browses Files through the device catalog, pages a directory and searches paths", { timeout: 45000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-files-"));
	try {
		const path = join(dir, "picker");
		const chapter = join(path, "chapter");
		const source = join(chapter, "conclusion.md");
		mkdirSync(chapter, { recursive: true });
		writeFileSync(source, "\ufeffChapter one");
		writeFileSync(join(path, "binary"), Buffer.of(0, 1, 2));
		writeFileSync(join(path, "big"), Buffer.alloc(1048577, 66));
		writeFileSync(join(path, ".editorconfig"), "root = true");
		writeFileSync(join(path, ".ignored"), "hidden");
		for (let i = 0; i < 207; i++) writeFileSync(join(path, `note-${i}.txt`), "");
		await run(dir, async (client) => {
			const root = await client.get(Workspace, { workspace: PI_WORKSPACE }, context);
			const workspace = root.info.value.workspace;
			const devices = await client.get(Machines, { workspace }, context, { follow: "all" });
			const device = devices.machines.value.rows.find((row) => row.status === "ready" && row.access === "use");
			assert.ok(device);
			const at = { workspace, machine: device.machine };
			const files = await client.get(Files, at, context, { follow: "all" });
			assert.equal(files.home.value.kind, "found");
			assert.equal(files.access.value.kind, "use");
			const folder = await files.folder({ path }, context);
			const list = await client.get(
				FolderListing,
				{ ...at, path: folder, folders: false, hidden: false, screen: "test" },
				context,
				{ follow: "all" },
			);
			assert.equal(list.status.value.kind, "read");
			assert.equal(list.entries.value.rows.length, 200);
			assert.ok(list.entries.value.moreAfter);
			assert.equal(list.entries.value.rows[0]?.name, "chapter");
			assert.ok(list.entries.value.rows.some((row) => row.name === ".editorconfig"));
			assert.ok(!list.entries.value.rows.some((row) => row.name === ".ignored"));
			await list.more({}, context);
			assert.equal(list.entries.value.rows.length, 211);
			assert.equal(list.entries.value.moreAfter, false);
			const found = await files.search({ folder, query: "conclusion" }, context);
			assert.deepEqual(
				found.files.map((item) => item.path),
				["chapter/conclusion.md"],
			);
			const names = await files.complete({ folder, prefix: "chp" }, context);
			assert.deepEqual(
				names.entries.map((item) => item.name),
				["chapter"],
			);
			const ref = await client.get(FileShown, { ...at, path: source }, context, { follow: "all" });
			const info = await files.info({ path: source }, context);
			assert.equal(info.name, "conclusion.md");
			assert.equal(ref.entry.value.kind, "found");
			assert.deepEqual(await files.read({ path: source }, context), { kind: "text", size: 14, text: "Chapter one" });
			assert.deepEqual(await files.read({ path: join(path, "binary") }, context), { kind: "download", size: 3 });
			assert.deepEqual(await files.read({ path: join(path, "big") }, context), { kind: "download", size: 1048577 });
			const target = join(path, "one", "two");
			assert.deepEqual(await files.nearestFolder({ path: target }, context), { missing: ["one", "two"] });
			assert.equal((await files.entry({ folder, name: "one" }, context)).kind, "absent");
			const made = await files.makeFolder({ path: target }, context);
			assert.equal(made, join(folder, "one", "two"));
			assert.equal((await files.entry({ folder, name: "one" }, context)).kind, "present");
			await list.refresh({}, context);
			assert.equal(list.entries.value.rows.length, 212);
			await assert.rejects(files.download({ path: source }, context), { code: "forbidden" });
			ref.release();
			list.release();
			files.release();
			devices.release();
			root.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});


it("checks and expands model and thinking mentions through the original contracts", { timeout: 35000 }, async () => {
	await scriptedSession(
		(_request, i) => `Read mention ${i}`,
		async (client, workspace, turns) => {
			const chat = await mainChat(client, workspace);
			const mentions = withTicks(
				await client.get(Mentions, { session: sessionOf(workspace), conversation: ROOT_MAIN }, context),
				"send",
			);
			assert.ok(mentions);
			const model = mentionPart(
				ModelMention,
				{ provider: "fixture" as ProviderId, model: "echo" as ModelId },
				"Echo Model",
			);
			const missing = mentionPart(
				ModelMention,
				{ provider: "fixture" as ProviderId, model: "missing" as ModelId },
				"Missing",
			);
			const thinking = mentionPart(ThinkingMention, { level: "high" }, "thinking high");
			const malformed = {
				kind: "mention" as const,
				type: ModelMention.name,
				subject: { provider: "fixture" },
				label: "Broken",
			};
			assert.deepEqual(
				await mentions.check(
					{
						mentions: [
							{ type: model.type, subject: model.subject },
							{ type: missing.type, subject: missing.subject },
							{ type: thinking.type, subject: thinking.subject },
							{ type: thinking.type, subject: { level: "extreme" } },
							{ type: malformed.type, subject: malformed.subject },
						],
					},
					context,
				),
				["readable", "unavailable", "readable", "unavailable", "unavailable"],
			);
			await assert.rejects(
				chat.submit(
					{
						requestId: "malformed",
						whenBusy: "followUp",
						parts: [malformed],
					},
					context,
				),
				{ code: "invalid", reason: "args" },
			);
			await chat.submit(
				{
					requestId: "models",
					whenBusy: "followUp",
					parts: [model, " and ", thinking, " and ", missing],
				},
				context,
			);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("Read mention 0"),
				() => chat.view.value,
			);
			const sent = JSON.stringify(turns[0]!.messages.at(-1));
			assert.match(sent, /type=\\"pi__providers__model\\"/);
			assert.match(sent, /provider=\\"fixture\\" model=\\"echo\\" name=\\"Echo Model\\" providerName=\\"fixture\\"/);
			assert.match(sent, /type=\\"pi__providers__thinking\\"/);
			assert.match(sent, /level=\\"high\\"/);
			assert.match(sent, /available=\\"false\\" reason=\\"not offered to this session's agents/);
			assert.doesNotMatch(sent, /name=\\"Missing\\"/);
			mentions.release();
			chat.release();
		},
	);
});

it("expands file mentions with send-time permission checks and reads them as tools do", { timeout: 35000 }, async () => {
	await scriptedSession(
		(_request, i) => `Read file ${i}`,
		async (client, workspace, turns, dir) => {
			const holder = await agentView(client, workspace);
			const place = withTicks(await client.get(Workspace, { workspace }, context), "make");
			assert.ok(place);
			const machine = holder.location.value!.machine;
			const file = join(dir, "deploy.md");
			writeFileSync(file, "step one\nstep two\n");
			const chat = await mainChat(client, workspace);
			const mentions = withTicks(
				await client.get(Mentions, { session: sessionOf(workspace), conversation: ROOT_MAIN }, context),
				"send",
			);
			assert.ok(mentions);
			const ref = mentionPart(FileMention, { machine, path: file }, "deploy.md");
			assert.deepEqual(
				await mentions.check({ mentions: [{ type: ref.type, subject: ref.subject }] }, context),
				["readable"],
			);
			await chat.submit({ requestId: "file", whenBusy: "followUp", parts: [ref] }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("Read file 0"),
				() => chat.view.value,
			);
			const sent = JSON.stringify(turns[0]!.messages.at(-1));
			assert.match(sent, /step one\\nstep two/);
			assert.match(sent, /pi__files__file/);
			assert.match(sent, /machine=/);
			assert.match(sent, /path=/);
			mentions.release();
			chat.release();
			place.release();
			holder.release();
		},
	);
});


it("opens, renames and closes a session terminal through the original contract", { timeout: 35000 }, async () => {
	await scriptedSession(
		(_request, i) => `Terminal ${i}`,
		async (client, workspace, _turns, dir) => {
			const holder = await agentView(client, workspace);
			const machine = holder.location.value!.machine;
			const terminals = await client.get(Terminals, { session: sessionOf(workspace) }, context, { follow: "all" });
			const opened = await terminals.open({ at: { machine, folder: dir }, name: "dev", size: { cols: 80, rows: 24 } }, context);
			assert.ok(opened.terminal);
			await assert.rejects(terminals.attach(opened, context), { code: "forbidden" });
			await eventually(
				() => terminals.terminals.value?.rows.length === 1,
				() => terminals.terminals.value,
			);
			await terminals.rename({ terminal: opened.terminal, name: "renamed" }, context);
			assert.equal(terminals.terminals.value?.rows[0]?.name, "renamed");
			await terminals.resize({ terminal: opened.terminal, cols: 100, rows: 30, by: { kind: "fit" } }, context);
			const closed = await terminals.close({ terminal: opened.terminal, force: true }, context);
			assert.deepEqual(closed, { kind: "closed" });
			await eventually(
				() => terminals.terminals.value?.rows.length === 0,
				() => terminals.terminals.value,
			);
			terminals.release();
			holder.release();
		},
	);
});

it("attaches terminal viewers once, hands over resize control and reconnects to the ended screen", { timeout: 60000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-attach-"));
	try {
		await runHttp(dir, async (client, port) => {
			const root = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
			assert.ok(root);
			const made = await root.makeWorkspace({ kind: SessionWorkspace.name, name: "Local", input: {} }, context);
			const machines = await client.get(Machines, made, context, { follow: "all" });
			const device = machines.machines.value.rows.find((row) => row.status === "ready" && row.access === "use");
			assert.ok(device);
			const session = sessionOf(made.workspace);
			const terminals = await client.get(Terminals, { session }, context, { follow: "all" });
			const opened = await terminals.open({ at: { machine: device.machine, folder: dir }, size: { cols: 80, rows: 24 } }, context);
			const attach = async () => {
				const { url } = await terminals.attach(opened, context);
				assert.ok(url.startsWith(`/x/pi.terminals/attach/${session}/${opened.terminal}?pi-roam-token=`));
				const socket = new WebSocket(`ws://127.0.0.1:${port}${url}`);
				socket.binaryType = "arraybuffer";
				const events: { type: string; cols?: number; rows?: number; drive?: number | null }[] = [];
				let text = "";
				let closed = 0;
				socket.onclose = (e) => { closed = e.code; };
				socket.onmessage = ({ data }) => {
					if (typeof data === "string") {
						events.push(JSON.parse(data));
						return;
					}
					const frame = new Uint8Array(data);
					events.push({ type: "binary" });
					text += new TextDecoder().decode(frame);
					if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ack", bytes: frame.byteLength }));
				};
				const state = () => ({ events, text, closed });
				await eventually(() => events.length >= 2, state);
				assert.equal(events[0]!.type, "snapshot");
				assert.equal(events[1]!.type, "binary");
				return { socket, events, state, url };
			};
			const first = await attach();
			assert.deepEqual(first.events[0], { type: "snapshot", cols: 80, rows: 24 });
			await eventually(() => first.events.some((e) => e.drive === 1), first.state);
			assert.equal((await fetch(`http://127.0.0.1:${port}${first.url}`)).status, 401);
			const second = await attach();
			// A wrapped Bash prompt can move up and overwrite the result when readline redraws after widening.
			const command = process.platform === "win32" ? "echo VIEWER-42" : "PS1='> '; echo VIEWER-$((32+10))";
			second.socket.send(new TextEncoder().encode(`${command}\r`));
			await eventually(() => first.state().text.includes("VIEWER-42"), first.state);
			await eventually(() => second.events.some((e) => e.drive === 2), second.state);
			await eventually(() => first.events.some((e) => e.type === "driving" && e.drive === null), first.state);
			await terminals.resize({ ...opened, cols: 90, rows: 25, by: { kind: "drive", drive: 1 } }, context);
			await terminals.resize({ ...opened, cols: 100, rows: 30, by: { kind: "drive", drive: 2 } }, context);
			for (const viewer of [first, second]) {
				await eventually(() => viewer.events.some((e) => e.type === "size" && e.cols === 100 && e.rows === 30), viewer.state);
				assert.ok(!viewer.events.some((e) => e.cols === 90));
			}
			second.socket.close();
			await eventually(() => first.events.some((e) => e.drive === 3), first.state);
			first.socket.send(new TextEncoder().encode("exit\r"));
			await eventually(() => first.state().closed === 4000, first.state);
			assert.equal(first.events.at(-1)?.type, "ended");
			const ended = await attach();
			await eventually(() => ended.state().closed === 4000, ended.state);
			assert.equal(ended.events.at(-1)?.type, "ended");
			assert.match(ended.state().text, /VIEWER-42/);
			await eventually(() => terminals.terminals.value.rows[0]?.run.kind === "ended", () => terminals.terminals.value);
			const unused = await terminals.attach(opened, context);
			await terminals.close({ ...opened, force: true }, context);
			const gone = new WebSocket(`ws://127.0.0.1:${port}${unused.url}`);
			const closed = await new Promise<CloseEvent>((resolve) => { gone.onclose = resolve; });
			assert.equal(closed.code, 4404);
			terminals.release();
			machines.release();
			root.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("runs terminal tools from PsychoScript in a session worker", { timeout: 45000 }, async () => {
	const code = `const r = await tools.pi__terminals__tools__open({name:"dev", command:"echo TERM-OK", match:"TERM-OK", timeout:10});
text(r.output);
const c = await tools.pi__terminals__tools__capture({window:"dev", scrollback:0});
text(c.output);
const l = await tools.pi__terminals__tools__list({});
text(l.windows.length);
const x = await tools.pi__terminals__tools__close({window:"dev"});
text(x.window);`;
	await scriptedSession(
		(_request, i) => (i === 0 ? { tool: "codemode", args: { code } } : "terminal checked"),
		async (client, workspace, turns) => {
			const chat = await mainChat(client, workspace);
			await chat.submit({ requestId: "term", parts: ["Run a terminal check"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("terminal checked"),
				() => ({ chat: chat.view.value, tail: turns.map((t) => t.messages.at(-1)) }),
			);
			assert.ok(turns[0]!.tools?.some((t) => t.function.name === "codemode"));
			const result = JSON.stringify(turns[1]!.messages.find((m) => m.role === "tool"));
			assert.match(result, /TERM-OK/);
			assert.match(result, /Script completed/);
			assert.match(result, /==> text 4\/4 <==/);
			chat.release();
		},
	);
});

it("reads a git stack and delivers review comments through the original contract", { timeout: 45000 }, async () => {
	await scriptedSession(
		(_request, i) => (i === 0 ? "Review received." : "ok"),
		async (client, workspace, turns, dir) => {
			const git = (...args: string[]) =>
				execFileSync("git", args, {
					cwd: dir,
					env: {
						...process.env,
						GIT_AUTHOR_NAME: "Ann",
						GIT_AUTHOR_EMAIL: "ann@example.com",
						GIT_COMMITTER_NAME: "Ann",
						GIT_COMMITTER_EMAIL: "ann@example.com",
						GIT_CONFIG_NOSYSTEM: "1",
					},
				});
			git("init", "-q", "-b", "main");
			// The fixture also keeps its live server and model settings under this directory.
			writeFileSync(join(dir, ".git", "info", "exclude"), "/blood/\n/agent/\n");
			writeFileSync(join(dir, "a.txt"), "one\ntwo\n");
			git("add", "-A");
			git("commit", "-qm", "Base");
			git("switch", "-qc", "topic");
			writeFileSync(join(dir, "a.txt"), "one\n2\nthree\n");
			git("commit", "-qam", "Change");
			writeFileSync(join(dir, "a.txt"), "one\n2\nthree\nfour\n");
			const holder = await agentView(client, workspace);
			const machine = holder.location.value!.machine;
			const at = { machine, folder: dir };
			const review = await client.get(Vcs, { session: sessionOf(workspace) }, context, { follow: "all" });
			const read = await review.stack({ at }, context);
			assert.equal(read.kind, "repository");
			if (read.kind !== "repository") return;
			assert.equal(read.stack.root, realpathSync(dir));
			assert.equal(read.stack.base?.name, "main");
			assert.deepEqual(
				read.stack.revisions.map((revision) => revision.kind),
				["working", "commit"],
			);
			const range = { from: read.stack.revisions.at(-1)!.revision, to: read.stack.revisions[0]!.revision };
			const { files } = await review.files({ at, range }, context);
			assert.deepEqual(
				files.map((file) => [file.path, file.additions, file.deletions]),
				[["a.txt", 3, 1]],
			);
			const patch = await review.patch({ at, range, path: "a.txt" }, context);
			assert.match(patch.text, /^\+four$/m);
			const made = await review.comment(
				{ at, anchor: { path: "a.txt", side: "new", line: 4, endLine: 4, quote: ["four"], range }, body: "Why?" },
				context,
			);
			await eventually(
				() => review.comments.value?.rows.some((row) => row.comment === made.comment),
				() => review.comments.value,
			);
			assert.equal(review.comments.value?.rows.find((row) => row.comment === made.comment)?.state, "draft");
			const reply = await review.reply({ comment: made.comment, body: "Because." }, context);
			await eventually(
				() => review.comments.value?.rows.some((row) => row.comment === reply.comment),
				() => review.comments.value,
			);
			const chat = await mainChat(client, workspace);
			const sent = await review.send({ requestId: "r1" }, context);
			assert.deepEqual(sent, { sent: 2 });
			await eventually(
				() => turns.length > 0 && JSON.stringify(chat.view.value).includes("Review received."),
				() => ({ turns, chat: chat.view.value }),
			);
			const message = JSON.stringify(turns[0]!.messages.at(-1));
			assert.match(message, /review-comments/);
			assert.match(message, /Why\?/);
			assert.match(message, /Because\./);
			await eventually(
				() => review.comments.value?.rows.every((row) => row.state === "open"),
				() => review.comments.value,
			);
			await review.resolve({ comment: made.comment, resolved: true }, context);
			await eventually(
				() => review.comments.value?.rows.find((row) => row.comment === made.comment)?.state === "resolved",
				() => review.comments.value,
			);
			await review.edit({ comment: made.comment, body: "Edited?" }, context);
			assert.equal(review.comments.value?.rows.find((row) => row.comment === made.comment)?.body, "Edited?");
			await review.remove({ comment: made.comment }, context);
			await eventually(
				() => !review.comments.value?.rows.some((row) => row.comment === made.comment),
				() => review.comments.value,
			);
			await assert.rejects(review.send({ requestId: "r2" }, context));
			git("commit", "-qam", "Four lines");
			git("mv", "a.txt", "renamed file.txt");
			writeFileSync(join(dir, "renamed file.txt"), "one\n2\nthree\nfive\n");
			const working = { from: range.to, to: range.to };
			const moved = await review.files({ at, range: working }, context);
			assert.deepEqual(
				moved.files.map((f) => [f.status, f.previous, f.path, f.additions, f.deletions]),
				[["renamed", "a.txt", "renamed file.txt", 1, 1]],
			);
			const { path, previous } = moved.files[0]!;
			const rename = await review.patch({ at, range: working, path, previous }, context);
			assert.equal(rename.cut, false);
			assert.equal(
				rename.text,
				git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "-M", "--unified=3", "HEAD", "--", previous!, path).toString(),
			);
			chat.release();
			review.release();
			holder.release();
		},
	);
});

it("runs review tools from PsychoScript in a session worker", { timeout: 45000 }, async () => {
	const code = `const made = await tools.pi__vcs__tools__comment({path:"a.txt", line:4, body:"Why?"});
text(made.comment);
const all = await tools.pi__vcs__tools__comments({});
text(all.comments.length);
text(all.comments[0].quote);
const reply = await tools.pi__vcs__tools__reply({comment:made.comment, body:"Because."});
text(reply.comment);
const open = await tools.pi__vcs__tools__comments({});
text(open.comments.length);
const resolved = await tools.pi__vcs__tools__resolve({comment:made.comment});
text(Object.keys(resolved).length);
const left = await tools.pi__vcs__tools__comments({});
text(left.comments.length);`;
	await scriptedSession(
		(_request, i) => (i === 0 ? { tool: "codemode", args: { code } } : "review checked"),
		async (client, workspace, turns, dir) => {
			const git = (...args: string[]) =>
				execFileSync("git", args, {
					cwd: dir,
					env: {
						...process.env,
						GIT_AUTHOR_NAME: "Ann",
						GIT_AUTHOR_EMAIL: "ann@example.com",
						GIT_COMMITTER_NAME: "Ann",
						GIT_COMMITTER_EMAIL: "ann@example.com",
						GIT_CONFIG_NOSYSTEM: "1",
					},
				});
			git("init", "-q", "-b", "main");
			writeFileSync(join(dir, "a.txt"), "one\ntwo\n");
			git("add", "-A");
			git("commit", "-qm", "Base");
			writeFileSync(join(dir, "a.txt"), "one\ntwo\nthree\nfour\n");
			const chat = await mainChat(client, workspace);
			await chat.submit({ requestId: "vcs", parts: ["Review the change"], whenBusy: "followUp" }, context);
			await eventually(
				() => JSON.stringify(chat.view.value).includes("review checked"),
				() => ({ chat: chat.view.value, tail: turns.map((t) => t.messages.at(-1)) }),
			);
			assert.ok(turns[0]!.tools?.some((t) => t.function.name === "codemode"));
			const result = JSON.stringify(turns[1]!.messages.find((m) => m.role === "tool"));
			assert.match(result, /Script completed/);
			assert.match(result, /four/);
			assert.match(result, /==> text 5\/7 <==\\n2/);
			assert.match(result, /==> text 7\/7 <==\\n0/);
			chat.release();
		},
	);
});


it("redeems device links over HTTP, publishes counts and ends only the chosen browser's connections", { timeout: 35000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-signins-"));
	try {
		await runHttp(dir, async (client, port) => {
			const origin = `http://127.0.0.1:${port}`;
			const path = `${origin}/_pi-roam/sign-in/link/`;
			const page = await fetch(path);
			assert.equal(page.status, 200);
			const html = await page.text();
			const nonce = /nonce="([^"]+)"/.exec(html)?.[1];
			assert.ok(nonce && page.headers.get("content-security-policy")?.includes(`'nonce-${nonce}'`));
			assert.match(html, /history\.replaceState/);
			assert.equal((await fetch(`${origin}/_p4/sign-in/owner/link.css`)).status, 200);
			const mine = await client.get(MySignIns, {}, context, { follow: "all" });
			const people = await client.get(PeopleSignIns, {}, context, { follow: "all" });
			assert.deepEqual(mine.list.value.rows.map(({ provider, label, kind }) => ({ provider, label, kind })),
				[{ provider: "owner", label: "Local", kind: "device" }]);
			await assert.rejects(
				people.endSignIns({ person: people.people.value.rows[0]!.person }, context),
				(error: unknown) => {
					const e = error as { code?: string; details?: unknown };
					assert.equal(e.code, "invalid");
					assert.deepEqual(e.details, {
						message: { namespace: "pi.sign-in", key: "ownerNotSignedOut", params: [] },
					});
					return true;
				},
			);
			const first = await mine.linkDevice({ origin }, context);
			const second = await mine.linkDevice({ origin }, context);
			assert.ok(second.url.startsWith(`${path}#`) && second.expiresAt > Date.now());
			await assert.rejects(mine.linkDevice({ origin: "https://relay.example.net" }, context), { code: "invalid" });
			const post = (url: string, headers: Record<string, string> = {}) => fetch(path, {
				method: "POST", headers: { "content-type": "application/json", "user-agent": "Chrome/124 (Android)", ...headers },
				body: JSON.stringify({ token: new URL(url).hash.slice(1) }),
			});
			assert.equal((await post(first.url)).status, 403);
			assert.equal((await post(second.url, { origin: "https://other.example" })).status, 403);
			assert.equal((await fetch(path, { method: "POST", body: "{" })).status, 400);
			assert.equal((await fetch(path, { method: "POST", body: " ".repeat(1024 * 1024 + 1) })).status, 413);
			const signed = await post(second.url);
			assert.equal(signed.status, 200);
			assert.equal(signed.headers.get("set-cookie"), null);
			const answer = await signed.json() as { token: string; open: string };
			assert.equal(answer.open, "/");
			const id = signInOf(answer.token);
			assert.ok(id);
			const headers = { authorization: `Bearer ${answer.token}` };
			const probe = `${origin}/_pi-roam/signed-in`;
			assert.equal((await fetch(probe)).status, 401);
			const current = await fetch(probe, { headers });
			assert.equal(current.status, 200);
			assert.equal(await current.json(), null);
			const reused = await post(second.url, headers);
			assert.equal(reused.status, 403);
			assert.deepEqual(await reused.json(), { signedIn: "Owner" });
			await eventually(() => people.people.value.rows[0]?.count === 2, () => people.people.value);
			const linked = mine.list.value.rows.find((row) => row.signIn === id);
			assert.ok(linked);
			assert.equal(linked.label, "Chrome · Android");
			assert.equal(linked.kind, "browser");
			assert.deepEqual(linked.via, { namespace: "pi.sign-in", key: "link", params: [] });
			assert.deepEqual(Object.keys(linked).sort(), ["createdAt", "kind", "label", "lastUsedAt", "provider", "signIn", "via"]);
			const socket = new WebSocket(`ws://127.0.0.1:${port}/chord`, ["pi-roam", `pi.token.${answer.token}`]);
			const closed = new Promise<void>((resolve) => socket.addEventListener("close", () => resolve(), { once: true }));
			await new Promise<void>((resolve, reject) => {
				socket.addEventListener("open", () => resolve(), { once: true });
				socket.addEventListener("error", () => reject(new Error("Failed to open signed Chord socket")), { once: true });
			});
			assert.equal(socket.protocol, "pi-roam");
			assert.equal(await mine.revoke({ signIn: id }, context), true);
			await closed;
			assert.equal((await fetch(probe, { headers })).status, 401);
			assert.equal(await mine.revoke({ signIn: id }, context), false);
			const signOut = `${origin}/_pi-roam/sign-out`;
			assert.equal((await fetch(signOut, { method: "POST", headers })).status, 401);
			const next = await mine.linkDevice({ origin }, context);
			const raw = JSON.stringify({ padding: "x".repeat(70000), token: new URL(next.url).hash.slice(1) });
			const body = await new Promise<string>((resolve, reject) => {
				const req = request(path, { method: "POST", headers: { "transfer-encoding": "chunked", expect: "100-continue" } }, (res) => {
					let text = "";
					res.setEncoding("utf8").on("data", (chunk) => { text += chunk; });
					res.on("end", () => res.statusCode === 200 ? resolve(text) : reject(new Error(`HTTP ${res.statusCode}`)));
				});
				req.on("error", reject);
				req.on("continue", () => {
					req.write(raw.slice(0, 35000));
					req.end(raw.slice(35000));
				});
				req.flushHeaders();
			});
			const fresh = { authorization: `Bearer ${JSON.parse(body).token}` };
			assert.equal((await fetch(signOut, { method: "POST", headers: fresh })).status, 204);
			assert.equal((await fetch(signOut, { method: "POST", headers: fresh })).status, 401);
			await eventually(() => people.people.value.rows[0]?.count === 1 && mine.list.value.rows.length === 1, () => people.people.value);
			// The trusted local owner keeps its access after its own local sign-in is revoked.
			const localRow = mine.list.value.rows.find((row) => row.provider === "owner");
			assert.ok(localRow);
			assert.equal(await mine.revoke({ signIn: localRow.signIn }, context), true);
			await eventually(() => people.people.value.rows.length === 0, () => people.people.value);
			const afterLocal = await mine.linkDevice({ origin }, context);
			assert.ok(afterLocal.url.startsWith(path));
			mine.release();
			people.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("redeems browser invite links over HTTP, asks a newcomer's name and signs them in once", { timeout: 35000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-invite-http-"));
	try {
		await runHttp(dir, async (client, port) => {
			const origin = `http://127.0.0.1:${port}`;
			const home = withTicks(await client.get(Workspace, { workspace: PI_WORKSPACE }, context), "make");
			assert.ok(home);
			const place = await home.makeWorkspace(
				{ kind: Project.name, name: "Family", input: { folder: dir } },
				context,
			);
			const placeHome = withTicks(await client.get(Workspace, place, context), "share");
			assert.ok(placeHome);
			const issued = await placeHome.invite({ role: "editor", note: "for Leo" }, context);
			const link = issued.url.split("#")[1]!;
			const page = await fetch(`${origin}/_pi-roam/invite/`);
			assert.equal(page.status, 200);
			const html = await page.text();
			assert.match(html, /<form id=join hidden>/);
			assert.match(html, /location\.hash/);
			const tokenPage = await fetch(`${origin}/_pi-roam/invite/${link}`);
			assert.equal(tokenPage.status, 200);
			assert.match(await tokenPage.text(), /location\.pathname\.slice/);
			const css = await fetch(`${origin}/_p4/invite/link.css`);
			assert.equal(css.status, 200);
			assert.match(await css.text(), /form \{/);
			const post = (body: object, headers: Record<string, string> = {}) =>
				fetch(`${origin}/_pi-roam/invite/`, {
					method: "POST",
					headers: { "content-type": "application/json", ...headers },
					body: JSON.stringify(body),
				});
			const asked = await post({ token: link });
			assert.equal(asked.status, 200);
			assert.deepEqual(await asked.json(), { ask: { note: "for Leo" } });
			assert.equal((await post({ token: link, name: "   " })).status, 400);
			const joined = await post({ token: link, name: "  Leonardo " });
			assert.equal(joined.status, 200);
			assert.equal(joined.headers.get("set-cookie"), null);
			const answer = (await joined.json()) as { token: string; open: string };
			assert.match(answer.open, new RegExp(`^/w/[^/]+/${place.workspace}$`));
			const probe = `${origin}/_pi-roam/signed-in`;
			const signedIn = await fetch(probe, { headers: { authorization: `Bearer ${answer.token}` } });
			assert.equal(signedIn.status, 200);
			assert.equal(await signedIn.json(), null);
			const reused = await post({ token: link }, { authorization: `Bearer ${answer.token}` });
			assert.equal(reused.status, 403);
			assert.deepEqual(await reused.json(), { refused: "invalid", signedIn: "Leonardo" });
			const second = await placeHome.invite({ role: "viewer" }, context);
			const secondLink = second.url.split("#")[1]!;
			const again = await post({ token: secondLink }, { authorization: `Bearer ${answer.token}` });
			assert.equal(again.status, 200);
			assert.match(((await again.json()) as { open: string }).open, new RegExp(`^/w/[^/]+/${place.workspace}$`));
			const oldPage = await fetch(`${origin}/_p4/invite/${link}`);
			assert.equal(oldPage.status, 200);
			assert.match(await oldPage.text(), /fetch\("\/_p4\/invite\/"/);
			placeHome.release();
			home.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("updates the public address, HTTP admission and invite origin together and keeps only saved hosts", { timeout: 35000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-address-"));
	const status = (port: number, host: string, extra: Record<string, string> = {}) =>
		new Promise<number>((resolve, reject) => {
			const req = request({ host: "127.0.0.1", port, path: "/chord", headers: { host, ...extra } }, (res) => {
				res.resume();
				resolve(res.statusCode ?? 0);
			});
			req.on("error", reject);
			req.end();
		});
	const place = { workspace: PI_WORKSPACE };
	try {
		await runHttp(dir, async (client, port) => {
			const list = await client.get(ThingsList, { ...place, kind: PublicAddressKind.name, from: "here" }, context, { follow: "all" });
			assert.equal(list.list.value.rows.length, 1);
			const thing = list.list.value.rows[0]!.thing;
			const address = withTicks(await client.get(PublicAddressKind.contract, { ...place, thing }, context, { follow: "all" }), "edit");
			assert.ok(address);
			const base = await client.get(PublicBase, {}, context, { follow: "all" });
			assert.equal(base.base.value, null);
			assert.deepEqual(address.hosts.value, []);
			assert.deepEqual(address.others.value, ["start.example:8443"]);
			assert.equal(await status(port, "start.example:8443"), 401);
			assert.equal(await status(port, "one.example"), 403);
			assert.equal(await status(port, "localhost"), 403);
			assert.equal(await status(port, `localhost:${port}`, { forwarded: "proto=https" }), 403);
			await assert.rejects(address.change({ add: ["ok.example", "bad.example:443"] }, context), { code: "invalid" });
			assert.deepEqual(address.hosts.value, []);
			await Promise.all([
				address.change({ add: ["one.example", "start.example:8443"] }, context),
				address.change({ add: ["two.example", "one.example"] }, context),
			]);
			assert.deepEqual(address.hosts.value, ["one.example", "start.example:8443", "two.example"]);
			assert.deepEqual(address.others.value, []);
			assert.equal(base.base.value, "https://one.example");
			assert.equal(await status(port, "one.example", { origin: "http://one.example" }), 403);
			assert.equal(await status(port, "ONE.EXAMPLE", { origin: "https://one.example", "x-forwarded-proto": "https" }), 401);
			const home = withTicks(await client.get(Workspace, place, context), "share");
			assert.ok(home);
			const link = await home.invite({ role: "viewer", note: "Test" }, context);
			assert.ok(link.url.startsWith("https://one.example/_pi-roam/invite/#"));
			await address.change({ remove: ["one.example", "start.example:8443"] }, context);
			assert.equal(base.host.value, "https://two.example");
			assert.equal(await status(port, "one.example"), 403);
			assert.equal(await status(port, "start.example:8443"), 401);
			assert.deepEqual(await address.switchTool({ tool: "manage", on: false }, context), ["manage"]);
			home.release();
			base.release();
			address.release();
			list.release();
		}, ["--public-host", "https://Start.Example:08443/foo"]);
		await runHttp(dir, async (client, port) => {
			const list = await client.get(ThingsList, { ...place, kind: PublicAddressKind.name, from: "here" }, context, { follow: "all" });
			const thing = list.list.value.rows[0]!.thing;
			const address = withTicks(await client.get(PublicAddressKind.contract, { ...place, thing }, context, { follow: "all" }), "read");
			assert.ok(address);
			assert.deepEqual(address.others.value, []);
			assert.deepEqual(address.hosts.value, ["two.example"]);
			assert.deepEqual(address.disabled.value, ["manage"]);
			assert.equal(await status(port, "start.example:8443"), 403);
			assert.equal(await status(port, "two.example"), 401);
			address.release();
			list.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("serves signed file downloads, ranges and sandboxed pages over the HTTP host", { timeout: 45000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-http-"));
	try {
		writeFileSync(join(dir, "a.txt"), "0123456789");
		writeFileSync(join(dir, "page.html"), "<p>hi</p>");
		writeFileSync(join(dir, "x.svg"), "<svg/>");
		writeFileSync(join(dir, "beep.wav"), "RIFF");
		await runHttp(dir, async (client, port) => {
			const root = await client.get(Workspace, { workspace: PI_WORKSPACE }, context);
			const workspace = root.info.value.workspace;
			const devices = await client.get(Machines, { workspace }, context, { follow: "all" });
			const device = devices.machines.value.rows.find((row) => row.status === "ready" && row.access === "use");
			assert.ok(device);
			const at = { workspace, machine: device.machine };
			const files = await client.get(Files, at, context, { follow: "all" });
			const base = `http://127.0.0.1:${port}`;
			const { url } = await files.download({ path: join(dir, "a.txt") }, context);
			assert.match(url, /^\/x\/pi\.files\/download\//);
			assert.equal((await fetch(base + url, { headers: { origin: "https://other.example" } })).status, 403);
			const whole = await fetch(base + url);
			assert.equal(whole.status, 200);
			assert.equal(await whole.text(), "0123456789");
			assert.match(whole.headers.get("content-disposition") ?? "", /attachment; filename="a.txt"/);
			assert.equal(whole.headers.get("content-type"), "text/plain");
			assert.equal(whole.headers.get("x-content-type-options"), "nosniff");
			assert.equal((await fetch(base + url)).status, 401);
			const hour = await files.download({ path: join(dir, "a.txt"), lasts: "hour" }, context);
			const first = await fetch(base + hour.url, { headers: { range: "bytes=0-3" } });
			assert.equal(first.status, 206);
			assert.equal(await first.text(), "0123");
			const seek = await fetch(base + hour.url, { headers: { range: "bytes=6-" } });
			assert.equal(seek.status, 206);
			assert.equal(await seek.text(), "6789");
			const past = await fetch(base + hour.url, { headers: { range: "bytes=20-" } });
			assert.equal(past.status, 416);
			const sound = await fetch(base + (await files.download({ path: join(dir, "beep.wav") }, context)).url);
			assert.equal(sound.headers.get("content-type"), "audio/wav");
			const drawing = await fetch(base + (await files.download({ path: join(dir, "x.svg") }, context)).url);
			assert.equal(drawing.headers.get("content-type"), "image/svg+xml");
			assert.match(drawing.headers.get("content-disposition") ?? "", /^attachment;/);
			const page = await files.page({ path: join(dir, "page.html") }, context);
			assert.match(page.url, /^\/x\/pi\.files\/page\//);
			const shown = await fetch(base + page.url);
			assert.equal(shown.status, 200);
			assert.equal(await shown.text(), "<p>hi</p>");
			assert.equal(shown.headers.get("content-type"), "text/html");
			assert.match(shown.headers.get("content-disposition") ?? "", /^inline;/);
			const csp = shown.headers.get("content-security-policy") ?? "";
			assert.match(csp, /(^|; )default-src 'none'(;|$)/);
			assert.match(csp, /(^|; )style-src 'unsafe-inline'(;|$)/);
			assert.match(csp, /(^|; )frame-ancestors 'self'(;|$)/);
			assert.match(csp, /; sandbox$/);
			assert.equal(shown.headers.get("x-frame-options"), "SAMEORIGIN");
			assert.equal(shown.headers.get("x-content-type-options"), "nosniff");
			await assert.rejects(files.page({ path: join(dir, "a.txt") }, context));
			await assert.rejects(files.download({ path: join(dir, "missing") }, context));
			const other = await fetch(base + hour.url.replace("/a.txt?", "/page.html?"));
			assert.equal(other.status, 401);
			const up = await files.upload({ folder: dir, name: "up.txt" }, context);
			assert.match(up.url, /^\/x\/pi\.files\/upload\//);
			const uploaded = await fetch(base + up.url, { method: "PUT", body: "uploaded!" });
			assert.equal(uploaded.status, 200);
			assert.equal(await uploaded.text(), "{}");
			assert.equal(readFileSync(join(dir, "up.txt"), "utf8"), "uploaded!");
			const att = await files.attach({ name: "image.png" }, context);
			assert.match(att.url, /^\/x\/pi\.files\/upload\//);
			assert.ok(att.path.endsWith("image.png"));
			const attached = await fetch(base + att.url, { method: "PUT", body: "pixels" });
			assert.equal(attached.status, 200);
			assert.equal(readFileSync(att.path, "utf8"), "pixels");
			const denied = await new Promise<string>((resolve, reject) => {
				const socket = createConnection(port, "127.0.0.1", () => {
					socket.write(
						`GET /chord HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`,
					);
				});
				let data = "";
				socket.setEncoding("utf8");
				socket.on("data", (chunk) => {
					data += chunk;
					if (data.includes("\r\n\r\n")) {
						socket.end();
						resolve(data);
					}
				});
				socket.on("error", reject);
			});
			assert.match(denied, /^HTTP\/1\.1 401/);
			files.release();
			devices.release();
			root.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});


it("streams signed uploads and ranges while other clients work, and refreshes live file views", { timeout: 45000 }, async () => {
	const dir = realpathSync(mkdtempSync(join(tmpdir(), "roam-stream-")));
	try {
		const name = "文 100%2f #.bin";
		const path = join(dir, name);
		writeFileSync(path, "original");
		await runHttp(dir, async (client, port) => {
			const root = await client.get(Workspace, { workspace: PI_WORKSPACE }, context);
			const workspace = root.info.value.workspace;
			const devices = await client.get(Machines, { workspace }, context, { follow: "all" });
			const device = devices.machines.value.rows.find((row) => row.status === "ready" && row.access === "use");
			assert.ok(device);
			const at = { workspace, machine: device.machine };
			const files = await client.get(Files, at, context, { follow: "all" });
			const shown = await client.get(FileShown, { ...at, path }, context, { follow: "all" });
			const list = await client.get(FolderListing, {
				...at, path: dir, hidden: false, folders: false, screen: "transfer",
			}, context, { follow: "all" });
			const upload = async () => (await files.upload({ folder: dir, name }, context)).url;
			const base = `http://127.0.0.1:${port}`;
			const download = base + (await files.download({ path, lasts: "hour" }, context)).url;
			const head = await fetch(download, { method: "HEAD" });
			assert.equal(head.status, 200, new URL(download).pathname);
			assert.equal(head.headers.get("accept-ranges"), "bytes");
			assert.equal(head.headers.get("content-disposition"),
				`attachment; filename="_ 100%2f #.bin"; filename*=UTF-8''${encodeURIComponent(name)}`);
			const put = await upload();
			const data = Buffer.alloc(300013);
			for (let i = 0; i < data.length; i++) data[i] = i % 256;
			const waiting = request(base + put, { method: "PUT", headers: { Expect: "100-continue", "Transfer-Encoding": "chunked" } });
			try {
				const ready = once(waiting, "continue", { signal: AbortSignal.timeout(5000) });
				waiting.flushHeaders();
				await ready;
				waiting.write(data.subarray(0, 125001));
				const other = await fetch(download, { signal: AbortSignal.timeout(4000) });
				assert.equal(await other.text(), "original");
				assert.equal(readFileSync(path, "utf8"), "original");
				const answer = new Promise<number>((resolve, reject) => {
					waiting.once("response", (res) => {
						res.resume();
						resolve(res.statusCode ?? 0);
					});
					waiting.once("error", reject);
				});
				waiting.end(data.subarray(125001));
				assert.equal(await answer, 200);
			} finally {
				waiting.destroy();
			}
			assert.deepEqual(readFileSync(path), data);
			await eventually(
				() => shown.entry.value.kind === "found" && shown.entry.value.entry.size === data.length &&
					list.entries.value.rows.some((row) => row.name === name && row.size === data.length),
				() => ({ shown: shown.entry.value, list: list.entries.value }),
			);
			const part = await fetch(download, { headers: { range: "bytes=125-250103" } });
			assert.equal(part.status, 206);
			assert.equal(part.headers.get("content-range"), `bytes 125-250103/${data.length}`);
			assert.deepEqual(Buffer.from(await part.arrayBuffer()), data.subarray(125, 250104));
			for (const range of ["bytes=-", "bytes=3-1", "bytes=3-4,7-8", "bytes=3- 4", "items=1-3"]) {
				const whole = await fetch(download, { method: "HEAD", headers: { range } });
				assert.equal(whole.status, 200, range);
				assert.equal(whole.headers.get("content-length"), String(data.length));
			}
			for (const [body, status] of [
				["Content-Length: 2147483649\r\n\r\n", 413],
				["Content-Length: 12\r\n\r\ncut", 400],
				["Transfer-Encoding: chunked\r\n\r\n3\r\ncut\r\n", 400],
				["Transfer-Encoding: chunked\r\n\r\ninvalid\r\n", 400],
			] as const) {
				const url = await upload();
				const socket = createConnection(port, "127.0.0.1");
				socket.end(`PUT ${url} HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\n${body}`);
				let reply = "";
				for await (const chunk of socket) reply += chunk;
				assert.ok(reply.startsWith(`HTTP/1.1 ${status} `), reply);
				assert.deepEqual(readFileSync(path), data);
				assert.ok(!readdirSync(dir).some((entry) => entry.startsWith(".pi-roam-upload-")));
			}
			const place = { workspace: PI_WORKSPACE };
			const things = await client.get(ThingsList, { ...place, kind: PublicAddressKind.name, from: "here" }, context, { follow: "all" });
			const thing = things.list.value.rows[0]!.thing;
			const address = withTicks(await client.get(PublicAddressKind.contract, { ...place, thing }, context), "edit");
			assert.ok(address);
			await address.change({ add: ["put.example"] }, context);
			const partial = createConnection(port, "127.0.0.1");
			try {
				const url = await upload();
				partial.write(`PUT ${url} HTTP/1.1\r\nHost: put.example\r\nContent-Length: 12\r\n\r\ncut`);
				const temps = () => readdirSync(dir).filter((entry) => entry.startsWith(".pi-roam-upload-"));
				await eventually(() => temps().length === 1, temps);
				await address.change({ remove: ["put.example"] }, context);
				let refused = "";
				for await (const chunk of partial) refused += chunk;
				assert.match(refused, /^HTTP\/1\.1 403 /);
				assert.deepEqual(temps(), []);
				assert.deepEqual(readFileSync(path), data);
			} finally {
				partial.destroy();
			}
			address.release();
			things.release();
			list.release();
			shown.release();
			files.release();
			devices.release();
			root.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("records the owner's onboarding progress and reuses the track's live session across restarts", { timeout: 35000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-onboarding-"));
	try {
		let session = "";
		await run(dir, async (client) => {
			const onboarding = await client.get(Onboarding, {}, context, { follow: "all" });
			assert.deepEqual(onboarding.tracks.value, []);
			await onboarding.reach({ track: "coding", step: "tools" }, context);
			await onboarding.finish({ track: "coding" }, context);
			const first = await onboarding.open({ track: "coding" }, context);
			const again = await onboarding.open({ track: "coding" }, context);
			assert.equal(again, first);
			session = first;
			assert.deepEqual(onboarding.tracks.value, [
				{ track: "coding", workspace: first, step: "tools", finished: true },
			]);
			onboarding.release();
		});
		await run(dir, async (client) => {
			const onboarding = await client.get(Onboarding, {}, context, { follow: "all" });
			assert.deepEqual(onboarding.tracks.value, [
				{ track: "coding", workspace: session, step: "tools", finished: true },
			]);
			assert.equal(await onboarding.open({ track: "coding" }, context), session);
			onboarding.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

it("serves the original Vault settings and recovery clients, rotates the file vault and persists the selection", { timeout: 35000 }, async () => {
	const dir = mkdtempSync(join(tmpdir(), "roam-vault-"));
	try {
		let primary = "";
		let recoveryKey = "";
		await run(dir, async (client) => {
			const things = await client.get(ThingsList, { workspace: PI_WORKSPACE, from: "here", kind: NO_KIND }, context, {
				follow: "all",
			});
			const fixed = things.list.value.rows.filter((row) => row.kind === VaultSettingsKind.name);
			assert.deepEqual(
				fixed.map((row) => [row.kind, row.name, row.fixed]),
				[[VaultSettingsKind.name, "Vault", true]],
			);
			assert.equal(readdirSync(dir).filter((name) => name.startsWith(".blood.secrets-key-")).length, 1);
			const settings = await client.get(VaultSettings, {}, context, { follow: "all" });
			const recovery = await client.get(VaultRecovery, {}, context);
			const status = settings.status.value;
			assert.ok(status);
			assert.equal(status.at.kind, "idle");
			assert.equal(status.primaryKind, FileVaultKind.name);
			assert.deepEqual(settings.backends.value, [{ kind: FileVaultKind.name, label: "File vault", selectable: true }]);
			assert.deepEqual(await settings.inventory({}, context), []);
			const oldKey = await recovery.recoveryKey({}, context);
			assert.match(oldKey, /^([0-9A-HJKMNP-TV-Z]{4}-){12}[0-9A-HJKMNP-TV-Z]{4}$/);
			const request = { at: status.at, action: { kind: "start", destination: FileVaultKind.name } } as const;
			const changed = await settings.change(request, context);
			assert.equal(changed?.destination, FileVaultKind.name);
			assert.equal(changed?.rotated, true);
			assert.ok(changed?.recoveryKey);
			assert.notEqual(changed.recoveryKey, oldKey);
			assert.equal(changed.recoveryKey, await recovery.recoveryKey({}, context));
			let after = settings.status.value;
			for (let i = 0; i < 100 && !(after?.at.kind === "idle" && after.at.primary !== status.at.primary); i++) {
				await delay(20);
				after = settings.status.value;
			}
			assert.ok(after?.at.kind === "idle");
			assert.notEqual(after.at.primary, status.at.primary);
			assert.equal(after.primaryKind, FileVaultKind.name);
			primary = after.at.primary;
			recoveryKey = changed.recoveryKey;
			await assert.rejects(settings.change(request, context), { code: "pi.secrets.vault-changed" });
			assert.equal(readdirSync(dir).filter((name) => name.startsWith(".blood.secrets-key-")).length, 2);
			settings.release();
			recovery.release();
			things.release();
		});
		await run(dir, async (client) => {
			const settings = await client.get(VaultSettings, {}, context, { follow: "all" });
			const recovery = await client.get(VaultRecovery, {}, context);
			const status = settings.status.value;
			assert.equal(status?.at.kind, "idle");
			assert.equal(status?.at.primary, primary);
			assert.equal(status?.primaryKind, FileVaultKind.name);
			assert.equal(await recovery.recoveryKey({}, context), recoveryKey);
			assert.deepEqual(await settings.inventory({}, context), []);
			settings.release();
			recovery.release();
		});
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});
