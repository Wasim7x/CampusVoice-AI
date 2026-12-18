// CampusConnect API client.
// All network calls go through `request()`, so timeouts and error messages are handled in one place.
// URLs are relative: the frontend is served by the same FastAPI server as the API.

const DEFAULT_TIMEOUT_MS = 20000;

export class ApiError extends Error {
  constructor(message, { status = 0, code = "network_error" } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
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
    throw new ApiError(message, { status: response.status, code: data?.error?.code || "http_error" });
  }
  return data;
}

export function getHealth() {
  return request("/api/health", { timeoutMs: 5000 });
}

// The AI reply can take a while (LLM call + one retry on the server), so allow more time than usual.
const CHAT_TIMEOUT_MS = 50000;

export function sendChat(sessionId, message, inputMode = "text") {
  return request("/api/chat", {
    method: "POST",
    body: { session_id: sessionId, message, input_mode: inputMode },
    timeoutMs: CHAT_TIMEOUT_MS,
  });
}

// Upload a recording for server-side transcription (only used when STT_PROVIDER=groq_whisper).
export function transcribeAudio(blob, language) {
  return request(`/api/stt?language=${encodeURIComponent(language)}`, {
    method: "POST",
    rawBody: blob,
    timeoutMs: 40000,
  });
}

export function clearSession(sessionId) {
  return request(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE", timeoutMs: 5000 });
}
