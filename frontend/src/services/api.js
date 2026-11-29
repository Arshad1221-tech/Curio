/**
 * Curio API client — one function per existing backend capability.
 * Every path, method and field name below comes from the FastAPI code in
 * `app/routers/` and is used exactly as the backend defines it.
 */
import { getCsrfToken } from './csrf'
import { idFromLocation, postJSON, submitForm } from './forms'
import { API_BASE, ApiError, getHTML, getJSON } from './http'
import { parseCollectionCovers, parseCollectionPage, parseFormValues } from './pages'

const PAGE_SIZE = 24 // backend ITEMS_PER_PAGE

/* ------------------------------------------------------------------ auth */
export const auth = {
  /** GET /api/me → the signed-in user, or null for anonymous visitors. */
  async me() {
    try {
      return await getJSON('/api/me')
    } catch (error) {
      if (error.kind === 'auth') return null
      throw error
    }
  },

  /** POST /login (identifier = username or email). */
  async login(identifier, password) {
    await getCsrfToken(true)
    const { location } = await submitForm('/login', { identifier, password, next: '/dashboard' })
    if (location.startsWith('/login')) throw new ApiError('Login failed. Please try again.', { status: 400 })
    await getCsrfToken(true) // the backend rotates the token on login
    return auth.me()
  },

  /** POST /register (logs the new user in on success). */
  async register(fields) {
    await getCsrfToken(true)
    await submitForm('/register', fields)
    await getCsrfToken(true)
    return auth.me()
  },

  /** POST /logout */
  async logout() {
    await submitForm('/logout')
    await getCsrfToken(true)
  },
}

/* ----------------------------------------------------------------- items */
export const items = {
  /** GET /api/items, all pages (personal libraries are small; filtering happens client-side). */
  async listAll({ signal } = {}) {
    const all = []
    const seen = new Set()
    for (let page = 1; page < 500; page += 1) {
      const batch = await getJSON('/api/items', { params: { page }, signal })
      const fresh = batch.filter((item) => !seen.has(item.id))
      fresh.forEach((item) => {
        seen.add(item.id)
        all.push(item)
      })
      // The backend clamps out-of-range pages to the last page, so stop on repeats too.
      if (batch.length < PAGE_SIZE || fresh.length === 0) break
    }
    return all
  },

  /** GET /api/items/{id} */
  get: (id, { signal } = {}) => getJSON(`/api/items/${id}`, { signal }),

  /** POST /items/new → returns the new item's id. */
  async create(fields) {
    const { location } = await submitForm('/items/new', fields)
    return idFromLocation(location, 'items')
  },

  /**
   * Every value on the item's edit form (GET /items/{id}/edit), including the
   * fields the JSON API doesn't expose (keywords, external link, collections).
   */
  async editValues(id) {
    const values = parseFormValues(await getHTML(`/items/${id}/edit`), '#item-form')
    if (!values) throw new ApiError("Couldn't load this item for editing.", { status: 500 })
    values.collection_ids = [].concat(values.collection_ids || []).map(Number)
    values.is_favourite = Boolean(values.is_favourite)
    return values
  },

  /** POST /items/{id}/edit with the current values merged with `changes`. */
  async update(id, changes) {
    const current = await items.editValues(id)
    await submitForm(`/items/${id}/edit`, { ...current, ...changes })
    return items.get(id)
  },

  /** POST /items/{id}/edit with a complete set of form values (from the edit form). */
  save: (id, values) => submitForm(`/items/${id}/edit`, values),

  /** POST /items/{id}/delete */
  remove: (id) => submitForm(`/items/${id}/delete`),

  /** POST /api/items/{id}/favourite → {id, is_favourite} */
  toggleFavourite: (id) => postJSON(`/api/items/${id}/favourite`),

  /** POST /api/items/{id}/cover → {image_url} (finds and saves cover art). */
  fillCover: (id) => postJSON(`/api/items/${id}/cover`),

  /** POST /items/{id}/collections — replaces the item's collection membership. */
  setCollections: (id, collectionIds) => submitForm(`/items/${id}/collections`, { collection_ids: collectionIds }),
}

