import { AlertTriangle, RotateCw } from 'lucide-react'

export function EmptyState({ icon: Icon, title, children, action }) {
  return (
    <div className="empty">
      {Icon && (
        <div className="empty-icon">
          <Icon size={28} aria-hidden="true" />
        </div>
      )}
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action && <div style={{ marginTop: 8 }}>{action}</div>}
    </div>
  )
}

export function ErrorState({ error, onRetry, title = "Couldn't load this" }) {
  return (
    <div className="empty" role="alert">
      <div className="empty-icon" style={{ background: 'var(--danger-soft)', color: 'var(--danger)' }}>
        <AlertTriangle size={28} aria-hidden="true" />
      </div>
      <h3>{title}</h3>
      <p>{error?.message || 'Something went wrong.'}</p>
      {onRetry && (
        <button type="button" className="btn btn-ghost" onClick={onRetry} style={{ marginTop: 8 }}>
          <RotateCw size={16} /> Try again
        </button>
      )}
    </div>
  )
}

export function SkeletonCards({ count = 6, square = false, className = 'media-grid' }) {
  return (
    <div className={className} aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div className="skeleton" style={{ aspectRatio: square ? '1 / 1' : '3 / 4' }} />
          <div className="skeleton" style={{ height: 12, width: '80%' }} />
          <div className="skeleton" style={{ height: 10, width: '50%' }} />
        </div>
      ))}
    </div>
  )
}

export function SkeletonLines({ lines = 3 }) {
  return (
    <div style={{ display: 'grid', gap: 10 }} aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className="skeleton" style={{ height: 14, width: `${90 - i * 15}%` }} />
      ))}
    </div>
  )
}

export function PageLoader() {
  return (
    <div style={{ display: 'grid', placeItems: 'center', minHeight: '50vh', color: 'var(--accent-text)' }} aria-label="Loading">
      <span className="spinner" style={{ width: 28, height: 28, borderWidth: 3 }} />
    </div>
  )
}
