/**
 * Low-level HTTP helpers for the existing FastAPI backend.
 *
 * The backend is reached through the same-origin proxy prefix (default
 * `/backend`), so the session cookie is sent automatically and no CORS
 * configuration is needed on the server.
 */

export const API_BASE = (import.meta.env.VITE_API_BASE || '/backend').replace(/\/$/, '')

export class ApiError extends Error {
  /**
   * @param {string} message  user-facing message
   * @param {{status?: number, kind?: 'auth'|'network'|'validation'|'notfound'|'error', fields?: Record<string,string>}} [info]
   */
  constructor(message, { status = 0, kind = 'error', fields = {} } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.kind = kind
    this.fields = fields
  }
}

/* ---- Auth-expiry broadcast (the AuthContext listens and redirects) ---- */
const authListeners = new Set()

export function onAuthExpired(listener) {
  authListeners.add(listener)
  return () => authListeners.delete(listener)
}

export function notifyAuthExpired() {
  authListeners.forEach((listener) => listener())
}

const DEFAULT_MESSAGES = {
  0: "Can't reach the Curio server. Make sure the backend is running.",
  400: 'Some of the information sent was invalid.',
  401: 'Please log in to continue.',
  403: 'Your session expired. Please try again.',
  404: "We couldn't find what you were looking for.",
  409: 'That already exists.',
  422: 'Some of the information sent was invalid.',
  429: 'Too many attempts. Please wait a few minutes and try again.',
  500: 'The server ran into a problem. Please try again.',
  502: 'An external service is unavailable right now.',
  503: 'This service is not configured on the server.',
}

export function defaultMessage(status) {
  if (DEFAULT_MESSAGES[status]) return DEFAULT_MESSAGES[status]
  return status >= 500 ? DEFAULT_MESSAGES[500] : 'Something went wrong. Please try again.'
}

export function kindForStatus(status) {
  if (status === 401) return 'auth'
  if (status === 404) return 'notfound'
  if (status === 400 || status === 422) return 'validation'
  return 'error'
}

/** Read `{detail}` from a JSON error body (FastAPI's format), falling back to a generic message. */
export async function readErrorMessage(response) {
  try {
    const type = response.headers.get('content-type') || ''
    if (type.includes('application/json')) {
      const data = await response.json()
      if (typeof data.detail === 'string') return data.detail
    }
  } catch {
    /* ignore malformed bodies */
  }
  // The dev proxy answers 500/502/504 when the backend is not running.
  if ([500, 502, 504].includes(response.status) && !response.headers.get('server')) return DEFAULT_MESSAGES[0]
  return defaultMessage(response.status)
}

export function buildQuery(params = {}) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '' || value === false) return
    query.append(key, value === true ? 'true' : String(value))
  })
  const text = query.toString()
  return text ? `?${text}` : ''
}

async function send(url, init) {
  try {
    return await fetch(url, { credentials: 'same-origin', ...init })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new ApiError(DEFAULT_MESSAGES[0], { status: 0, kind: 'network' })
  }
}

/** GET a JSON endpoint (e.g. `/api/items`). */
export async function getJSON(path, { params, signal } = {}) {
  const response = await send(`${API_BASE}${path}${buildQuery(params)}`, {
    headers: { Accept: 'application/json' },
    signal,
  })
  if (response.status === 401) {
    notifyAuthExpired()
    throw new ApiError(defaultMessage(401), { status: 401, kind: 'auth' })
  }
  if (!response.ok) {
    throw new ApiError(await readErrorMessage(response), { status: response.status, kind: kindForStatus(response.status) })
  }
  return response.json()
}

/** GET a server-rendered page as text (used only where no JSON endpoint exists). */
export async function getHTML(path, { signal } = {}) {
  const response = await send(`${API_BASE}${path}`, { headers: { Accept: 'text/html' }, signal })
  if (response.redirected && new URL(response.url).pathname === '/login') {
    notifyAuthExpired()
    throw new ApiError(defaultMessage(401), { status: 401, kind: 'auth' })
  }
  if (!response.ok) {
    throw new ApiError(defaultMessage(response.status), { status: response.status, kind: kindForStatus(response.status) })
  }
  return response.text()
}

export { send as rawFetch }
