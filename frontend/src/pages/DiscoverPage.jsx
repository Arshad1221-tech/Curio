import { ArrowRight, Bookmark, Compass, Globe, Heart, LayoutGrid, Library, Plus, Search, Sparkles, Users, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import HeroCarousel from '../components/HeroCarousel'
import MediaCard from '../components/MediaCard'
import { EmptyState, ErrorState, SkeletonCards } from '../components/States'
import TypeLabel from '../components/TypeLabel'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { items as itemsApi, metadata, recommendations, stats as statsApi } from '../services/api'
import { CATEGORIES, categoryOf, typeMeta } from '../utils/media'

const SEARCH_TYPES = { all: ['book', 'movie', 'tv', 'song'], books: ['book'], movies: ['movie'], tv: ['tv'], music: ['song', 'album'] }
const keyOf = (r) => `${r.media_type}:${r.source || r.origin}:${r.external_id || r.title}`

/** Fields for POST /items/new from a TMDB / Google Books / iTunes search result. */
function itemFromResult(result, status) {
  return {
    media_type: result.media_type,
    title: result.title,
    creator: result.creator || '',
    release_year: result.release_year || '',
    description: result.description || '',
    genres: (result.genres || []).join(', '),
    keywords: (result.keywords || []).join(', '),
    image_url: result.image_url || '',
    external_source: result.source,
    external_id: result.external_id,
    external_url: result.external_url || '',
    status,
  }
}

function Row({ title, icon: Icon, items, loading, onSave, saved, link, note }) {
  if (!loading && !items.length && !note) return null
  return (
    <section className="card panel section" aria-label={title}>
      <div className="panel-head">
        <h2 className="panel-title">
          <Icon size={20} /> {title}
        </h2>
        {link && (
          <Link to={link} className="link-more">
            View All <ArrowRight size={14} />
          </Link>
        )}
      </div>
      {loading ? (
        <SkeletonCards count={6} className="media-row" />
      ) : items.length ? (
        <div className="media-row">
          {items.map((rec) => (
            <MediaCard
              key={keyOf(rec)}
              item={rec}
              boxed={false}
              autoCover="search"
              badge={rec.match_percent ? `${rec.match_percent}% match` : null}
              posterAction={{ label: `Add ${rec.title} to wishlist`, onClick: () => onSave(rec), busy: saved[keyOf(rec)] === 'busy', done: saved[keyOf(rec)] === 'done' }}
            />
          ))}
        </div>
      ) : (
        <p className="muted">{note}</p>
      )}
    </section>
  )
}

export default function DiscoverPage() {
  const toast = useToast()
  const { refresh } = useLibrary()
  const [params, setParams] = useSearchParams()
  const q = (params.get('q') || '').trim()
  const category = categoryOf(params.get('category') || 'all')
  const [saved, setSaved] = useState({})
  const [query, setQuery] = useState(q)
  useEffect(() => setQuery(q), [q]) // searches can also arrive from the top bar

  const base = useAsync((signal) => recommendations.list({ limit: 48, signal }), [])
  const online = useAsync((signal) => recommendations.list({ online: true, limit: 48, signal }), [])
  const stats = useAsync((signal) => statsApi.get({ signal }), [])

  const search = useAsync(
    async (signal) => {
      const types = SEARCH_TYPES[category.key] || SEARCH_TYPES.all
      const settled = await Promise.allSettled(types.map((type) => metadata.search(type, q, { signal, limit: 12 })))
      return types.map((type, i) => ({
        type,
        results: settled[i].status === 'fulfilled' ? settled[i].value.results : [],
        error: settled[i].status === 'rejected' ? settled[i].reason : null,
      }))
    },
    [q, category.key],
    { enabled: q.length >= 2 },
  )

  function setParam(key, value) {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      if (value) next.set(key, value)
      else next.delete(key)
      return next
    })
  }

  async function saveRec(rec) {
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

  async function addResult(result, status) {
    const key = `${keyOf(result)}:${status}`
    setSaved((s) => ({ ...s, [key]: 'busy' }))
    try {
      await itemsApi.create(itemFromResult(result, status))
      setSaved((s) => ({ ...s, [key]: 'done', [`${keyOf(result)}:any`]: 'done' }))
      toast(status === 'wishlist' ? `“${result.title}” added to your wishlist` : `“${result.title}” added to your library`)
      refresh().catch(() => {})
    } catch (error) {
      setSaved((s) => ({ ...s, [key]: undefined }))
      toast(error.message, 'error')
    }
  }

  const inCategory = (rec) => category.types.includes(rec.media_type)
  const baseRecs = useMemo(() => (base.data?.recommendations || []).filter(inCategory), [base.data, category])
  const onlineRecs = useMemo(() => (online.data?.recommendations || []).filter((r) => r.origin === 'online' && inCategory(r)), [online.data, category])
  const topGenre = stats.data?.top_genres?.[0]?.name
  const genreRecs = useMemo(
    () => (topGenre ? [...baseRecs, ...onlineRecs].filter((r) => (r.genres || []).some((g) => g.toLowerCase() === topGenre.toLowerCase())) : []),
    [baseRecs, onlineRecs, topGenre],
  )
  const catalogue = baseRecs.filter((r) => r.origin === 'catalogue')
  const community = baseRecs.filter((r) => r.origin === 'community')
  const heroSlides = useMemo(
    () =>
      baseRecs.slice(0, 4).map((rec) => ({
        key: keyOf(rec),
        item: rec,
        autoCover: 'search',
        eyebrow: base.data?.cold_start ? 'Starter pick' : `${rec.match_percent}% match for you`,
        title: rec.title,
        subtitle: rec.reasons?.[0] || [rec.creator, rec.release_year].filter(Boolean).join(' · '),
        actions: (
          <>
            <button type="button" className="btn btn-primary" onClick={() => saveRec(rec)} disabled={saved[keyOf(rec)] === 'busy' || saved[keyOf(rec)] === 'done'}>
              {saved[keyOf(rec)] === 'done' ? <Bookmark size={16} /> : <Plus size={16} />} {saved[keyOf(rec)] === 'done' ? 'On your wishlist' : 'Add to Wishlist'}
            </button>
            {rec.external_url && (
              <a className="btn btn-outline" href={rec.external_url} target="_blank" rel="noreferrer">
                Details
              </a>
            )}
          </>
        ),
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [baseRecs, saved],
  )

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Discover</h1>
          <p className="page-sub">Explore new books, movies, and music to add to your collection.</p>
        </div>
        <form
          className="discover-search"
          role="search"
          onSubmit={(e) => {
            e.preventDefault()
            setParam('q', query.trim())
          }}
        >
          <div className="input-wrap">
            <Search className="input-icon" size={18} aria-hidden="true" />
            <input className="input" type="search" placeholder="Search TMDB, Google Books & iTunes…" aria-label="Search online" value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
          <button type="submit" className="btn btn-primary">
            Search
          </button>
        </form>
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

      {q.length >= 2 ? (
        <section className="card panel section" aria-labelledby="results-title">
          <div className="panel-head">
            <h2 className="panel-title" id="results-title">
              <Search size={20} /> Results for “{q}”
            </h2>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => {
                setQuery('')
                setParam('q', '')
              }}
            >
              <X size={15} /> Clear search
            </button>
          </div>
          {search.loading && !search.data ? (
            <SkeletonCards count={6} className="media-row" />
          ) : search.error ? (
            <ErrorState error={search.error} onRetry={search.reload} />
          ) : (
            search.data?.map((group) => (
              <div key={group.type} className="result-group">
                <h3 className="result-group-title">
                  <TypeLabel type={group.type}>{typeMeta(group.type).plural}</TypeLabel>
                </h3>
                {group.error ? (
                  <p className="muted">{group.error.message}</p>
                ) : group.results.length === 0 ? (
                  <p className="muted">No {typeMeta(group.type).plural.toLowerCase()} found.</p>
                ) : (
                  <div className="media-row">
                    {group.results.map((result) => {
                      const key = keyOf(result)
                      const done = saved[`${key}:any`] === 'done'
                      return (
                        <MediaCard
                          key={key}
                          item={result}
                          boxed={false}
                          meta={<span>{[result.creator, result.release_year].filter(Boolean).join(' · ') || typeMeta(result.media_type).label}</span>}
                          posterAction={{ label: `Add ${result.title} to your library`, onClick: () => addResult(result, 'completed'), busy: saved[`${key}:completed`] === 'busy', done }}
                          menu={[
                            { label: 'Add to library', icon: Library, onClick: () => addResult(result, 'completed') },
                            { label: 'Add to wishlist', icon: Bookmark, onClick: () => addResult(result, 'wishlist') },
                            result.external_url && { label: 'View details online', icon: Globe, onClick: () => window.open(result.external_url, '_blank', 'noopener') },
                          ]}
                        />
                      )
                    })}
                  </div>
                )}
              </div>
            ))
          )}
        </section>
      ) : null}

      {base.error ? (
        <div className="card panel">
          <ErrorState error={base.error} onRetry={base.reload} />
        </div>
      ) : (
        <>
          {(base.loading || heroSlides.length > 0) && (
            <div className="section">{base.loading && !base.data ? <div className="skeleton" style={{ height: 230, borderRadius: 18 }} /> : <HeroCarousel slides={heroSlides} label="Top picks for you" />}</div>
          )}
          <Row
            title="Popular in your genres"
            icon={Heart}
            items={onlineRecs}
            loading={online.loading && !online.data}
            onSave={saveRec}
            saved={saved}
            note={online.data?.online_errors?.length ? `Online suggestions are unavailable right now: ${online.data.online_errors.join(' ')}` : online.data && !online.data.online_used ? 'Add and rate a few items so Curio can search popular titles in your favourite genres.' : null}
          />
          {topGenre && <Row title={`Because you collect ${topGenre}`} icon={Sparkles} items={genreRecs} loading={base.loading && !base.data} onSave={saveRec} saved={saved} link="/recommendations" />}
          <Row title="From the Curio catalogue" icon={Compass} items={catalogue} loading={base.loading && !base.data} onSave={saveRec} saved={saved} link="/recommendations" />
          <Row title="Shared by the community" icon={Users} items={community} loading={false} onSave={saveRec} saved={saved} />
          {!base.loading && baseRecs.length === 0 && onlineRecs.length === 0 && (
            <div className="card panel">
              <EmptyState icon={Compass} title="Nothing to discover in this category yet">
                Try another category or search above.
              </EmptyState>
            </div>
          )}
        </>
      )}
    </>
  )
}
