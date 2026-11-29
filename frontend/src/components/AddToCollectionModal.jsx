import { FolderPlus, Plus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { collections as collectionsApi, items as itemsApi } from '../services/api'
import { plural } from '../utils/format'
import Modal from './Modal'
import { EmptyState, SkeletonLines } from './States'

/**
 * Choose collections for one item (edits its membership via
 * POST /items/{id}/collections) or for several items (adds them via
 * POST /collections/{id}/items).
 */
export default function AddToCollectionModal({ open, itemIds = [], onClose, onDone }) {
  const { collections, refresh } = useLibrary()
  const toast = useToast()
  const single = itemIds.length === 1
  const [selected, setSelected] = useState(new Set())
  const [initial, setInitial] = useState(new Set())
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [newName, setNewName] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    setError('')
    setNewName('')
    if (!single) {
      setSelected(new Set())
      setInitial(new Set())
      return
    }
    setLoading(true)
    itemsApi
      .editValues(itemIds[0])
      .then((values) => {
        const current = new Set(values.collection_ids)
        setSelected(current)
        setInitial(current)
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, single, itemIds.join(',')])

  function toggle(id) {
    setSelected((set) => {
      const next = new Set(set)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  async function save() {
    setBusy(true)
    setError('')
    try {
      const chosen = new Set(selected)
      if (newName.trim()) {
        const id = await collectionsApi.create({ name: newName.trim() })
        if (id) chosen.add(id)
      }
      if (single) {
        await itemsApi.setCollections(itemIds[0], [...chosen])
        toast('Collections updated')
      } else {
        for (const id of chosen) await collectionsApi.addItems(id, itemIds)
        toast(`Added ${plural(itemIds.length, 'item')} to ${plural(chosen.size, 'collection')}`)
      }
      await refresh().catch(() => {})
      onDone?.()
      onClose()
    } catch (err) {
      setError(err.fields?.name || err.message)
    } finally {
      setBusy(false)
    }
  }

  const unchanged = single && !newName.trim() && selected.size === initial.size && [...selected].every((id) => initial.has(id))
  const nothingChosen = !single && selected.size === 0 && !newName.trim()

  return (
    <Modal
      open={open}
      title={single ? 'Collections' : `Add ${plural(itemIds.length, 'item')} to collections`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="btn btn-primary" onClick={save} disabled={busy || loading || unchanged || nothingChosen}>
            {busy && <span className="spinner" />} Save
          </button>
        </>
      }
    >
      {error && (
        <div className="alert alert-error" style={{ marginBottom: 14 }}>
          {error}
        </div>
      )}
      {loading ? (
        <SkeletonLines lines={4} />
      ) : collections.length === 0 ? (
        <EmptyState icon={FolderPlus} title="No collections yet">
          Name your first collection below.
        </EmptyState>
      ) : (
        <div style={{ display: 'grid', gap: 10, maxHeight: 320, overflowY: 'auto', padding: 2 }}>
          {collections.map((collection) => (
            <label key={collection.id} className="check" style={{ justifyContent: 'space-between' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10 }}>
                <input type="checkbox" checked={selected.has(collection.id)} onChange={() => toggle(collection.id)} />
                {collection.name}
              </span>
              <span className="muted" style={{ fontSize: 12.5 }}>
                {plural(collection.item_count, 'item')}
              </span>
            </label>
          ))}
        </div>
      )}
      <div style={{ marginTop: 18 }}>
        <label className="field-label" htmlFor="new-collection-name" style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
          <Plus size={14} /> New collection
        </label>
        <input
          id="new-collection-name"
          className="input"
          maxLength={100}
          placeholder="Name a new collection (optional)"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
        />
      </div>
    </Modal>
  )
}
