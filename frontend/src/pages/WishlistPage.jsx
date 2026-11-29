import { Bookmark, CheckCircle2, Clock, FolderPlus, Hourglass, LayoutGrid, List, Pencil, Plus, Trash2 } from 'lucide-react'
import { useDeferredValue, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import ConfirmDialog from '../components/ConfirmDialog'
import ItemFormModal from '../components/ItemFormModal'
import MediaCard from '../components/MediaCard'
import Menu from '../components/Menu'
import Poster from '../components/Poster'
import StatCard from '../components/StatCard'
import { EmptyState, ErrorState, SkeletonCards } from '../components/States'
import TypeLabel from '../components/TypeLabel'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { useItemActions } from '../hooks/useItemActions'
import { items as itemsApi } from '../services/api'
import { plural } from '../utils/format'
import { CATEGORIES, categoryOf, matchesQuery, SORTS, sortItems } from '../utils/media'

export default function WishlistPage() {
  const { items, status, error, refresh, patchItem, removeItemLocal } = useLibrary()
  const toast = useToast()
  const [params, setParams] = useSearchParams()
  const [selected, setSelected] = useState(new Set())
  const [adding, setAdding] = useState(false)
  const [bulkDelete, setBulkDelete] = useState(false)
  const [bulkBusy, setBulkBusy] = useState(false)
  const actions = useItemActions()

  const category = categoryOf(params.get('category') || 'all')
  const q = useDeferredValue(params.get('q') || '')
  const sort = params.get('sort') || 'recent'
  const view = params.get('view') === 'list' ? 'list' : 'grid'

  function setParam(key, value) {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (value) next.set(key, value)
        else next.delete(key)
        return next
      },
      { replace: true },
    )
  }

  const wishlist = useMemo(() => items.filter((i) => i.status === 'wishlist'), [items])
  const shown = useMemo(
    () => sortItems(wishlist.filter((i) => category.types.includes(i.media_type) && matchesQuery(i, q)), sort),
    [wishlist, category, q, sort],
  )
  const countIn = (types) => wishlist.filter((i) => types.includes(i.media_type)).length
  const inProgress = items.filter((i) => i.status === 'in_progress').length
  const completed = items.filter((i) => i.status === 'completed').length
  const allSelected = shown.length > 0 && shown.every((i) => selected.has(i.id))
  const loading = status === 'loading'

  function toggle(id) {
    setSelected((set) => {
      const next = new Set(set)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  async function bulkStatus(nextStatus) {
    setBulkBusy(true)
    const ids = [...selected]
    let done = 0
    for (const id of ids) {
      try {
        await itemsApi.update(id, { status: nextStatus })
        patchItem(id, { status: nextStatus })
        done += 1
      } catch (err) {
        toast(err.message, 'error')
        break
      }
    }
    setBulkBusy(false)
    setSelected(new Set())
    if (done) toast(`${plural(done, 'item')} marked as ${nextStatus === 'completed' ? 'completed' : 'in progress'}`)
    refresh().catch(() => {})
  }

  const menuFor = (item) => [
    { label: 'Mark in progress', icon: Clock, onClick: () => actions.setStatus(item, 'in_progress') },
    { label: 'Mark collected (completed)', icon: CheckCircle2, onClick: () => actions.setStatus(item, 'completed') },
    { label: 'Add to collection', icon: FolderPlus, onClick: () => actions.openCollections([item.id]) },
    { label: 'Edit details', icon: Pencil, onClick: () => actions.openEdit(item) },
    { label: 'Remove', icon: Trash2, onClick: () => actions.openDelete(item), danger: true, separatorBefore: true },
  ]

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Wishlist</h1>
          <p className="page-sub">Items you want to read, watch, or listen to later.</p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setAdding(true)}>
          <Plus size={18} /> Add to wishlist
        </button>
      </div>

      <div className="stat-grid three">
        <StatCard icon={Bookmark} label="On your wishlist" value={wishlist.length} loading={loading} />
        <StatCard icon={Hourglass} label="In progress" value={inProgress} loading={loading} to="/collections?status=in_progress" />
        <StatCard icon={CheckCircle2} label="Completed" value={completed} loading={loading} to="/collections?status=completed" />
      </div>

      <div className="tabs tabs-fill" role="tablist" aria-label="Category" style={{ marginBottom: 16 }}>
        {CATEGORIES.filter((c) => c.key !== 'other' || countIn(c.types) > 0).map((c) => {
          const Icon = c.icon || LayoutGrid
          return (
            <button key={c.key} type="button" role="tab" className="tab" aria-selected={category.key === c.key} onClick={() => setParam('category', c.key === 'all' ? '' : c.key)}>
              <Icon size={17} aria-hidden="true" /> {c.label} <span className="count">({countIn(c.types)})</span>
            </button>
          )
        })}
      </div>

      <div className="card panel">
        <div className="toolbar" style={{ marginBottom: 18 }}>
          <label className="check">
            <input
              type="checkbox"
              checked={allSelected}
              disabled={!shown.length}
              onChange={() => setSelected(allSelected ? new Set() : new Set(shown.map((i) => i.id)))}
              aria-label="Select all shown items"
            />
            <span className="visually-hidden">Select all</span>
          </label>
          <label className="field-label" htmlFor="wish-sort" style={{ margin: 0 }}>
            Sort by:
          </label>
          <select id="wish-sort" className="select select-sm" value={sort} onChange={(e) => setParam('sort', e.target.value === 'recent' ? '' : e.target.value)}>
            {Object.entries(SORTS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
          {selected.size > 0 && (
            <div className="bulk-bar" role="region" aria-label="Bulk actions">
              <strong>{selected.size} selected</strong>
              <button type="button" className="btn btn-sm btn-outline" disabled={bulkBusy} onClick={() => bulkStatus('completed')}>
                {bulkBusy ? <span className="spinner" /> : <CheckCircle2 size={15} />} Mark collected
              </button>
              <button type="button" className="btn btn-sm btn-ghost" disabled={bulkBusy} onClick={() => actions.openCollections([...selected])}>
                <FolderPlus size={15} /> Add to collection
              </button>
              <button type="button" className="btn btn-sm btn-danger" disabled={bulkBusy} onClick={() => setBulkDelete(true)}>
                <Trash2 size={15} /> Remove
              </button>
            </div>
          )}
          <span className="spacer" />
          <div className="view-switch" role="group" aria-label="View">
            <button type="button" aria-pressed={view === 'grid'} aria-label="Grid view" onClick={() => setParam('view', '')}>
              <LayoutGrid size={16} />
            </button>
            <button type="button" aria-pressed={view === 'list'} aria-label="List view" onClick={() => setParam('view', 'list')}>
              <List size={16} />
            </button>
          </div>
        </div>

        {error && status === 'error' ? (
          <ErrorState error={error} onRetry={() => refresh().catch(() => {})} />
        ) : loading ? (
          <SkeletonCards count={8} />
        ) : shown.length === 0 ? (
          <EmptyState
            icon={Bookmark}
            title={wishlist.length ? 'No wishlist items match' : 'Your wishlist is empty'}
            action={
              !wishlist.length && (
                <Link className="btn btn-primary" to="/recommendations">
                  Find something new
                </Link>
              )
            }
          >
            {wishlist.length ? 'Try another category or search term.' : 'Save recommendations or discoveries to your wishlist and they will appear here.'}
          </EmptyState>
        ) : view === 'grid' ? (
          <div className="media-grid">
            {shown.map((item) => (
              <MediaCard
                key={item.id}
                item={item}
                to={`/items/${item.id}`}
                autoCover="item"
                onCoverFound={(url) => patchItem(item.id, { image_url: url })}
                select={{ checked: selected.has(item.id), onChange: () => toggle(item.id) }}
                favourite={actions.favouriteFor(item)}
                menu={menuFor(item)}
              />
            ))}
          </div>
        ) : (
          <div className="media-list">
            {shown.map((item) => (
              <div key={item.id} className="media-list-row" style={{ gridTemplateColumns: 'auto 56px minmax(0,1fr) auto' }}>
                <input type="checkbox" className="row-check" checked={selected.has(item.id)} onChange={() => toggle(item.id)} aria-label={`Select ${item.title}`} />
                <Link to={`/items/${item.id}`} tabIndex={-1} aria-hidden="true">
                  <Poster item={item} autoCover="item" onCoverFound={(url) => patchItem(item.id, { image_url: url })} />
                </Link>
                <div style={{ minWidth: 0 }}>
                  <Link to={`/items/${item.id}`} className="media-card-title" style={{ color: 'inherit' }}>
                    {item.title}
                  </Link>
                  <div className="media-card-meta">
                    <TypeLabel type={item.media_type} />
                    {item.creator && <span>· {item.creator}</span>}
                  </div>
                </div>
                <Menu items={menuFor(item)} label={`Actions for ${item.title}`} />
              </div>
            ))}
          </div>
        )}
      </div>

      <ItemFormModal open={adding} defaultStatus="wishlist" onClose={() => setAdding(false)} />
      <ConfirmDialog
        open={bulkDelete}
        title={`Remove ${plural(selected.size, 'item')}?`}
        message="The selected items will be deleted from your library and all collections. This can’t be undone."
        confirmLabel="Remove"
        onClose={() => setBulkDelete(false)}
        onConfirm={async () => {
          for (const id of [...selected]) {
            await itemsApi.remove(id)
            removeItemLocal(id)
          }
          toast(`Removed ${plural(selected.size, 'item')}`)
          setSelected(new Set())
          refresh().catch(() => {})
        }}
      />
      {actions.modals}
    </>
  )
}
