import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { collections as collectionsApi, items as itemsApi } from '../services/api'

/**
 * One shared copy of the user's library (all items + collections), loaded once
 * after sign-in and refreshed after changes. Pages filter it client-side, which
 * avoids duplicate requests while navigating.
 */
const LibraryContext = createContext(null)

export function LibraryProvider({ children }) {
  const [items, setItems] = useState([])
  const [collections, setCollections] = useState([])
  const [status, setStatus] = useState('loading') // loading | ready | error
  const [error, setError] = useState(null)
  const [refreshing, setRefreshing] = useState(false)
  const inflight = useRef(null)

  const refresh = useCallback(() => {
    if (inflight.current) return inflight.current
    setRefreshing(true)
    inflight.current = Promise.all([itemsApi.listAll(), collectionsApi.list()])
      .then(([itemList, collectionList]) => {
        setItems(itemList)
        setCollections(collectionList)
        setStatus('ready')
        setError(null)
      })
      .catch((err) => {
        setError(err)
        setStatus((current) => (current === 'ready' ? 'ready' : 'error'))
        throw err
      })
      .finally(() => {
        inflight.current = null
        setRefreshing(false)
      })
    return inflight.current
  }, [])

  useEffect(() => {
    refresh().catch(() => {})
  }, [refresh])

  /** Optimistic local update (e.g. favourite toggles, covers found). */
  const patchItem = useCallback((id, patch) => {
    setItems((list) => list.map((item) => (item.id === id ? { ...item, ...patch } : item)))
  }, [])

  const removeItemLocal = useCallback((id) => {
    setItems((list) => list.filter((item) => item.id !== id))
  }, [])

  const value = useMemo(
    () => ({ items, collections, status, error, refreshing, refresh, patchItem, removeItemLocal }),
    [items, collections, status, error, refreshing, refresh, patchItem, removeItemLocal],
  )
  return <LibraryContext.Provider value={value}>{children}</LibraryContext.Provider>
}

export function useLibrary() {
  const context = useContext(LibraryContext)
  if (!context) throw new Error('useLibrary must be used inside LibraryProvider')
  return context
}
