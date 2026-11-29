import { ArrowLeft, Copy, Download, ExternalLink, Globe, Link2, Pencil, Plus, Search, Trash2, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import CollectionFormModal from '../components/CollectionFormModal'
import ConfirmDialog from '../components/ConfirmDialog'
import MediaCard from '../components/MediaCard'
import Modal from '../components/Modal'
import Poster from '../components/Poster'
import { EmptyState, ErrorState, SkeletonCards } from '../components/States'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { collections as collectionsApi } from '../services/api'
import { plural } from '../utils/format'
import { matchesQuery, sortItems } from '../utils/media'

function AddItemsModal({ open, available, onClose, onAdd }) {
  const [chosen, setChosen] = useState(new Set())
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const shown = available.filter((item) => matchesQuery(item, q))

  async function add() {
    setBusy(true)
    try {
      await onAdd([...chosen])
      setChosen(new Set())
      onClose()
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open}
      title="Add items from your library"
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="btn btn-primary" onClick={add} disabled={busy || chosen.size === 0}>
            {busy && <span className="spinner" />} Add {chosen.size ? plural(chosen.size, 'item') : ''}
          </button>
        </>
      }
    >
      {available.length === 0 ? (
        <EmptyState title="Everything is already here">Every item in your library is already in this collection.</EmptyState>
      ) : (
        <>
          <div className="input-wrap" style={{ marginBottom: 12 }}>
            <Search className="input-icon" size={18} aria-hidden="true" />
            <input className="input" type="search" placeholder="Filter your library…" aria-label="Filter your library" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <div className="pick-list">
            {shown.map((item) => (
              <label key={item.id} className="pick-row">
                <input
                  type="checkbox"
                  checked={chosen.has(item.id)}
                  onChange={() =>
                    setChosen((set) => {
                      const next = new Set(set)
                      if (next.has(item.id)) next.delete(item.id)
                      else next.add(item.id)
                      return next
                    })
                  }
                />
                <Poster item={item} className="pick-thumb" />
                <span style={{ minWidth: 0 }}>
                  <strong>{item.title}</strong>
                  <small>{[item.creator, item.release_year].filter(Boolean).join(' · ')}</small>
                </span>
              </label>
            ))}
          </div>
        </>
      )}
    </Modal>
  )
}

