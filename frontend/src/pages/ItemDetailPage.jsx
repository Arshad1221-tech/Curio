import { ArrowLeft, ExternalLink, FolderPlus, Heart, Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import Poster from '../components/Poster'
import { EmptyState, ErrorState, PageLoader } from '../components/States'
import { StarInput } from '../components/Stars'
import TypeLabel from '../components/TypeLabel'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { useItemActions } from '../hooks/useItemActions'
import { items as itemsApi } from '../services/api'
import { cx, formatDate } from '../utils/format'
import { STATUSES, typeMeta } from '../utils/media'

const SOURCES = { manual: 'Added manually', tmdb: 'TMDB', google_books: 'Google Books', itunes: 'iTunes', catalogue: 'Curio catalogue', community: 'Curio community' }

export default function ItemDetailPage() {
  const { id } = useParams()
  const itemId = Number(id)
  const navigate = useNavigate()
  const toast = useToast()
  const { items, collections, patchItem } = useLibrary()
  const remote = useAsync((signal) => itemsApi.get(itemId, { signal }), [itemId])
  const extra = useAsync(() => itemsApi.editValues(itemId), [itemId])
  const [savingRating, setSavingRating] = useState(false)
  const item = items.find((i) => i.id === itemId) || remote.data
  const actions = useItemActions({ onDeleted: () => navigate('/collections', { replace: true }), onChanged: () => { remote.reload(); extra.reload() } })

  if (remote.error?.kind === 'notfound') {
    return (
      <EmptyState title="Item not found" action={<Link className="btn btn-primary" to="/collections">Back to My Collections</Link>}>
        It may have been deleted, or it isn’t in your library.
      </EmptyState>
    )
  }
  if (remote.error && !item) return <ErrorState error={remote.error} onRetry={remote.reload} />
  if (!item) return <PageLoader />

  const meta = typeMeta(item.media_type)
  const memberIds = extra.data?.collection_ids || []
  const memberCollections = collections.filter((c) => memberIds.includes(c.id))

  async function rate(rating) {
    setSavingRating(true)
    const previous = item.rating
    patchItem(item.id, { rating: rating || null })
    try {
      await itemsApi.update(item.id, { rating })
      toast(rating ? `Rated “${item.title}” ${rating}★` : 'Rating cleared')
    } catch (error) {
      patchItem(item.id, { rating: previous })
      toast(error.message, 'error')
    } finally {
      setSavingRating(false)
    }
  }

  return (
    <>
      <Link to="/collections" className="back-link">
        <ArrowLeft size={16} /> My Collections
      </Link>
      <div className="item-detail">
        <div className="item-detail-cover">
          <Poster item={item} natural autoCover="item" onCoverFound={(url) => patchItem(item.id, { image_url: url })} />
          <div className="item-detail-actions">
            <button type="button" className={cx('btn btn-ghost', item.is_favourite && 'is-fav')} onClick={() => actions.toggleFavourite(item)} aria-pressed={item.is_favourite}>
              <Heart size={16} fill={item.is_favourite ? 'currentColor' : 'none'} /> {item.is_favourite ? 'Favourited' : 'Add to favourites'}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => actions.openEdit(item)}>
              <Pencil size={16} /> Edit item
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => actions.openCollections([item.id])}>
              <FolderPlus size={16} /> Collections
            </button>
            <button type="button" className="btn btn-danger" onClick={() => actions.openDelete(item)}>
              <Trash2 size={16} /> Delete
            </button>
          </div>
        </div>

        <div className="item-detail-body">
          <p className="eyebrow">
            <TypeLabel type={item.media_type} /> · {STATUSES[item.status]}
          </p>
          <h1 className="page-title">{item.title}</h1>
          <p className="item-detail-sub">{[item.creator, item.release_year].filter(Boolean).join(' · ')}</p>

          <div className="item-detail-row">
            <StarInput value={item.rating} onChange={rate} disabled={savingRating} />
            <label className="visually-hidden" htmlFor="status-select">
              Status
            </label>
            <select id="status-select" className="select select-sm" value={item.status} onChange={(e) => actions.setStatus(item, e.target.value)}>
              {Object.entries(STATUSES).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </div>

          {(item.genres.length > 0 || item.tags.length > 0) && (
            <div className="chip-row">
              {item.genres.map((g) => (
                <span key={g} className="pill">
                  {g}
                </span>
              ))}
              {item.tags.map((t) => (
                <Link key={t} to={`/collections?q=${encodeURIComponent(t)}`} className="pill pill-muted">
                  #{t}
                </Link>
              ))}
            </div>
          )}

          {item.description && (
            <section className="detail-section">
              <h2>About</h2>
              <p className="prewrap">{item.description}</p>
            </section>
          )}
          {item.notes && (
            <section className="detail-section">
              <h2>Your notes</h2>
              <p className="notes prewrap">{item.notes}</p>
            </section>
          )}

          <section className="card panel detail-section">
            <h2>Details</h2>
            <dl className="meta-list">
              <dt>Type</dt>
              <dd>{meta.label}</dd>
              {item.creator && (
                <>
                  <dt>{meta.creator}</dt>
                  <dd>{item.creator}</dd>
                </>
              )}
              {item.release_year && (
                <>
                  <dt>Year</dt>
                  <dd>{item.release_year}</dd>
                </>
              )}
              <dt>Added</dt>
              <dd>{formatDate(item.created_at)}</dd>
              <dt>Collections</dt>
              <dd>
                {extra.loading && !extra.data
                  ? '…'
                  : memberCollections.length
                    ? memberCollections.map((c, i) => (
                        <span key={c.id}>
                          {i > 0 && ', '}
                          <Link to={`/collections/${c.id}`}>{c.name}</Link>
                        </span>
                      ))
                    : 'None yet'}
              </dd>
              <dt>Source</dt>
              <dd>
                {SOURCES[item.external_source] || item.external_source}
                {extra.data?.external_url && (
                  <>
                    {' · '}
                    <a href={extra.data.external_url} target="_blank" rel="noreferrer">
                      View online <ExternalLink size={13} style={{ verticalAlign: '-2px' }} />
                    </a>
                  </>
                )}
              </dd>
            </dl>
          </section>
        </div>
      </div>
      {actions.modals}
    </>
  )
}
