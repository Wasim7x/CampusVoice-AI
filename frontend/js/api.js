// CampusConnect API client.
// All network calls go through `request()`, so timeouts and error messages are handled in one place.
// URLs are relative: the frontend is served by the same FastAPI server as the API.

const DEFAULT_TIMEOUT_MS = 20000;

export class ApiError extends Error {
  // details: the server's per-field problems for a 422, [{ field, issue }] (the ticket form shows
  // each one under its field).
  constructor(message, { status = 0, code = "network_error", details = [] } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = Array.isArray(details) ? details : [];
  }
}

async function request(path, { method = "GET", body, rawBody, timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  let response;
  try {
    // rawBody (a Blob, e.g. a recording) is sent as-is with its own content type.
    const headers = rawBody ? { "Content-Type": rawBody.type || "application/octet-stream" }
      : body === undefined ? undefined : { "Content-Type": "application/json" };
    response = await fetch(path, {
      method,
      headers,
      body: rawBody || (body === undefined ? undefined : JSON.stringify(body)),
      signal: controller.signal,
    });
  } catch (err) {
    if (err.name === "AbortError") {
      throw new ApiError("The server took too long to respond. Please try again.", { code: "timeout" });
    }
    throw new ApiError("Can't reach the CampusConnect server. Please check that the backend is running.");
  } finally {
    clearTimeout(timer);
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    // Non-JSON body (e.g. a proxy error page); handled below.
  }

  if (!response.ok) {
    const message = data?.error?.message || `Request failed (HTTP ${response.status}).`;
    throw new ApiError(message, {
      status: response.status, code: data?.error?.code || "http_error", details: data?.error?.details,
    });
  }
  return data;
}

export function getHealth() {
  return request("/api/health", { timeoutMs: 5000 });
}

// The AI reply can take a while: LLM calls, tools, and on a busy minute a wait of up to ~35 s that
// the AI service asks for (the server retries by itself and reports the wait as it happens).
const CHAT_TIMEOUT_MS = 120000;

/**
 * Send one message and get the agent's reply.
 * Uses the streaming endpoint, so `onTool(name)` is called as each tool starts (for status text
 * such as "Searching placement records…") and `onWait(seconds)` when the server has to wait for
 * the AI service before retrying. Resolves with the same body as POST /api/chat.
 */
export async function sendChat(sessionId, message, inputMode = "text", { onTool, onWait, speechUncertain = false } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), CHAT_TIMEOUT_MS);
  try {
    let response;
    try {
      response = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        // speech_uncertain: the recognizer was unsure, or the start or end of what was said may be
        // missing; the agent then checks important details instead of answering on a guess.
        body: JSON.stringify({
          session_id: sessionId, message, input_mode: inputMode, ...(speechUncertain ? { speech_uncertain: true } : {}),
        }),
        signal: controller.signal,
      });
    } catch (err) {
      throw networkError(err);
    }

    if (!response.ok) {
      // Refused before the stream started (busy session, invalid message): a normal JSON error.
      let data = null;
      try { data = await response.json(); } catch { /* not JSON */ }
      throw new ApiError(data?.error?.message || `Request failed (HTTP ${response.status}).`, {
        status: response.status,
        code: data?.error?.code || "http_error",
      });
    }

    for await (const event of readLines(response.body)) {
      if (event.type === "tool") onTool?.(event.tool);
      else if (event.type === "wait") onWait?.(event.seconds);
      else if (event.type === "result") return event.data;
      else if (event.type === "error") {
        throw new ApiError(event.error?.message || "Something went wrong. Please try again.", {
          status: 200,
          code: event.error?.code || "stream_error",
        });
      }
    }
    throw new ApiError("The connection was interrupted before the answer arrived. Please try again.", { code: "network_error" });
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw networkError(err);
  } finally {
    clearTimeout(timer);
  }
}

function networkError(err) {
  if (err?.name === "AbortError") {
    return new ApiError("The server took too long to respond. Please try again.", { code: "timeout" });
  }
  return new ApiError("Can't reach the CampusConnect server. Please check that the backend is running.");
}

// Newline-delimited JSON: yield one parsed object per complete line.
async function* readLines(stream) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) yield JSON.parse(line);
    }
    if (done) {
      if (buffer.trim()) yield JSON.parse(buffer);
      return;
    }
  }
}

// Direct ticket lookup (no AI involved): status, category and dates, no name, masked email.
export function getTicketStatus(ticketId) {
  return request(`/api/tickets/${encodeURIComponent(ticketId.trim())}`, { timeoutMs: 10000 });
}

// Upload a recording for server-side transcription (only used when STT_PROVIDER=groq_whisper).
// The session id lets the server give Whisper the names from Mira's last reply, for their spelling.
export function transcribeAudio(blob, language, sessionId = null) {
  const session = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
  return request(`/api/stt?language=${encodeURIComponent(language)}${session}`, {
    method: "POST",
    rawBody: blob,
    timeoutMs: 40000,
  });
}

/**
 * Submit the ticket form. The same endpoint and rules as every ticket; the session id tells the
 * server which conversation the form belongs to, so Mira stops asking for those details.
 */
export function createTicket(sessionId, details) {
  return request(`/api/tickets?session_id=${encodeURIComponent(sessionId)}`, {
    method: "POST",
    body: details,
    timeoutMs: 15000,
  });
}

/** The ticket form was cancelled: forget the ticket details collected in this conversation. */
export function discardTicketDraft(sessionId) {
  return request(`/api/chat/sessions/${encodeURIComponent(sessionId)}/ticket-draft`, { method: "DELETE", timeoutMs: 5000 });
}

export function clearSession(sessionId) {
  return request(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE", timeoutMs: 5000 });
}
