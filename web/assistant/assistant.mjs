// warp-assistant: the playground's assistant for visitors without an Anthropic key of their own (card assistant-proxy).
// No open relay: it answers only the playgrounds' Origins (PLAYGROUND_ORIGIN, space-separated: warp's and wap's), after a Turnstile check (POST /session gives a session token
// for an hour), rate-limited per IP; it pins the model and each task's max_tokens and builds the system prompt itself
// from the asking playground's assistant.json and guides, so a caller chooses only the task, the messages and, for chat, the program.
// POST /messages answers as the Messages API does (errors too: { error: { message } }).
// CORS: ACAO + Cross-Origin-Resource-Policy: cross-origin for that Origin only (the playground is COEP require-corp),
// and every answer Varies on Origin so a foreign refusal is never reused for it (card cors-blocked-request).
// Secrets (wrangler secret put …): ANTHROPIC_API_KEY (from its own Console workspace, with a monthly spend limit),
// TURNSTILE_SECRET, SESSION_SECRET, and OWNER_TOKEN_HASH, the SHA-256 (hex) of the owner's token (the bug button's,
// ~/.config/warp/bug-report-owner-token): that token in place of the Turnstile check opens a session, so the owner never
// sees the challenge (card owner-token-session). Deploy: wrangler deploy (in this folder). Test: node web/assistant/test_assistant.mjs
const MESSAGES_URL = "https://api.anthropic.com/v1/messages";
const API_VERSION = "2023-06-01";
const SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify";
const SESSION_SECONDS = 3600;
const GUIDE_KEPT_MS = 3600 * 1000; // a playground's assistant.json and guides are read again after this
const MAX_MESSAGES = 24;
const MAX_INPUT_CHARACTERS = 24000; // the messages' and the program's text together
const ROLES = ["user", "assistant"];
const NO_THINKING = { type: "disabled" };
const KEY_REFUSED = "The assistant's Anthropic key was refused, so it cannot answer until its owner renews it (warp-assistant-secrets); a key of your own in the ⋯ menu works meanwhile";
const NOT_SET_UP = "The playground's shared assistant is not set up yet: paste your own Anthropic API key into the ⋯ menu.";

export default {
	async fetch(request, env) {
		const origin = request.headers.get("origin");
		const allowed = env.PLAYGROUND_ORIGIN.split(" ").includes(origin);
		// always Vary Origin so a refusal is never reused for the playground; ACAO and CORP only when allowed —
		// the playground is cross-origin isolated (COEP require-corp), so the proxy must opt in as cross-origin
		const withCors = answer => {
			answer.headers.set("vary", "origin");
			if (allowed) {
				answer.headers.set("access-control-allow-origin", origin);
				answer.headers.set("cross-origin-resource-policy", "cross-origin");
			}
			return answer;
		};
		if (!allowed) return withCors(failure(403, "This assistant answers only the warp playground."));
		const answer = request.method === "OPTIONS" ? preflight() : await answered(request, env, origin).catch(problem => problem instanceof Response ? problem : failure(500, problem.message));
		return withCors(answer);
	},
};

const failure = (status, message) => Response.json({ type: "error", error: { type: "proxy", message } }, { status });

const preflight = () => new Response(null, { headers: { "access-control-allow-methods": "POST", "access-control-allow-headers": "authorization, content-type", "access-control-max-age": "86400" } });

async function answered(request, env, origin) {
	if (request.method !== "POST") throw failure(405, "POST /session or /messages.");
	if (!env.ANTHROPIC_API_KEY || !env.TURNSTILE_SECRET || !env.SESSION_SECRET) throw failure(503, NOT_SET_UP);
	const address = request.headers.get("cf-connecting-ip") ?? "";
	if (!(await env.PER_ADDRESS.limit({ key: address })).success) throw failure(429, "Too many requests from this address: wait a minute.");
	const body = await request.json().catch(() => { throw failure(400, "The request is not JSON."); });
	const path = new URL(request.url).pathname;
	if (path === "/session") return Response.json({ session: await openSession(body, address, env) });
	if (path !== "/messages") throw failure(404, "POST /session or /messages.");
	await checkSession(request, address, env);
	return claudeAnswer(body, env, origin);
}

// ---- sessions: one Turnstile check (the owner's token instead), then a token signed for this address that holds an hour ---

async function checkTurnstile(turnstileToken, address, env) {
	const form = new FormData();
	form.append("secret", env.TURNSTILE_SECRET);
	form.append("response", String(turnstileToken ?? ""));
	form.append("remoteip", address);
	const outcome = await (await fetch(SITEVERIFY_URL, { method: "POST", body: form })).json();
	if (!outcome.success) throw failure(403, `The bot check failed (${outcome["error-codes"]?.join(", ")}).`);
}

// only the hash of the owner token is a secret of this Worker: a token that hashes to it is the owner's
async function checkOwnerToken(ownerToken, env) {
	const encoder = new TextEncoder();
	const hashed = await hexSha256(String(ownerToken));
	const expected = String(env.OWNER_TOKEN_HASH ?? "").toLowerCase();
	const matches = hashed.length === expected.length && crypto.subtle.timingSafeEqual(encoder.encode(hashed), encoder.encode(expected));
	if (!matches) throw failure(403, "This is not the owner's token.");
}