/* ----------------------------------------------------------- collections */
export const collections = {
  /** GET /api/collections */
  list: ({ signal } = {}) => getJSON('/api/collections', { signal }),

  /** Cover mosaics for every collection (from the server-rendered /collections page). */
  async covers({ signal } = {}) {
    return parseCollectionCovers(await getHTML('/collections', { signal }))
  },

  /** Item ids and share link of one collection (from /collections/{id}, all pages). */
  async detail(id, { signal } = {}) {
    const first = parseCollectionPage(await getHTML(`/collections/${id}?sort=title`, { signal }))
    const itemIds = [...first.itemIds]
    for (let page = 2; page <= first.pages; page += 1) {
      const next = parseCollectionPage(await getHTML(`/collections/${id}?sort=title&page=${page}`, { signal }))
      next.itemIds.forEach((itemId) => !itemIds.includes(itemId) && itemIds.push(itemId))
    }
    return { itemIds, shareUrl: first.shareUrl, sharedSince: first.sharedSince }
  },

  /** POST /collections → returns the new collection's id. */
  async create({ name, description = '' }) {
    const { location } = await submitForm('/collections', { name, description })
    return idFromLocation(location, 'collections')
  },

  /** POST /collections/{id}/edit */
  update: (id, { name, description = '' }) => submitForm(`/collections/${id}/edit`, { name, description }),

  /** POST /collections/{id}/delete (items stay in the library). */
  remove: (id) => submitForm(`/collections/${id}/delete`),

  /** POST /collections/{id}/items */
  addItems: (id, itemIds) => submitForm(`/collections/${id}/items`, { item_ids: itemIds }),

  /** POST /collections/{id}/items/{itemId}/remove */
  removeItem: (id, itemId) => submitForm(`/collections/${id}/items/${itemId}/remove`),

  /** POST /collections/{id}/share and /unshare */
  share: (id) => submitForm(`/collections/${id}/share`),
  unshare: (id) => submitForm(`/collections/${id}/unshare`),

  /** GET /collections/{id}/export.pdf (download link). */
  exportUrl: (id) => `${API_BASE}/collections/${id}/export.pdf`,
}

/* -------------------------------------------------------------- metadata */
export const metadata = {
  /** GET /api/metadata/sources */
  sources: () => getJSON('/api/metadata/sources'),

  /** GET /api/metadata/search?type=&q= */
  search: (type, q, { signal, limit = 12 } = {}) => getJSON('/api/metadata/search', { params: { type, q, limit }, signal }),

  /** GET /api/metadata/details?type=&source=&id= */
  details: (type, source, id) => getJSON('/api/metadata/details', { params: { type, source, id } }),

  /** GET /api/metadata/cover?type=&title=&creator=&year= */
  cover: ({ type, title, creator, year }) => getJSON('/api/metadata/cover', { params: { type, title, creator, year } }),
}

/* ------------------------------------------------------- recommendations */
export const recommendations = {
  /** GET /api/recommendations?type=&online=&limit= */
  list: ({ type = '', online = false, limit = 24, signal } = {}) =>
    getJSON('/api/recommendations', { params: { type, online, limit }, signal }),

  /** POST /recommendations/save — adds the suggestion to the wishlist. */
  save: (rec) =>
    submitForm('/recommendations/save', {
      next: '/recommendations',
      media_type: rec.media_type,
      title: rec.title,
      creator: rec.creator || '',
      release_year: rec.release_year || '',
      description: rec.description || '',
      genres: (rec.genres || []).join(','),
      keywords: (rec.keywords || []).join(','),
      image_url: rec.image_url || '',
      external_source: rec.source || rec.external_source || 'manual',
      external_id: rec.external_id || '',
      external_url: rec.external_url || '',
    }),
}

/* ------------------------------------------------------------- dashboard */
export const stats = {
  /** GET /api/stats */
  get: ({ signal } = {}) => getJSON('/api/stats', { signal }),
}

/* --------------------------------------------------------------- profile */
export const profile = {
  /** POST /profile */
  update: ({ display_name = '', email, bio = '' }) => submitForm('/profile', { display_name, email, bio }),
  /** POST /profile/password */
  changePassword: (fields) => submitForm('/profile/password', fields),
  /** POST /profile/delete */
  deleteAccount: (password) => submitForm('/profile/delete', { delete_password: password }),
  /** GET /export/library.pdf (download link). */
  libraryPdfUrl: () => `${API_BASE}/export/library.pdf`,
}