export default function CollectionDetailPage() {
  const { id } = useParams()
  const collectionId = Number(id)
  const navigate = useNavigate()
  const toast = useToast()
  const { items, collections, status, refresh, patchItem } = useLibrary()
  const detail = useAsync((signal) => collectionsApi.detail(collectionId, { signal }), [collectionId])
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [adding, setAdding] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [removing, setRemoving] = useState(null)

  const collection = collections.find((c) => c.id === collectionId)
  const memberIds = useMemo(() => new Set(detail.data?.itemIds || []), [detail.data])
  const members = useMemo(() => sortItems(items.filter((i) => memberIds.has(i.id)), 'title'), [items, memberIds])
  const available = useMemo(() => items.filter((i) => !memberIds.has(i.id)), [items, memberIds])

  async function reloadAll() {
    await Promise.all([refresh().catch(() => {}), detail.reload()])
  }

  async function toggleShare() {
    setSharing(true)
    try {
      if (collection.is_shared) {
        await collectionsApi.unshare(collectionId)
        toast('Sharing turned off — the old link no longer works', 'info')
      } else {
        await collectionsApi.share(collectionId)
        toast('Public link created')
      }
      await reloadAll()
    } catch (error) {
      toast(error.message, 'error')
    } finally {
      setSharing(false)
    }
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(detail.data.shareUrl)
      toast('Link copied to clipboard')
    } catch {
      toast('Copy failed — select the link and copy it manually', 'error')
    }
  }

  if (detail.error?.kind === 'notfound' || (status === 'ready' && !collection && !detail.loading)) {
    return (
      <EmptyState title="Collection not found" action={<Link className="btn btn-primary" to="/collections">Back to My Collections</Link>}>
        It may have been deleted, or it belongs to someone else.
      </EmptyState>
    )
  }

  return (
    <>
      <Link to="/collections" className="back-link">
        <ArrowLeft size={16} /> My Collections
      </Link>
      <div className="page-head">
        <div style={{ minWidth: 0 }}>
          <h1 className="page-title" style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            {collection?.name || '…'}
            {collection?.is_shared && (
              <span className="pill">
                <Globe size={13} /> Shared
              </span>
            )}
          </h1>
          {collection?.description && <p className="page-sub">{collection.description}</p>}
          <p className="muted" style={{ marginTop: 4, fontSize: 13 }}>
            {collection ? plural(collection.item_count, 'item') : ''}
          </p>
        </div>
        <div className="toolbar">
          <button type="button" className="btn btn-primary" onClick={() => setAdding(true)} disabled={!collection}>
            <Plus size={18} /> Add items
          </button>
          <a className="btn btn-ghost" href={collectionsApi.exportUrl(collectionId)} target="_blank" rel="noreferrer">
            <Download size={16} /> Export PDF
          </a>
          <button type="button" className="btn btn-ghost" onClick={() => setEditing(true)} disabled={!collection}>
            <Pencil size={16} /> Edit
          </button>
          <button type="button" className="btn btn-danger" onClick={() => setDeleting(true)} disabled={!collection}>
            <Trash2 size={16} /> Delete
          </button>
        </div>
      </div>

      {collection && (
        <section className="card panel share-panel" aria-labelledby="share-title">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2 className="panel-title" id="share-title" style={{ fontSize: 16 }}>
              <Link2 size={18} /> {collection.is_shared ? 'Public link is on' : 'Share this collection'}
              {collection.is_shared && detail.data?.sharedSince && <span className="muted" style={{ fontWeight: 600, fontSize: 13 }}>· since {detail.data.sharedSince}</span>}
            </h2>
            {collection.is_shared && detail.data?.shareUrl ? (
              <div className="share-link">
                <input className="input" readOnly value={detail.data.shareUrl} aria-label="Public share link" onFocus={(e) => e.target.select()} />
                <button type="button" className="btn btn-primary btn-sm" onClick={copyLink}>
                  <Copy size={15} /> Copy
                </button>
                <a className="btn btn-ghost btn-sm" href={detail.data.shareUrl} target="_blank" rel="noreferrer">
                  <ExternalLink size={15} /> Open
                </a>
              </div>
            ) : (
              <p className="muted" style={{ marginTop: 6, fontSize: 14 }}>
                Create an unguessable public link anyone can open — titles, covers and ratings only, never your notes or tags.
              </p>
            )}
          </div>
          <button type="button" className={collection.is_shared ? 'btn btn-danger' : 'btn btn-outline'} onClick={toggleShare} disabled={sharing}>
            {sharing && <span className="spinner" />} {collection.is_shared ? 'Stop sharing' : 'Create share link'}
          </button>
        </section>
      )}

      <section className="card panel section">
        {detail.error ? (
          <ErrorState error={detail.error} onRetry={detail.reload} />
        ) : detail.loading && !detail.data ? (
          <SkeletonCards count={6} />
        ) : members.length === 0 ? (
          <EmptyState title="This collection is empty" action={<button className="btn btn-primary" onClick={() => setAdding(true)}><Plus size={18} /> Add items</button>}>
            Add items from your library to fill it up.
          </EmptyState>
        ) : (
          <div className="media-grid">
            {members.map((item) => (
              <MediaCard
                key={item.id}
                item={item}
                to={`/items/${item.id}`}
                autoCover="item"
                onCoverFound={(url) => patchItem(item.id, { image_url: url })}
                menu={[{ label: 'Remove from collection', icon: X, onClick: () => setRemoving(item), danger: true }]}
              />
            ))}
          </div>
        )}
      </section>

      <AddItemsModal
        open={adding}
        available={available}
        onClose={() => setAdding(false)}
        onAdd={async (ids) => {
          try {
            await collectionsApi.addItems(collectionId, ids)
            toast(`Added ${plural(ids.length, 'item')}`)
            await reloadAll()
          } catch (error) {
            toast(error.message, 'error')
            throw error
          }
        }}
      />
      <CollectionFormModal open={editing} collection={collection} onClose={() => setEditing(false)} onSaved={() => refresh().catch(() => {})} />
      <ConfirmDialog
        open={deleting}
        title="Delete collection?"
        message={`“${collection?.name}” will be deleted. Its items stay in your library.`}
        onClose={() => setDeleting(false)}
        onConfirm={async () => {
          await collectionsApi.remove(collectionId)
          toast('Collection deleted')
          await refresh().catch(() => {})
          navigate('/collections', { replace: true })
        }}
      />
      <ConfirmDialog
        open={Boolean(removing)}
        title="Remove from collection?"
        confirmLabel="Remove"
        message={removing ? `“${removing.title}” will be removed from this collection but stays in your library.` : ''}
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          await collectionsApi.removeItem(collectionId, removing.id)
          toast(`Removed “${removing.title}”`)
          await reloadAll()
        }}
      />
    </>
  )
}