async function hexSha256(text) {
	const hashed = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
	return Array.from(hashed, byte => byte.toString(16).padStart(2, "0")).join("");
}

async function openSession({ turnstile, owner_token: ownerToken }, address, env) {
	if (ownerToken === undefined) await checkTurnstile(turnstile, address, env);
	else await checkOwnerToken(ownerToken, env);
	const expires = Math.floor(Date.now() / 1000) + SESSION_SECONDS;
	return `${expires}.${await signature(`${expires}.${address}`, env.SESSION_SECRET)}`;
}

async function checkSession(request, address, env) {
	const [expires, signed = ""] = (request.headers.get("authorization") ?? "").replace(/^Bearer /, "").split(".");
	const expected = await signature(`${expires}.${address}`, env.SESSION_SECRET);
	const encoder = new TextEncoder();
	const valid = Number(expires) > Date.now() / 1000 && signed.length === expected.length && crypto.subtle.timingSafeEqual(encoder.encode(signed), encoder.encode(expected));
	if (!valid) throw failure(401, "No session, or an expired one: the playground opens a new one.");
}

async function signature(text, secret) {
	const encoder = new TextEncoder();
	const key = await crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
	const signed = new Uint8Array(await crypto.subtle.sign("HMAC", key, encoder.encode(text)));
	return btoa(String.fromCharCode(...signed)).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}

// ---- the answer: the task's prompt, model and tokens are this Worker's, only the messages are the caller's ------------

async function claudeAnswer({ task, messages, program = "" }, env, origin) {
	const wellFormed = Array.isArray(messages) && messages.length > 0 && messages.length <= MAX_MESSAGES && typeof program === "string"
		&& messages.every(message => ROLES.includes(message?.role) && typeof message.content === "string");
	if (!wellFormed) throw failure(400, `messages: 1 to ${MAX_MESSAGES} of { role: user or assistant, content: text }; program: text.`);
	const characters = messages.reduce((sum, message) => sum + message.content.length, program.length);
	if (characters > MAX_INPUT_CHARACTERS) throw failure(413, `The program and the messages are longer than ${MAX_INPUT_CHARACTERS} characters.`);
	// the caller's part is checked first; the playground's settings are read only for a well-formed request
	const { settings: ASSISTANT, guide } = await playgroundOf(origin);
	if (!Object.hasOwn(ASSISTANT.tasks, task)) throw failure(400, `Unknown task ${task}: one of ${Object.keys(ASSISTANT.tasks).join(", ")}.`);
	const { tokens, thinking } = ASSISTANT.tasks[task];
	const reply = await fetch(MESSAGES_URL, {
		method: "POST",
		headers: { "x-api-key": env.ANTHROPIC_API_KEY, "anthropic-version": API_VERSION, "content-type": "application/json" },
		body: JSON.stringify({
			model: ASSISTANT.proxy_model,
			system: systemPrompt(task, program, ASSISTANT, guide),
			messages: messages.map(({ role, content }) => ({ role, content })),
			max_tokens: tokens,
			thinking: thinking === false ? NO_THINKING : undefined,
		}),
	});
	// the API refusing this Worker's own key is no fault of the caller's session (a 401 passed on made the page renew
	// its session, a second Turnstile check, in vain): said loudly as the proxy's (card failed-load)
	if (reply.status === 401 || reply.status === 403) {
		const refusal = (await reply.json().catch(() => ({}))).error?.message ?? `HTTP status ${reply.status}`;
		throw failure(502, `${KEY_REFUSED}: ${refusal}`);
	}
	return new Response(reply.body, { status: reply.status, headers: { "content-type": "application/json" } });
}

const playgrounds = new Map(); // origin → { settings, guide, until }: its assistant.json and guides as last read

async function playgroundOf(origin) {
	if (playgrounds.get(origin)?.until > Date.now()) return playgrounds.get(origin);
	const read = async file => {
		const answer = await fetch(`${origin}/${file}`);
		if (!answer.ok) throw failure(502, `The playground's ${file} could not be read (HTTP status ${answer.status}).`);
		return answer.text();
	};
	const settings = JSON.parse(await read("assistant.json"));
	const guide = (await Promise.all(settings.guides.map(read))).filter(Boolean).join("\n\n");
	playgrounds.set(origin, { settings, guide, until: Date.now() + GUIDE_KEPT_MS });
	return playgrounds.get(origin);
}

// the same as web/playground/assistant.js systemPrompt, which builds it for a pasted key: the intro, guide and task
// prompt are a cached prefix (the same bytes call after call), the program (chat) follows it uncached
function systemPrompt(task, program, { intro, tasks }, guide) {
	const fixed = [intro, guide, tasks[task].prompt].filter(Boolean).join("\n\n");
	const shown = tasks[task].program && program ? [{ type: "text", text: program }] : [];
	return [{ type: "text", text: fixed, cache_control: { type: "ephemeral" } }, ...shown];
}
