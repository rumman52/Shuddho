// This module runs only in the Vercel function. Never forward arbitrary request options.
const endpoint = "https://api.deepseek.com/chat/completions";
const system = {
  role: "system",
  content: "You are Rukh AI, a multilingual chat assistant. Reply in the user's language unless asked otherwise. You can only answer in text. You have no access to files, saved chats, browsing or actions.",
};
const json = (data, status = 200) => Response.json(data, { status, headers: { "Cache-Control": "no-store" } });
const fail = status => json({ error: "chat_unavailable" }, status);

function validConversation(payload) {
  const messages = payload?.messages;
  if (!Array.isArray(messages) || Object.keys(payload).length !== 1 ||
      messages.length % 2 !== 1 || messages.length > 9) return false;
  let total = 0;
  return messages.every((item, index) => {
    const role = index % 2 ? "assistant" : "user";
    if (item?.role !== role || Object.keys(item).length !== 2 || typeof item.content !== "string" ||
        !item.content.trim() || item.content.length > (role === "user" ? 4000 : 12000)) return false;
    total += item.content.length;
    return total <= 16000;
  });
}

export function createChatHandler({ getKey, verify, send }) {
  // Burst protection within a warm instance, not a distributed spending limit.
  const counts = new Map();
  let until = 0;
  let requests = 0;
  return async function chat(request) {
    if (request.headers.get("origin") !== new URL(request.url).origin ||
        (request.headers.get("sec-fetch-site") ?? "same-origin") !== "same-origin") return fail(403);
    if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return fail(415);
    const key = getKey()?.trim();
    if (!key) return fail(503);
    if (Number(request.headers.get("content-length")) > 65536) return fail(413);
    let payload;
    try {
      const bytes = await request.arrayBuffer();
      if (bytes.byteLength > 65536) return fail(413);
      payload = JSON.parse(new TextDecoder().decode(bytes));
    } catch { return fail(400); }
    if (!validConversation(payload)) return fail(400);

    try {
      if (!(await verify())) return fail(403);
    } catch { return fail(503); }
    if (request.signal.aborted) return fail(499);
    const now = Date.now();
    if (now >= until) {
      counts.clear();
      requests = 0;
      until = now + 60000;
    }
    const ip = request.headers.get("x-vercel-forwarded-for") || "unknown";
    const count = counts.get(ip) ?? 0;
    if (count >= 8 || requests >= 60) return fail(429);
    counts.set(ip, count + 1);
    requests++;

    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(45000)]);
    try {
      const response = await send(endpoint, {
        method: "POST", redirect: "error", signal,
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
        body: JSON.stringify({
          model: "deepseek-flash", messages: [system, ...payload.messages],
          thinking: { type: "disabled" }, stream: false, max_tokens: 1536,
        }),
      });
      if (!response.ok) return fail(response.status === 429 ? 429 : [401, 402, 403].includes(response.status) ? 503 : 502);
      const choice = (await response.json())?.choices?.[0];
      const reply = choice?.message?.content;
      if (typeof reply !== "string" || !reply.trim() || !["stop", "length"].includes(choice.finish_reason)) return fail(502);
      return json({ reply: reply.trim(), truncated: choice.finish_reason === "length" });
    } catch (error) {
      if (request.signal.aborted) return fail(499);
      return fail(signal.aborted || error?.name === "TimeoutError" ? 504 : 502);
    }
  };
}
