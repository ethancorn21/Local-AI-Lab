import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFileSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync } from "node:fs";
import { join } from "node:path";

const mark = (msg: string) => {
	const line = `[human] ${msg}`;
	if (process.env.PI_LOOP_MARKERS) appendFileSync(process.env.PI_LOOP_MARKERS, line + "\n");
	else console.error(line);
};

const projectRoot = (): string => {
	try {
		return execFileSync("git", ["rev-parse", "--show-toplevel"], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
	} catch {
		return process.cwd();
	}
};

export default function (pi: ExtensionAPI) {
	const inbox = join(projectRoot(), ".agent", "inbox");
	let ctxRef: any = null;
	let running = false;
	let stopping = false;
	const started = Date.now();
	pi.on("session_start", async (_e: any, ctx: any) => { ctxRef = ctx ?? ctxRef; });
	pi.on("agent_start", async (_e: any, ctx: any) => { ctxRef = ctx ?? ctxRef; running = true; });
	pi.on("turn_start", async (_e: any, ctx: any) => { ctxRef = ctx ?? ctxRef; running = true; });
	pi.on("agent_end", async () => { running = false; });

	const tick = () => {
		if (!running || stopping || !existsSync(inbox)) return;
		let files: string[];
		try {
			files = readdirSync(inbox).filter((f) => /^\d+(\.now)?\.md$/.test(f)).sort();
		} catch {
			return;
		}
		if (!files.length) return;
		const fresh = (f: string) => { try { return statSync(join(inbox, f)).mtimeMs >= started; } catch { return false; } };
		if (files.some((f) => f.endsWith(".now.md") && fresh(f))) {
			stopping = true;
			mark(`interrupt waiting=${files.length}`);
			ctxRef?.abort();
			return;
		}
		mkdirSync(join(inbox, "delivered"), { recursive: true });
		for (const f of files) {
			const text = readFileSync(join(inbox, f), "utf8").trim();
			renameSync(join(inbox, f), join(inbox, "delivered", f));
			if (!text) continue;
			const driver = text.startsWith("[driver]");
			const body = driver ? text.split("\n").slice(1).join("\n").trim() : text;
			pi.sendUserMessage(driver ? `[Message from the driver (the harness), sent while you were working]\n${body}`
				: `[Message from the human, typed while you were working]\n${text}`, { deliverAs: "steer" });
			mark(`delivered ${f} chars=${text.length}`);
		}
	};
	const iv = setInterval(tick, 1000);
	iv.unref();
}
