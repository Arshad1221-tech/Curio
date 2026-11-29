import { Link } from 'react-router-dom'
import { useTheme } from '../contexts/ThemeContext'
import { cx } from '../utils/format'
import { ART } from '../utils/art'

export default function StatCard({ icon: Icon, label, value, unit, delta, art, to, highlight = false, loading = false }) {
  const { theme } = useTheme()
  const Tag = to ? Link : 'div'
  return (
    <Tag to={to} className={cx('card stat-card', highlight && 'highlight')}>
      <span className="stat-icon" aria-hidden="true">
        <Icon size={22} />
      </span>
      <span style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0, position: 'relative', zIndex: 1 }}>
        <span className="stat-label">{label}</span>
        {loading ? (
          <span className="skeleton" style={{ width: 54, height: 26 }} />
        ) : (
          <span className="stat-value">
            {value}
            {unit && <small>{unit}</small>}
          </span>
        )}
        {delta && <span className="stat-delta">{delta}</span>}
      </span>
      {art && <img className="stat-art" src={ART[art][theme]} alt="" loading="lazy" />}
    </Tag>
  )
}
