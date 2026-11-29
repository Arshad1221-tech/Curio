import { ArrowRight, BookOpen, Clapperboard, Clock, Download, Folder, FolderPlus, Heart, LayoutGrid, Layers, List, Music, Pencil, Plus, Trash2, Tv } from 'lucide-react'
import { useDeferredValue, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import CollectionFormModal from '../components/CollectionFormModal'
import ConfirmDialog from '../components/ConfirmDialog'
import ItemFormModal from '../components/ItemFormModal'
import MediaCard from '../components/MediaCard'
import Menu from '../components/Menu'
import Poster from '../components/Poster'
import StatCard from '../components/StatCard'
import { EmptyState, ErrorState, SkeletonCards } from '../components/States'
import { Stars } from '../components/Stars'
import TypeLabel from '../components/TypeLabel'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { useItemActions } from '../hooks/useItemActions'
import { collections as collectionsApi } from '../services/api'
import { cx, plural } from '../utils/format'
import { CATEGORIES, categoryOf, matchesQuery, SORTS, sortItems, STATUSES } from '../utils/media'

function CollectionCard({ collection, covers, onEdit, onDelete }) {
  const navigate = useNavigate()
  const images = (covers || []).slice(0, 4)
  return (
    <article className="collection-card card">
      <Link to={`/collections/${collection.id}`} className="collection-mosaic" aria-label={`Open ${collection.name}`}>
        {images.length ? images.map((src) => <img key={src} src={src} alt="" loading="lazy" referrerPolicy="no-referrer" />) : <Folder size={34} aria-hidden="true" />}
      </Link>
      <div className="collection-card-body">
        <span className="collection-icon" aria-hidden="true">
          <Folder size={18} />
        </span>
        <Link to={`/collections/${collection.id}`} className="collection-name">
          <strong>{collection.name}</strong>
          <span>
            {plural(collection.item_count, 'item')}
            {collection.is_shared ? ' · Shared' : ''}
          </span>
        </Link>
        <Menu
          label={`Actions for ${collection.name}`}
          items={[
            { label: 'Open', icon: ArrowRight, onClick: () => navigate(`/collections/${collection.id}`) },
            { label: 'Rename / describe', icon: Pencil, onClick: () => onEdit(collection) },
            { label: 'Export PDF', icon: Download, onClick: () => window.open(collectionsApi.exportUrl(collection.id), '_blank', 'noopener') },
            { label: 'Delete collection', icon: Trash2, onClick: () => onDelete(collection), danger: true, separatorBefore: true },
          ]}
        />
      </div>
    </article>
  )
}

function ItemRow({ item, menu, favourite, onCoverFound }) {
  return (
    <div className="media-list-row">
      <Link to={`/items/${item.id}`} aria-hidden="true" tabIndex={-1}>
        <Poster item={item} autoCover="item" onCoverFound={onCoverFound} />
      </Link>
      <div style={{ minWidth: 0 }}>
        <Link to={`/items/${item.id}`} className="media-card-title" style={{ color: 'inherit' }}>
          {item.title}
        </Link>
        <div className="media-card-meta" style={{ flexWrap: 'wrap' }}>
          <TypeLabel type={item.media_type} />
          {item.creator && <span>· {item.creator}</span>}
          {item.release_year && <span>· {item.release_year}</span>}
          <span className="pill pill-muted">{STATUSES[item.status]}</span>
          <Stars rating={item.rating} size={12} />
        </div>
      </div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
        <button type="button" className={cx('icon-btn icon-btn-sm', favourite.active && 'is-active')} onClick={favourite.onToggle} aria-pressed={favourite.active} aria-label={favourite.active ? 'Remove from favourites' : 'Add to favourites'}>
          <Heart size={16} fill={favourite.active ? 'currentColor' : 'none'} />
        </button>
        <Menu items={menu} label={`Actions for ${item.title}`} />
      </div>
    </div>
  )
}

export default function CollectionsPage() {
  const { items, collections, status, error, refresh, patchItem } = useLibrary()
  const toast = useToast()
  const [params, setParams] = useSearchParams()
  const [adding, setAdding] = useState(false)
  const [collectionForm, setCollectionForm] = useState(null) // {collection?}
  const [deletingCollection, setDeletingCollection] = useState(null)
  const covers = useAsync((signal) => collectionsApi.covers({ signal }), [collections.length])
  const actions = useItemActions()

  const category = categoryOf(params.get('category') || 'all')
  const q = useDeferredValue(params.get('q') || '')
  const statusFilter = params.get('status') || ''
  const sort = params.get('sort') || 'recent'
  const view = params.get('view') === 'list' ? 'list' : 'grid'
  const favouritesOnly = params.get('favourites') === '1'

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

  const countFor = (types) => items.filter((i) => types.includes(i.media_type)).length
  const filtered = useMemo(() => {
    const list = items.filter(
      (item) =>
        category.types.includes(item.media_type) &&
        (!statusFilter || item.status === statusFilter) &&
        (!favouritesOnly || item.is_favourite) &&
        matchesQuery(item, q),
    )
    return sortItems(list, sort)
  }, [items, category, statusFilter, favouritesOnly, q, sort])
  const recent = useMemo(() => sortItems(items, 'recent').slice(0, 6), [items])
  const filtering = Boolean(q || statusFilter || favouritesOnly || category.key !== 'all')
  const loading = status === 'loading'

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">My Collections</h1>
          <p className="page-sub">All your books, movies, and music in one place.</p>
        </div>
      </div>

      <div className="stat-grid three">
        <StatCard icon={BookOpen} label="Books" value={countFor(['book'])} unit="items" art="books" loading={loading} />
        <StatCard icon={Clapperboard} label="Movies & TV" value={countFor(['movie', 'tv'])} unit="items" art="reel" loading={loading} />
        <StatCard icon={Music} label="Music" value={countFor(['song', 'album'])} unit="items" art="headphones" loading={loading} />
      </div>

      <div className="tabs-row">
        <div className="underline-tabs" role="tablist" aria-label="Category">
          {CATEGORIES.filter((c) => c.key !== 'other' || countFor(c.types) > 0).map((c) => {
            const Icon = c.icon || Layers
            return (
              <button key={c.key} type="button" role="tab" aria-selected={category.key === c.key} className="underline-tab" onClick={() => setParam('category', c.key === 'all' ? '' : c.key)}>
                <Icon size={16} aria-hidden="true" /> {c.label === 'All' ? 'All Items' : c.label}
              </button>
            )
          })}
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setAdding(true)}>
          <Plus size={18} /> Add Item
        </button>
      </div>

      {error && status === 'error' ? (
        <div className="card panel">
          <ErrorState error={error} onRetry={() => refresh().catch(() => {})} />
        </div>
      ) : (
        <>
          {!filtering && (
            <section className="card panel section" aria-labelledby="recent-title">
              <div className="panel-head">
                <h2 className="panel-title" id="recent-title">
                  <Clock size={20} /> Recently Added
                </h2>
                <button type="button" className="link-more" style={{ background: 'none', border: 0 }} onClick={() => setParam('sort', 'recent')}>
                  View All <ArrowRight size={14} />
                </button>
              </div>
              {loading ? (
                <SkeletonCards count={6} className="media-row" />
              ) : recent.length ? (
                <div className="media-row">
                  {recent.map((item) => (
                    <MediaCard
                      key={item.id}
                      item={item}
                      to={`/items/${item.id}`}
                      boxed={false}
                      autoCover="item"
                      onCoverFound={(url) => patchItem(item.id, { image_url: url })}
                      menu={actions.menuFor(item)}
                    />
                  ))}
                </div>
              ) : (
                <EmptyState icon={Layers} title="Your library is empty" action={<button className="btn btn-primary" onClick={() => setAdding(true)}><Plus size={18} /> Add your first item</button>}>
                  Add books, movies, shows and music — Curio can fill in the details for you.
                </EmptyState>
              )}
            </section>
          )}

          {!filtering && (
            <section className="card panel section" aria-labelledby="collections-title">
              <div className="panel-head">
                <h2 className="panel-title" id="collections-title">
                  <Layers size={20} /> Your Collections
                </h2>
                <button type="button" className="btn btn-outline btn-sm" onClick={() => setCollectionForm({})}>
                  <FolderPlus size={16} /> New collection
                </button>
              </div>
              {loading ? (
                <SkeletonCards count={3} className="collection-grid" />
              ) : collections.length ? (
                <div className="collection-grid">
                  {collections.map((collection) => (
                    <CollectionCard
                      key={collection.id}
                      collection={collection}
                      covers={covers.data?.[collection.id]}
                      onEdit={(c) => setCollectionForm({ collection: c })}
                      onDelete={setDeletingCollection}
                    />
                  ))}
                </div>
              ) : (
                <EmptyState icon={FolderPlus} title="No collections yet" action={<button className="btn btn-outline" onClick={() => setCollectionForm({})}><FolderPlus size={16} /> Create a collection</button>}>
                  Group items into lists like “Summer reads” or “Road trip playlist”.
                </EmptyState>
              )}
            </section>
          )}

          <section className="card panel section" aria-labelledby="library-title">
            <div className="panel-head" style={{ flexWrap: 'wrap' }}>
              <h2 className="panel-title" id="library-title">
                <Layers size={20} /> {category.key === 'all' ? 'All Items' : category.label}
                <span className="pill pill-muted">{filtered.length}</span>
              </h2>
              <div className="toolbar">
                <label className="visually-hidden" htmlFor="status-filter">
                  Status
                </label>
                <select id="status-filter" className="select select-sm" value={statusFilter} onChange={(e) => setParam('status', e.target.value)}>
                  <option value="">Any status</option>
                  {Object.entries(STATUSES).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
                <label className="visually-hidden" htmlFor="sort-filter">
                  Sort by
                </label>
                <select id="sort-filter" className="select select-sm" value={sort} onChange={(e) => setParam('sort', e.target.value === 'recent' ? '' : e.target.value)}>
                  {Object.entries(SORTS).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
                <button type="button" className={cx('chip', favouritesOnly && 'is-on')} aria-pressed={favouritesOnly} onClick={() => setParam('favourites', favouritesOnly ? '' : '1')}>
                  <Heart size={14} fill={favouritesOnly ? 'currentColor' : 'none'} /> Favourites
                </button>
                <div className="view-switch" role="group" aria-label="View">
                  <button type="button" aria-pressed={view === 'grid'} aria-label="Grid view" onClick={() => setParam('view', '')}>
                    <LayoutGrid size={16} />
                  </button>
                  <button type="button" aria-pressed={view === 'list'} aria-label="List view" onClick={() => setParam('view', 'list')}>
                    <List size={16} />
                  </button>
                </div>
              </div>
            </div>
            {q && (
              <p className="muted" style={{ marginBottom: 14 }} aria-live="polite">
                {plural(filtered.length, 'result')} for “{q}”
              </p>
            )}
            {loading ? (
              <SkeletonCards count={8} />
            ) : filtered.length === 0 ? (
              <EmptyState icon={category.key === 'tv' ? Tv : Layers} title={items.length ? 'No items match' : 'Nothing here yet'}>
                {items.length ? 'Try a different search or clear a filter.' : 'Add your first item to start your collection.'}
              </EmptyState>
            ) : view === 'grid' ? (
              <div className="media-grid">
                {filtered.map((item) => (
                  <MediaCard
                    key={item.id}
                    item={item}
                    to={`/items/${item.id}`}
                    autoCover="item"
                    onCoverFound={(url) => patchItem(item.id, { image_url: url })}
                    favourite={actions.favouriteFor(item)}
                    menu={actions.menuFor(item)}
                    meta={
                      <>
                        <TypeLabel type={item.media_type} />
                        {item.rating ? <Stars rating={item.rating} size={11} /> : null}
                      </>
                    }
                  />
                ))}
              </div>
            ) : (
              <div className="media-list">
                {filtered.map((item) => (
                  <ItemRow key={item.id} item={item} menu={actions.menuFor(item)} favourite={actions.favouriteFor(item)} onCoverFound={(url) => patchItem(item.id, { image_url: url })} />
                ))}
              </div>
            )}
          </section>
        </>
      )}

      <ItemFormModal open={adding} onClose={() => setAdding(false)} />
      <CollectionFormModal
        open={Boolean(collectionForm)}
        collection={collectionForm?.collection}
        onClose={() => setCollectionForm(null)}
        onSaved={() => refresh().then(() => covers.reload()).catch(() => {})}
      />
      <ConfirmDialog
        open={Boolean(deletingCollection)}
        title="Delete collection?"
        message={deletingCollection ? `“${deletingCollection.name}” will be deleted. Its items stay in your library.` : ''}
        onClose={() => setDeletingCollection(null)}
        onConfirm={async () => {
          await collectionsApi.remove(deletingCollection.id)
          toast(`Collection “${deletingCollection.name}” deleted`)
          await refresh().catch(() => {})
        }}
      />
      {actions.modals}
    </>
  )
}
