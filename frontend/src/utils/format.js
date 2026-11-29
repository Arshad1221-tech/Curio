export function plural(count, word, pluralWord = `${word}s`) {
  return `${count} ${count === 1 ? word : pluralWord}`
}

const UNITS = [
  ['year', 365 * 24 * 3600],
  ['month', 30 * 24 * 3600],
  ['week', 7 * 24 * 3600],
  ['day', 24 * 3600],
  ['hour', 3600],
  ['minute', 60],
]

/** Backend timestamps are naive UTC ("2026-11-23T10:00:00"). */
export function parseUtc(value) {
  if (!value) return null
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`)
}

export function timeAgo(value, now = Date.now()) {
  const date = parseUtc(value)
  if (!date || Number.isNaN(date.getTime())) return ''
  const seconds = Math.max(0, Math.round((now - date.getTime()) / 1000))
  if (seconds < 60) return 'Just now'
  for (const [unit, size] of UNITS) {
    const amount = Math.floor(seconds / size)
    if (amount >= 1) {
      if (unit === 'day' && amount === 1) return 'Yesterday'
      return `${amount} ${unit}${amount === 1 ? '' : 's'} ago`
    }
  }
  return 'Just now'
}

export function formatDate(value, options = { day: 'numeric', month: 'short', year: 'numeric' }) {
  const date = parseUtc(value)
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString(undefined, options) : ''
}

export function initials(name = '') {
  const parts = name.trim().split(/\s+/).filter(Boolean)
  return (parts.length >= 2 ? parts[0][0] + parts[1][0] : name.slice(0, 2)).toUpperCase() || '?'
}

export function firstName(user) {
  const name = user?.display_name || user?.username || ''
  return name.split(/\s+/)[0]
}

export function cx(...classes) {
  return classes.filter(Boolean).join(' ')
}
