import { useEffect, useState } from 'react'
import { items as itemsApi, metadata } from '../services/api'
import { LOOKUP_TYPES } from '../utils/media'

/*
 * Missing cover art is filled in through the backend's existing endpoints:
 *   - library items:    POST /api/items/{id}/cover   (the backend saves the cover)
 *   - other titles:     GET  /api/metadata/cover
 * Requests go through a small shared queue (3 at a time) and are cached, so a
 * page full of cards never floods the metadata providers.
 */
const cache = new Map()
const queue = []
let active = 0
const MAX_CONCURRENT = 3

function pump() {
  while (active < MAX_CONCURRENT && queue.length) {
    const job = queue.shift()
    active += 1
    job()
      .catch(() => null)
      .finally(() => {
        active -= 1
        pump()
      })
  }
}

function enqueue(key, task) {
  if (!cache.has(key)) {
    cache.set(
      key,
      new Promise((resolve) => {
        queue.push(() =>
          task()
            .then((url) => resolve(url || null))
            .catch(() => resolve(null)),
        )
        pump()
      }),
    )
  }
  return cache.get(key)
}

/**
 * @param {object} item     item or recommendation (needs media_type, title, image_url)
 * @param {'item'|'search'|null} mode
 * @param {(url: string) => void} [onFound]  e.g. update the library cache
 */
export function useAutoCover(item, mode, onFound) {
  const [url, setUrl] = useState(item?.image_url || null)
  const identity = `${item?.id ?? ''}|${item?.media_type}|${item?.title}`

  useEffect(() => {
    // Reset whenever the component shows a different item (e.g. carousel slides),
    // otherwise the previous item's cover would linger.
    setUrl(item?.image_url || null)
  }, [item?.image_url, identity])

  useEffect(() => {
    if (!mode || !item || item.image_url || !LOOKUP_TYPES.includes(item.media_type)) return undefined
    let cancelled = false
    const key = mode === 'item' ? `item:${item.id}` : `search:${item.media_type}:${item.title}:${item.creator || ''}`
    const task =
      mode === 'item'
        ? () => itemsApi.fillCover(item.id).then((r) => r.image_url)
        : () =>
            metadata
              .cover({ type: item.media_type, title: item.title, creator: item.creator || '', year: item.release_year || '' })
              .then((r) => r.image_url)
    enqueue(key, task).then((found) => {
      if (found && !cancelled) {
        setUrl(found)
        onFound?.(found)
      }
    })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, item?.id, item?.title, item?.media_type, item?.image_url])

  return url
}
