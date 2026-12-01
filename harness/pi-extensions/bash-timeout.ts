import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const DEFAULT_S = Number(process.env.BASH_TIMEOUT ?? 600);

export default function (pi: ExtensionAPI) {
	pi.on("tool_call", async (event: any) => {
		if (event.toolName !== "bash" || !event.input || event.input.timeout !== undefined) return;
		event.input.timeout = DEFAULT_S;
	});
}
