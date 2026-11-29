/**
 * Read-only parsers for the backend's server-rendered pages.
 *
 * A few pieces of data are only available in HTML (the JSON API does not
 * expose them): which items belong to a collection, a collection's share
 * link, collection cover mosaics, and the full set of values on an item's
 * edit form (keywords, external link, collection membership). These helpers
 * read that data without changing anything on the server.
 */

function parse(html) {
  return new DOMParser().parseFromString(html, 'text/html')
}

function text(node) {
  return (node?.textContent || '').replace(/\s+/g, ' ').trim()
}

/** Field errors + general message from a re-rendered form (status 400/429). */
export function parseFormErrors(html) {
  const doc = parse(html)
  const fields = {}
  doc.querySelectorAll('.invalid-feedback').forEach((feedback) => {
    const message = text(feedback)
    if (!message) return
    let name = null
    const container = feedback.parentElement
    const named = (node) => node?.querySelector?.('[name]:not([type="hidden"]):not([type="submit"])')
    name = named(container)?.getAttribute('name')
    // Some errors sit in their own row after the input's row (e.g. delete account).
    let sibling = container?.previousElementSibling
    for (let i = 0; !name && sibling && i < 3; i += 1, sibling = sibling.previousElementSibling) {
      name = named(sibling)?.getAttribute('name') || (sibling.matches?.('[name]') ? sibling.getAttribute('name') : null)
    }
    if (name && !fields[name]) fields[name] = message
  })
  const alert = doc.querySelector('.alert-danger:not(.alert-dismissible)')
  let message = text(alert)
  if (message === 'Please correct the highlighted fields below.' && Object.keys(fields).length) {
    message = Object.values(fields)[0]
  }
  if (!message && doc.querySelector('.error-code')) {
    // The backend's generic error page (errors/error.html): title + message.
    message = text(doc.querySelector('.error-code ~ p')) || text(doc.querySelector('.error-code ~ h1'))
  }
  return { message, fields }
}

/** All named values of a form, as the browser would submit them (minus the CSRF token). */
export function parseFormValues(html, selector) {
  const form = parse(html).querySelector(selector)
  if (!form) return null
  const values = {}
  const append = (name, value) => {
    if (name in values) values[name] = [].concat(values[name], value)
    else values[name] = value
  }
  form.querySelectorAll('input[name], textarea[name], select[name]').forEach((field) => {
    const name = field.getAttribute('name')
    if (name === 'csrf_token') return
    const type = (field.getAttribute('type') || '').toLowerCase()
    if (field.tagName === 'TEXTAREA') append(name, field.textContent)
    else if (field.tagName === 'SELECT') {
      const selected = field.querySelector('option[selected]') || field.querySelector('option')
      append(name, selected ? selected.getAttribute('value') ?? text(selected) : '')
    } else if (type === 'checkbox' || type === 'radio') {
      if (field.hasAttribute('checked')) append(name, field.getAttribute('value') ?? 'on')
    } else append(name, field.getAttribute('value') ?? '')
  })
  return values
}

/** Item ids, share link and page count from `/collections/{id}`. */
export function parseCollectionPage(html) {
  const doc = parse(html)
  const ids = []
  doc.querySelectorAll('.item-grid a[href^="/items/"]').forEach((link) => {
    const match = link.getAttribute('href').match(/^\/items\/(\d+)/)
    if (match && !ids.includes(Number(match[1]))) ids.push(Number(match[1]))
  })
  const pageNumbers = [...doc.querySelectorAll('.pagination .page-link')]
    .map((link) => Number(text(link)))
    .filter((n) => Number.isFinite(n) && n > 0)
  const shareInput = doc.querySelector('#share-url')
  const since = text(doc.querySelector('#share-heading .text-muted')).replace(/^·\s*since\s*/i, '')
  return {
    itemIds: ids,
    pages: pageNumbers.length ? Math.max(...pageNumbers) : 1,
    shareUrl: shareInput ? shareInput.getAttribute('value') : null,
    sharedSince: since || null,
  }
}

/** Cover image URLs per collection id from `/collections`. */
export function parseCollectionCovers(html) {
  const doc = parse(html)
  const covers = {}
  doc.querySelectorAll('.collection-card').forEach((card) => {
    const link = card.querySelector('a[href^="/collections/"]')
    const match = link?.getAttribute('href').match(/^\/collections\/(\d+)/)
    if (!match) return
    covers[match[1]] = [...card.querySelectorAll('.collection-mosaic img')].map((img) => img.getAttribute('src')).filter(Boolean)
  })
  return covers
}
