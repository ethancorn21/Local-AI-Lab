import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const BUDGET = Number(process.env.THINKING_BUDGET ?? 16384);

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_request", (event: any) => {
		const p = event.payload;
		if (!p || typeof p !== "object" || !Array.isArray(p.messages)) return;
		if (!p.chat_template_kwargs?.enable_thinking || p.thinking_token_budget !== undefined) return;
		return { ...p, thinking_token_budget: BUDGET };
	});
}
