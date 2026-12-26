// This module runs only in the Vercel function. Never forward arbitrary request options.
const endpoint = "https://api.deepseek.com/chat/completions";
const system = {
  role: "system",
  content: "You are Rukh AI, a multilingual chat assistant. Reply in the user's language unless asked otherwise. You can only answer in text. You have no access to files, saved chats, browsing or actions.",
};
const json = (data, status = 200) => Response.json(data, { status, headers: { "Cache-Control": "no-store" } });
const fail = status => json({ error: "chat_unavailable" }, status);

async function verifyBeforeDeadline(verify, signal) {
  signal.throwIfAborted();
  let timeout;
  let onAbort;
  const interrupted = new Promise((_, reject) => {
    onAbort = () => reject(signal.reason);
    signal.addEventListener("abort", onAbort, { once: true });
    timeout = setTimeout(() => reject(new DOMException("Verification timed out", "TimeoutError")), 8000);
  });
  try {
    return await Promise.race([Promise.resolve().then(() => { signal.throwIfAborted(); return verify(); }), interrupted]);
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", onAbort);
  }
}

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

export function createChatHandler({ getKey, verify, send, observe = () => {} }) {
  // Burst protection within a warm instance, not a distributed spending limit.
  const counts = new Map();
  let until = 0;
  let requests = 0;
  return async function chat(request) {
    const started = Date.now();
    let stage = "request";
    const report = (outcome, status, reason, upstreamStatus) => {
      try {
        observe({ event: "rukh_chat", stage, outcome, elapsed_ms: Math.max(0, Date.now() - started),
          ...(status === undefined ? {} : { status }), ...(reason ? { reason } : {}),
          ...(upstreamStatus === undefined ? {} : { upstream_status: upstreamStatus }) });
      } catch { /* Observability must not change request handling. */ }
    };
    const reject = (status, reason, upstreamStatus) => {
      report("failed", status, reason, upstreamStatus);
      return fail(status);
    };
    report("started");
    if (request.headers.get("origin") !== new URL(request.url).origin ||
        (request.headers.get("sec-fetch-site") ?? "same-origin") !== "same-origin") return reject(403, "origin");
    if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return reject(415, "content_type");
    const key = getKey()?.trim();
    if (!key) return reject(503, "unconfigured");
    if (Number(request.headers.get("content-length")) > 65536) return reject(413, "request_size");
    let payload;
    try {
      const bytes = await request.arrayBuffer();
      if (bytes.byteLength > 65536) return reject(413, "request_size");
      payload = JSON.parse(new TextDecoder().decode(bytes));
    } catch { return reject(400, "invalid_json"); }
    if (!validConversation(payload)) return reject(400, "invalid_messages");

    stage = "verification";
    report("started");
    try {
      if (!(await verifyBeforeDeadline(verify, request.signal))) return reject(403, "rejected");
    } catch (error) {
      if (request.signal.aborted) return reject(499, "canceled");
      return reject(error?.name === "TimeoutError" ? 504 : 503, error?.name === "TimeoutError" ? "timeout" : "verification_error");
    }
    if (request.signal.aborted) return reject(499, "canceled");
    report("passed");
    stage = "admission";
    const now = Date.now();
    if (now >= until) {
      counts.clear();
      requests = 0;
      until = now + 60000;
    }
    const ip = request.headers.get("x-vercel-forwarded-for") || "unknown";
    const count = counts.get(ip) ?? 0;
    if (count >= 8 || requests >= 60) return reject(429, "rate_limit");
    counts.set(ip, count + 1);
    requests++;

    // A live provider request exhausted 45 seconds; retain a bounded single attempt.
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(90000)]);
    stage = "provider_headers";
    report("started");
    let upstreamStatus;
    try {
      const response = await send(endpoint, {
        method: "POST", redirect: "error", signal,
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
        body: JSON.stringify({
          model: "deepseek-flash", messages: [system, ...payload.messages],
          thinking: { type: "disabled" }, stream: false, max_tokens: 1536,
        }),
      });
      upstreamStatus = response.status;
      report("received", undefined, undefined, upstreamStatus);
      if (!response.ok) return reject(response.status === 429 ? 429 : [401, 402, 403].includes(response.status) ? 503 : 502, "provider_http", response.status);
      stage = "provider_body";
      report("started", undefined, undefined, upstreamStatus);
      const choice = (await response.json())?.choices?.[0];
      const reply = choice?.message?.content;
      if (typeof reply !== "string" || !reply.trim() || !["stop", "length"].includes(choice.finish_reason)) return reject(502, "invalid_response");
      report("complete", 200);
      return json({ reply: reply.trim(), truncated: choice.finish_reason === "length" });
    } catch (error) {
      if (request.signal.aborted) return reject(499, "canceled", upstreamStatus);
      const timeout = signal.aborted || error?.name === "TimeoutError";
      return reject(timeout ? 504 : 502, timeout ? "timeout" : "provider_error", upstreamStatus);
    }
  };
}
