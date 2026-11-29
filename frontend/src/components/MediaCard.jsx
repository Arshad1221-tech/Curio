import { Check, Heart, Plus } from 'lucide-react'
import { memo } from 'react'
import { Link } from 'react-router-dom'
import { cx } from '../utils/format'
import Menu from './Menu'
import Poster from './Poster'
import TypeLabel from './TypeLabel'

/**
 * Poster card used across the app.
 * - `to`: link target (item detail)
 * - `posterAction`: round "+" button on the poster ({label, onClick, busy, done})
 * - `favourite`: heart toggle ({active, onToggle})
 * - `select`: selection checkbox ({checked, onChange})
 * - `menu`: "⋮" actions
 */
function MediaCard({ item, to, autoCover, onCoverFound, menu, posterAction, favourite, select, badge, meta, boxed = true }) {
  const poster = (
    <Poster item={item} autoCover={autoCover} onCoverFound={onCoverFound}>
      {badge && !select && <span className="poster-badge">{badge}</span>}
    </Poster>
  )
  return (
    <article className={cx('media-card', boxed && 'is-boxed')}>
      <div style={{ position: 'relative' }}>
        {to ? (
          <Link to={to} className="media-card-link" tabIndex={-1} aria-hidden="true">
            {poster}
          </Link>
        ) : (
          poster
        )}
        {select && (
          <label className="poster-select">
            <input type="checkbox" checked={select.checked} onChange={select.onChange} aria-label={`Select ${item.title}`} />
          </label>
        )}
        {favourite && (
          <button
            type="button"
            className={cx('poster-fav', favourite.active && 'is-active')}
            onClick={favourite.onToggle}
            aria-pressed={favourite.active}
            aria-label={favourite.active ? `Remove ${item.title} from favourites` : `Add ${item.title} to favourites`}
          >
            <Heart size={15} fill={favourite.active ? 'currentColor' : 'none'} />
          </button>
        )}
        {posterAction && (
          <button
            type="button"
            className={cx('poster-action', posterAction.done && 'is-done')}
            onClick={posterAction.onClick}
            disabled={posterAction.busy || posterAction.done}
            aria-label={posterAction.done ? `${item.title} added` : posterAction.label}
            title={posterAction.done ? 'Added' : posterAction.label}
          >
            {posterAction.busy ? <span className="spinner" /> : posterAction.done ? <Check size={16} /> : <Plus size={18} />}
          </button>
        )}
      </div>
      <div className="media-card-body">
        <div style={{ minWidth: 0 }}>
          {to ? (
            <Link to={to} className="media-card-title" style={{ color: 'inherit', textDecoration: 'none' }}>
              {item.title}
            </Link>
          ) : (
            <h3 className="media-card-title">{item.title}</h3>
          )}
          <div className="media-card-meta">{meta ?? <TypeLabel type={item.media_type} />}</div>
        </div>
        {menu && <Menu items={menu} label={`Actions for ${item.title}`} />}
      </div>
    </article>
  )
}

export default memo(MediaCard)
