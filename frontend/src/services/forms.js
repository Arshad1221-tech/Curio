/**
 * Submitting the backend's existing HTML form endpoints from React.
 *
 * Contract (read from the FastAPI code, unchanged):
 *   - body: application/x-www-form-urlencoded, including `csrf_token`
 *   - success: 303 redirect (the browser follows it; the final URL tells us
 *     where the backend sent us, e.g. `/items/42` after creating item 42)
 *   - validation error: 400/429 with the re-rendered HTML form
 *   - other errors: the backend's HTML error page (403/404/409/...)
 *
 * We ask for HTML: the browser keeps the request's Accept header when it
 * follows the 303, and asking for HTML makes that final request land on the
 * app shell instead of a 404.
 */
import { getCsrfToken, refreshCsrfSoon } from './csrf'
import { API_BASE, ApiError, defaultMessage, kindForStatus, notifyAuthExpired, rawFetch, readErrorMessage } from './http'
import { parseFormErrors } from './pages'

function encode(fields, token) {
  const body = new URLSearchParams()
  body.append('csrf_token', token)
  Object.entries(fields).forEach(([key, value]) => {
    if (value === undefined || value === null) return
    if (Array.isArray(value)) value.forEach((entry) => body.append(key, String(entry)))
    else if (typeof value === 'boolean') {
      if (value) body.append(key, '1')
    } else body.append(key, String(value))
  })
  return body
}

/**
 * POST a form to an existing backend route.
 * @returns {Promise<{location: string}>} where the backend redirected to
 */
export async function submitForm(path, fields = {}, { retryOnCsrf = true } = {}) {
  const token = await getCsrfToken()
  const response = await rawFetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { Accept: 'text/html,application/xhtml+xml', 'Content-Type': 'application/x-www-form-urlencoded' },
    body: encode(fields, token),
  })

  if (response.redirected) {
    const url = new URL(response.url)
    if (url.pathname === '/login' && !path.startsWith('/login')) {
      // The backend sends signed-out visitors to its login page.
      notifyAuthExpired()
      throw new ApiError(defaultMessage(401), { status: 401, kind: 'auth' })
    }
    refreshCsrfSoon()
    return { location: url.pathname + url.search }
  }

  if (response.status === 403 && retryOnCsrf) {
    // The CSRF token rotates on login/logout; fetch a fresh one and retry once.
    await getCsrfToken(true)
    return submitForm(path, fields, { retryOnCsrf: false })
  }

  if (response.status === 401) {
    notifyAuthExpired()
    throw new ApiError(defaultMessage(401), { status: 401, kind: 'auth' })
  }

  const type = response.headers.get('content-type') || ''
  if (type.includes('text/html')) {
    const { message, fields: fieldErrors } = parseFormErrors(await response.text())
    refreshCsrfSoon()
    throw new ApiError(message || defaultMessage(response.status), {
      status: response.status,
      kind: kindForStatus(response.status),
      fields: fieldErrors,
    })
  }
  throw new ApiError(await readErrorMessage(response), { status: response.status, kind: kindForStatus(response.status) })
}

/** POST to a JSON endpoint that is protected by the `X-CSRF-Token` header. */
export async function postJSON(path, body = {}, { retryOnCsrf = true } = {}) {
  const token = await getCsrfToken()
  const response = await rawFetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': token },
    body: JSON.stringify(body),
  })
  if (response.status === 403 && retryOnCsrf) {
    await getCsrfToken(true)
    return postJSON(path, body, { retryOnCsrf: false })
  }
  if (response.status === 401) {
    notifyAuthExpired()
    throw new ApiError(defaultMessage(401), { status: 401, kind: 'auth' })
  }
  if (!response.ok) {
    throw new ApiError(await readErrorMessage(response), { status: response.status, kind: kindForStatus(response.status) })
  }
  return response.json()
}

/** The id at the end of a redirect such as `/items/42` or `/collections/7`. */
export function idFromLocation(location, prefix) {
  const match = location.match(new RegExp(`^/${prefix}/(\\d+)`))
  return match ? Number(match[1]) : null
}
