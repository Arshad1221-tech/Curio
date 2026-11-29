import { ArrowRight, BookOpen, Bookmark, CheckCircle2, Clapperboard, Clock, History, Layers, Music, Pencil, PlayCircle, Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import Donut from '../components/Donut'
import MediaCard from '../components/MediaCard'
import StatCard from '../components/StatCard'
import { EmptyState, ErrorState, SkeletonCards, SkeletonLines } from '../components/States'
import TypeLabel from '../components/TypeLabel'
import { useAuth } from '../contexts/AuthContext'
import { useLibrary } from '../contexts/LibraryContext'
import { useTheme } from '../contexts/ThemeContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { recommendations, stats as statsApi } from '../services/api'
import { ART } from '../utils/art'
import { firstName, timeAgo } from '../utils/format'

const GROUPS = [
  { key: 'books', label: 'Books', types: ['book'], color: '#f68e29' },
  { key: 'screen', label: 'Movies & TV', types: ['movie', 'tv'], color: '#ff6b3d' },
  { key: 'music', label: 'Music', types: ['song', 'album'], color: '#ffc15e' },
  { key: 'other', label: 'Other', types: ['other'], color: '#94a3b8' },
]

function useActivity(items) {
  return useMemo(() => {
    const events = []
    items.forEach((item) => {
      events.push({ key: `a-${item.id}`, item, at: item.created_at, kind: 'added' })
      if (item.updated_at && new Date(item.updated_at) - new Date(item.created_at) > 60_000) {
        events.push({ key: `u-${item.id}`, item, at: item.updated_at, kind: 'updated' })
      }
    })
    return events.sort((a, b) => new Date(b.at) - new Date(a.at)).slice(0, 5)
  }, [items])
}

function ActivityRow({ event }) {
  const { item, kind } = event
  let Icon = History
  let text = `Added “${item.title}” to your library`
  if (kind === 'updated') {
    Icon = Pencil
    text = `Updated “${item.title}”`
  } else if (item.status === 'wishlist') {
    Icon = Bookmark
    text = `Added “${item.title}” to Wishlist`
  } else if (item.status === 'completed') {
    Icon = CheckCircle2
    text = `Added “${item.title}” as completed`
  } else if (item.status === 'in_progress') {
    Icon = Clock
    text = `Started “${item.title}”`
  }
  return (
    <li className="activity-row">
      <span className="activity-icon" aria-hidden="true">
        <Icon size={18} />
      </span>
      <span style={{ minWidth: 0 }}>
        <Link to={`/items/${item.id}`} className="activity-text">
          {text}
        </Link>
        <span className="activity-time">{timeAgo(event.at)}</span>
      </span>
    </li>
  )
}

export default function DashboardPage() {
  const { user } = useAuth()
  const { theme } = useTheme()
  const toast = useToast()
  const { items, status: libraryStatus, patchItem, refresh } = useLibrary()
  const stats = useAsync((signal) => statsApi.get({ signal }), [])
  const recs = useAsync((signal) => recommendations.list({ limit: 6, signal }), [])
  const [saved, setSaved] = useState({})
  const activity = useActivity(items)

  const counts = stats.data?.type_counts || {}
  const groupCounts = GROUPS.map((g) => ({ ...g, value: g.types.reduce((sum, t) => sum + (counts[t] || 0), 0) }))
  const total = stats.data?.total_items ?? 0
  const inProgress = useMemo(
    () => items.filter((i) => i.status === 'in_progress').sort((a, b) => new Date(b.updated_at) - new Date(a.updated_at)).slice(0, 3),
    [items],
  )

  async function save(rec, key) {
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

  return (
    <>
      <section className="dash-hero">
        <div className="dash-hero-text">
          <p className="eyebrow">Dashboard</p>
          <h1 className="page-title">
            Welcome back, <span className="accent">{firstName(user) || 'friend'}!</span> <span aria-hidden="true">👋</span>
          </h1>
          <p className="page-sub">Track your collections, discover new favorites, and keep your interests organized.</p>
        </div>
        <img className="dash-hero-art" src={ART.hero[theme]} alt="" />
      </section>

      <div className="stat-grid">
        <StatCard icon={BookOpen} label="Books" value={groupCounts[0].value} art="books" to="/collections?category=books" loading={stats.loading && !stats.data} />
        <StatCard icon={Clapperboard} label="Movies & TV" value={groupCounts[1].value} art="reel" to="/collections?category=movies" loading={stats.loading && !stats.data} />
        <StatCard icon={Music} label="Music" value={groupCounts[2].value} art="headphones" to="/collections?category=music" loading={stats.loading && !stats.data} />
        <StatCard
          icon={Layers}
          label="Total Collection"
          value={total}
          unit="items"
          highlight
          to="/collections"
          delta={stats.data?.added_last_30_days ? `↑ +${stats.data.added_last_30_days} in the last 30 days` : null}
          loading={stats.loading && !stats.data}
        />
      </div>

      <div className="dash-grid">
        <section className="card panel" aria-labelledby="continue-title">
          <div className="panel-head">
            <h2 className="panel-title" id="continue-title">
              <PlayCircle size={20} /> Continue Where You Left Off
            </h2>
            <Link to="/collections?status=in_progress" className="link-more">
              View All <ArrowRight size={14} />
            </Link>
          </div>
          {libraryStatus === 'loading' ? (
            <SkeletonCards count={3} className="media-grid three" />
          ) : inProgress.length ? (
            <div className="media-grid three">
              {inProgress.map((item) => (
                <MediaCard
                  key={item.id}
                  item={item}
                  to={`/items/${item.id}`}
                  boxed={false}
                  autoCover="item"
                  onCoverFound={(url) => patchItem(item.id, { image_url: url })}
                  meta={
                    <>
                      <TypeLabel type={item.media_type} /> <span className="pill" style={{ marginLeft: 'auto' }}>In progress</span>
                    </>
                  }
                />
              ))}
            </div>
          ) : (
            <EmptyState icon={PlayCircle} title="Nothing in progress">
              Set an item’s status to “In progress” and it will show up here.
            </EmptyState>
          )}
        </section>

        <section className="card panel" aria-labelledby="overview-title">
          <div className="panel-head">
            <h2 className="panel-title" id="overview-title">
              <Layers size={20} /> Collection Overview
            </h2>
          </div>
          {stats.error ? (
            <ErrorState error={stats.error} onRetry={stats.reload} />
          ) : stats.loading && !stats.data ? (
            <SkeletonLines lines={4} />
          ) : total === 0 ? (
            <EmptyState icon={Layers} title="Your library is empty">
              Add your first book, film or album to see your collection take shape.
            </EmptyState>
          ) : (
            <div className="overview">
              <Donut segments={groupCounts.filter((g) => g.value > 0).map((g) => ({ ...g }))} total={total} />
              <ul className="legend">
                {groupCounts
                  .filter((g) => g.value > 0 || g.key !== 'other')
                  .map((g) => (
                    <li key={g.key}>
                      <span className="legend-dot" style={{ background: g.color }} aria-hidden="true" />
                      <span className="legend-label">{g.label}</span>
                      <span className="legend-value">
                        {g.value} ({total ? Math.round((g.value / total) * 100) : 0}%)
                      </span>
                    </li>
                  ))}
              </ul>
            </div>
          )}
        </section>

        <section className="card panel" aria-labelledby="recs-title">
          <div className="panel-head">
            <h2 className="panel-title" id="recs-title">
              <Sparkles size={20} /> Recommended for You
            </h2>
            <Link to="/recommendations" className="link-more">
              View All <ArrowRight size={14} />
            </Link>
          </div>
          {recs.error ? (
            <ErrorState error={recs.error} onRetry={recs.reload} />
          ) : recs.loading && !recs.data ? (
            <SkeletonCards count={3} className="media-grid three" />
          ) : recs.data?.recommendations.length ? (
            <div className="media-grid three">
              {recs.data.recommendations.slice(0, 3).map((rec) => {
                const key = `${rec.media_type}:${rec.title}`
                return (
                  <MediaCard
                    key={key}
                    item={rec}
                    boxed={false}
                    autoCover="search"
                    posterAction={{ label: `Add ${rec.title} to wishlist`, onClick: () => save(rec, key), busy: saved[key] === 'busy', done: saved[key] === 'done' }}
                  />
                )
              })}
            </div>
          ) : (
            <EmptyState icon={Sparkles} title="No suggestions yet">
              Add and rate a few items to get personalised recommendations.
            </EmptyState>
          )}
        </section>

        <section className="card panel" aria-labelledby="activity-title">
          <div className="panel-head">
            <h2 className="panel-title" id="activity-title">
              <History size={20} /> Recent Activity
            </h2>
            <Link to="/collections" className="link-more">
              View All <ArrowRight size={14} />
            </Link>
          </div>
          {libraryStatus === 'loading' ? (
            <SkeletonLines lines={4} />
          ) : activity.length ? (
            <ul className="activity">
              {activity.map((event) => (
                <ActivityRow key={event.key} event={event} />
              ))}
            </ul>
          ) : (
            <EmptyState icon={History} title="No activity yet">
              Things you add and update will appear here.
            </EmptyState>
          )}
        </section>
      </div>
    </>
  )
}
