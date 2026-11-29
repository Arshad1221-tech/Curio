import { BookOpen, Clapperboard, Disc3, Music, Shapes, Tv } from 'lucide-react'

/** Media types exactly as the backend defines them (app/core/constants.py). */
export const MEDIA_TYPES = {
  book: { label: 'Book', plural: 'Books', icon: BookOpen, creator: 'Author' },
  movie: { label: 'Movie', plural: 'Movies', icon: Clapperboard, creator: 'Director' },
  tv: { label: 'TV Show', plural: 'TV Shows', icon: Tv, creator: 'Creator' },
  song: { label: 'Song', plural: 'Songs', icon: Music, creator: 'Artist' },
  album: { label: 'Album', plural: 'Albums', icon: Disc3, creator: 'Artist' },
  other: { label: 'Other', plural: 'Other', icon: Shapes, creator: 'Creator' },
}

export const TYPE_KEYS = Object.keys(MEDIA_TYPES)

/** Types the online lookup (TMDB / Google Books / iTunes) supports. */
export const LOOKUP_TYPES = ['book', 'movie', 'tv', 'song', 'album']

/** Category tabs shown in the UI; "Music" groups songs and albums like the designs. */
export const CATEGORIES = [
  { key: 'all', label: 'All', types: TYPE_KEYS },
  { key: 'books', label: 'Books', types: ['book'], icon: BookOpen },
  { key: 'movies', label: 'Movies', types: ['movie'], icon: Clapperboard },
  { key: 'tv', label: 'TV Shows', types: ['tv'], icon: Tv },
  { key: 'music', label: 'Music', types: ['song', 'album'], icon: Music },
  { key: 'other', label: 'Other', types: ['other'], icon: Shapes },
]

export function categoryOf(key) {
  return CATEGORIES.find((c) => c.key === key) || CATEGORIES[0]
}

export function typeMeta(type) {
  return MEDIA_TYPES[type] || MEDIA_TYPES.other
}

export const STATUSES = {
  wishlist: 'Wishlist',
  in_progress: 'In progress',
  completed: 'Completed',
}

export const SORTS = {
  recent: 'Date added',
  title: 'Title (A–Z)',
  rating: 'Highest rated',
  year: 'Newest release',
}

export function isSquare(type) {
  return type === 'song' || type === 'album'
}

/** Client-side search over the same fields the backend searches. */
export function matchesQuery(item, query) {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return [item.title, item.creator, item.description, item.notes, ...(item.genres || []), ...(item.tags || [])]
    .filter(Boolean)
    .some((value) => String(value).toLowerCase().includes(q))
}

export function sortItems(list, sort) {
  const sorted = [...list]
  const byTitle = (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' })
  switch (sort) {
    case 'title':
      return sorted.sort(byTitle)
    case 'rating':
      return sorted.sort((a, b) => (b.rating ?? -1) - (a.rating ?? -1) || byTitle(a, b))
    case 'year':
      return sorted.sort((a, b) => (b.release_year ?? -1) - (a.release_year ?? -1) || byTitle(a, b))
    default:
      return sorted.sort((a, b) => new Date(b.created_at) - new Date(a.created_at) || b.id - a.id)
  }
}

/** Item form fields the backend accepts (POST /items/new and /items/{id}/edit). */
export function itemToForm(item = {}) {
  return {
    media_type: item.media_type || 'book',
    title: item.title || '',
    creator: item.creator || '',
    release_year: item.release_year ?? '',
    description: item.description || '',
    genres: (item.genres || []).join(', '),
    tags: (item.tags || []).join(', '),
    keywords: Array.isArray(item.keywords) ? item.keywords.join(', ') : item.keywords || '',
    image_url: item.image_url || '',
    external_source: item.external_source || item.source || 'manual',
    external_id: item.external_id || '',
    external_url: item.external_url || '',
    rating: item.rating ?? '',
    status: item.status || 'completed',
    notes: item.notes || '',
    is_favourite: Boolean(item.is_favourite),
  }
}
