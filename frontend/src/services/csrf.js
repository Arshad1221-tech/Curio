/**
 * CSRF token handling for the existing backend.
 *
 * The backend keeps a per-session CSRF token and prints it in every
 * server-rendered page as `<meta name="csrf-token">`. There is no JSON
 * endpoint for it, so the token is read from the public landing page.
 * Fetching that page also clears the backend's one-time "flash" messages,
 * which would otherwise pile up in the session cookie.
 */
import { API_BASE, ApiError, defaultMessage, rawFetch } from './http'

const META_RE = /<meta name="csrf-token" content="([^"]*)"/

let tokenPromise = null
let refreshTimer = null

async function fetchToken() {
  const response = await rawFetch(`${API_BASE}/`, { headers: { Accept: 'text/html' } })
  if (!response.ok) throw new ApiError(defaultMessage(response.status), { status: response.status })
  const match = (await response.text()).match(META_RE)
  if (!match || !match[1]) throw new ApiError('Could not start a secure session with the server.')
  return match[1]
}

/** The current session's CSRF token (cached; pass `force` after login/logout). */
export function getCsrfToken(force = false) {
  if (force || !tokenPromise) {
    tokenPromise = fetchToken().catch((error) => {
      tokenPromise = null
      throw error
    })
  }
  return tokenPromise
}

/** Re-read the token shortly after a form submission (also drains flash messages). */
export function refreshCsrfSoon() {
  clearTimeout(refreshTimer)
  refreshTimer = setTimeout(() => {
    getCsrfToken(true).catch(() => {})
  }, 500)
}
