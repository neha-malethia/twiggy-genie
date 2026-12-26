// Every request to the server goes through here: session token, JSON, and errors people can read.

const TOKEN_KEY = 'twiggy.token';
const UNREACHABLE = "Can't reach Twiggy. Check your connection.";
const TOO_MANY = 'Too many tries. Wait a minute and try again.';
export const SESSION_ENDED = 'Your session ended. Log in again.';

class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.status = status;
  }
}

// ---------- session ----------
// The token is kept in sessionStorage: it survives a reload and goes away with the tab.

export const storage = {
  get(key) {
    try { return sessionStorage.getItem(key); } catch { return null; }
  },
  set(key, value) {
    try { sessionStorage.setItem(key, value); } catch { /* storage is blocked: keep it in memory only */ }
  },
  remove(key) {
    try { sessionStorage.removeItem(key); } catch { /* nothing was stored */ }
  },
};

let token = storage.get(TOKEN_KEY) || '';
let sessionAbort = new AbortController(); // aborted when the session ends, so nothing from it reaches the page
let onExpired = () => {};

export const hasSession = () => Boolean(token);
export const isAbort = error => error?.name === 'AbortError';

export function openSession(newToken) {
  closeSession();
  token = newToken;
  storage.set(TOKEN_KEY, newToken);
}

export function closeSession() {
  sessionAbort.abort();
  sessionAbort = new AbortController();
  token = '';
  storage.remove(TOKEN_KEY);
}

export function onSessionExpired(handler) {
  onExpired = handler;
}

// ---------- requests ----------

function readableError(body, status) {
  if (status === 429) return TOO_MANY;
  const detail = body?.detail ?? body?.error;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length) {
    // FastAPI validation errors: [{loc: ['body', 'budget'], msg: 'Input should be …'}]
    return detail.map(item => {
      const field = String(item.loc?.at(-1) ?? '').replaceAll('_', ' ');
      const message = String(item.msg || 'is not valid').replace(/^Input /, '').replace(/^Value error, /, '');
      return field ? field.charAt(0).toUpperCase() + field.slice(1) + ' ' + message : message;
    }).join('. ') + '.';
  }
  return 'Something went wrong on our side. Try again.';
}

async function request(path, {method = 'GET', body, signal = sessionAbort.signal, signedIn = true} = {}) {
  const usedToken = token;
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (signedIn && usedToken) headers.Authorization = 'Bearer ' + usedToken;
  let response;
  try {
    response = await fetch(path, {method, headers, signal, body: body === undefined ? undefined : JSON.stringify(body)});
  } catch (error) {
    if (isAbort(error)) throw error;
    throw new ApiError(UNREACHABLE);
  }
  if (response.ok) return response;
  if (response.status === 401 && signedIn) {
    // Another request may already have ended this session, or a new one may have started.
    if (token && token === usedToken) onExpired();
    throw new DOMException(SESSION_ENDED, 'AbortError');
  }
  const errorBody = await response.json().catch(() => null);
  throw new ApiError(readableError(errorBody, response.status), response.status);
}

export async function api(path, options) {
  const response = await request(path, options);
  try {
    return await response.json();
  } catch (error) {
    if (isAbort(error)) throw error;
    throw new ApiError(UNREACHABLE);
  }
}

/** Ask the server to forget this token. The page signs out without waiting for it. */
export function revokeToken() {
  fetch('/api/logout', {method: 'POST', headers: {Authorization: 'Bearer ' + token}, keepalive: true}).catch(() => {});
}

/** Read a server-sent event stream, calling handle(event) for each JSON event. */
export async function streamEvents(path, options, handle) {
  const response = await request(path, options);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    let chunk;
    try {
      chunk = await reader.read();
    } catch (error) {
      if (isAbort(error)) throw error;
      throw new ApiError('The connection dropped before Genie finished.');
    }
    if (chunk.done) return;
    buffer += decoder.decode(chunk.value, {stream: true});
    let boundary;
    while ((boundary = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const line = frame.split('\n').find(part => part.startsWith('data: '));
      if (line) handle(JSON.parse(line.slice(6)));
    }
  }
}
