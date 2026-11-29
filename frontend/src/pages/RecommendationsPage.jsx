import { Bookmark, Globe, Info, LayoutGrid, Plus, SlidersHorizontal, Sparkles, ThumbsUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import HeroCarousel from '../components/HeroCarousel'
import MediaCard from '../components/MediaCard'
import { EmptyState, ErrorState, SkeletonCards } from '../components/States'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { recommendations, stats as statsApi } from '../services/api'
import { CATEGORIES, categoryOf, typeMeta } from '../utils/media'

const keyOf = (r) => `${r.media_type}:${r.source}:${r.external_id || r.title}`

/** Turn the engine's explanation into a "Because…" headline. */
function headline(reason = '') {
  let m = reason.match(/^Matches your taste for (.+)$/)
  if (m) return ['Because you enjoy', m[1]]
  m = reason.match(/^More from (.+)$/)
  if (m) return ['Because you like', m[1]]
  m = reason.match(/^Similar to things you tagged (.+)$/)
  if (m) return ['Because you tagged', m[1]]
  m = reason.match(/^Shares themes like (.+)$/)
  if (m) return ['Because you like themes like', m[1]]
  return ['Picked for you', '']
}

export default function RecommendationsPage() {
  const toast = useToast()
  const { refresh } = useLibrary()
  const [params, setParams] = useSearchParams()
  const category = categoryOf(params.get('category') || 'all')
  const online = params.get('online') === '1'
  const [saved, setSaved] = useState({})

  const recs = useAsync((signal) => recommendations.list({ online, limit: 48, signal }), [online])
  const stats = useAsync((signal) => statsApi.get({ signal }), [])

  function setParam(key, value) {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      if (value) next.set(key, value)
      else next.delete(key)
      return next
    })
  }

  async function save(rec) {
    const key = keyOf(rec)
    setSaved((s) => ({ ...s, [key]: 'busy' }))
    try {
      await recommendations.save(rec)
      setSaved((s) => ({ ...s, [key]: 'done' }))
      toast(`“${rec.title}” added to your wishlist`)
      refresh().catch(() => {})
    } catch (error) {
      setSaved((s) => ({ ...s, [key]: undefined }))
      toast(error.message, 'error')
    }
  }

  const list = useMemo(() => (recs.data?.recommendations || []).filter((r) => category.types.includes(r.media_type)), [recs.data, category])
  const slides = useMemo(
    () =>
      list.slice(0, 4).map((rec) => {
        const [lead, focus] = headline(rec.reasons?.[0])
        const state = saved[keyOf(rec)]
        return {
          key: keyOf(rec),
          item: rec,
          autoCover: 'search',
          eyebrow: rec.match_percent ? `${rec.match_percent}% match` : 'Starter pick',
          title: focus ? lead : rec.title,
          highlight: focus || null,
          subtitle: focus ? `You might enjoy ${rec.title}${rec.creator ? ` by ${rec.creator}` : ''}.` : rec.reasons?.[0] || '',
          actions: (
            <>
              <button type="button" className="btn btn-primary" onClick={() => save(rec)} disabled={state === 'busy' || state === 'done'}>
                {state === 'done' ? <Bookmark size={16} /> : <Plus size={16} />} {state === 'done' ? 'On your wishlist' : 'Add to Wishlist'}
              </button>
              {rec.external_url && (
                <a className="btn btn-outline" href={rec.external_url} target="_blank" rel="noreferrer">
                  Details
                </a>
              )}
            </>
          ),
        }
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [list, saved],
  )

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Recommendations</h1>
          <p className="page-sub">Personalized suggestions based on your collections, ratings, favourites and tags.</p>
        </div>
      </div>

      <div className="tabs tabs-fill" role="tablist" aria-label="Category" style={{ marginBottom: 20 }}>
        {CATEGORIES.filter((c) => c.key !== 'other').map((c) => {
          const Icon = c.icon || LayoutGrid
          return (
            <button key={c.key} type="button" role="tab" className="tab" aria-selected={category.key === c.key} onClick={() => setParam('category', c.key === 'all' ? '' : c.key)}>
              <Icon size={17} aria-hidden="true" /> {c.label}
            </button>
          )
        })}
      </div>

      {recs.error ? (
        <div className="card panel">
          <ErrorState error={recs.error} onRetry={recs.reload} />
        </div>
      ) : (
        <>
          {recs.data?.cold_start && (
            <div className="alert alert-info section">
              <Info size={18} /> These are starter picks. Add and rate a few items to unlock personalised suggestions.
            </div>
          )}
          {recs.data?.online_errors?.length > 0 && (
            <div className="alert alert-error section">
              <Globe size={18} /> Some online suggestions couldn’t be loaded: {recs.data.online_errors.join(' ')}
            </div>
          )}

          <div className="section">
            {recs.loading && !recs.data ? <div className="skeleton" style={{ height: 230, borderRadius: 18 }} /> : slides.length ? <HeroCarousel slides={slides} label="Top recommendations" /> : null}
          </div>

          <section className="card panel section" aria-labelledby="more-title">
            <div className="panel-head">
              <h2 className="panel-title" id="more-title">
                <Sparkles size={20} /> More for You
              </h2>
              {recs.loading && recs.data && <span className="spinner" aria-label="Updating" />}
            </div>
            {recs.loading && !recs.data ? (
              <SkeletonCards count={8} />
            ) : list.length ? (
              <div className="media-grid">
                {(list.length > 4 ? list.slice(4) : list).map((rec) => (
                  <MediaCard
                    key={keyOf(rec)}
                    item={rec}
                    boxed={false}
                    autoCover="search"
                    meta={
                      <>
                        <ThumbsUp size={13} aria-hidden="true" /> {typeMeta(rec.media_type).label}
                        {rec.match_percent ? <strong style={{ color: 'var(--text)' }}>· {rec.match_percent}%</strong> : null}
                      </>
                    }
                    posterAction={{ label: `Add ${rec.title} to wishlist`, onClick: () => save(rec), busy: saved[keyOf(rec)] === 'busy', done: saved[keyOf(rec)] === 'done' }}
                  />
                ))}
              </div>
            ) : (
              <EmptyState icon={Sparkles} title={`No ${category.key === 'all' ? '' : category.label.toLowerCase() + ' '}suggestions right now`}>
                Save and rate more items in this category, or include online suggestions below.
              </EmptyState>
            )}
          </section>

          <section className="card panel section tune" aria-labelledby="tune-title">
            <div>
              <h2 className="panel-title" id="tune-title">
                <SlidersHorizontal size={20} /> Tune Your Recommendations
              </h2>
              <p className="muted" style={{ marginTop: 6 }}>
                Curio learns from what you rate highly, favourite and tag. These are the genres it has picked up from your library:
              </p>
              <div className="chip-row" style={{ marginTop: 12 }}>
                {(stats.data?.top_genres || []).slice(0, 8).map((g) => (
                  <Link key={g.name} className="chip" to={`/collections?q=${encodeURIComponent(g.name)}`}>
                    {g.name} <span className="muted">{g.count}</span>
                  </Link>
                ))}
                {stats.data && !stats.data.top_genres?.length && <span className="muted">No genres yet — add genres to your items.</span>}
              </div>
            </div>
            <label className="check tune-online">
              <span className="switch">
                <input type="checkbox" checked={online} onChange={(e) => setParam('online', e.target.checked ? '1' : '')} />
              </span>
              <span>
                Include online suggestions
                <small className="muted" style={{ display: 'block', fontWeight: 500 }}>
                  Popular titles from TMDB, Google Books and iTunes in your genres
                </small>
              </span>
            </label>
          </section>
        </>
      )}
    </>
  )
}
