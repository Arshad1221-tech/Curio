import { useState } from 'react'

/**
 * Collection-overview donut (as in the dashboard design). Segments have a
 * small gap, each is focusable with a readable label, and the legend beside
 * it carries every number, so colour is never the only channel.
 */
export default function Donut({ segments, total, size = 168, stroke = 22, label = 'Items' }) {
  const [active, setActive] = useState(null)
  const radius = (size - stroke) / 2
  const circumference = 2 * Math.PI * radius
  const visible = segments.filter((s) => s.value > 0)
  const gap = visible.length > 1 ? 3 : 0
  let offset = 0
  const shown = active != null ? visible[active] : null

  return (
    <div style={{ position: 'relative', width: size, height: size, flexShrink: 0 }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${total} ${label.toLowerCase()} in total`}>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="var(--surface-3)" strokeWidth={stroke} />
        {visible.map((segment, index) => {
          const length = (segment.value / total) * circumference
          const dash = Math.max(length - gap, 0.5)
          const element = (
            <circle
              key={segment.key}
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke={segment.color}
              strokeWidth={active === index ? stroke + 4 : stroke}
              strokeDasharray={`${dash} ${circumference - dash}`}
              strokeDashoffset={-offset}
              transform={`rotate(-90 ${size / 2} ${size / 2})`}
              style={{ transition: 'stroke-width 150ms', cursor: 'pointer', outline: 'none' }}
              tabIndex={0}
              aria-label={`${segment.label}: ${segment.value}`}
              onMouseEnter={() => setActive(index)}
              onMouseLeave={() => setActive(null)}
              onFocus={() => setActive(index)}
              onBlur={() => setActive(null)}
            />
          )
          offset += length
          return element
        })}
      </svg>
      <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', pointerEvents: 'none', textAlign: 'center' }}>
        <strong style={{ fontSize: shown ? 24 : 30, fontWeight: 800, lineHeight: 1 }}>{shown ? shown.value : total}</strong>
        <span style={{ fontSize: 13, color: 'var(--muted)', marginTop: 4 }}>{shown ? shown.label : label}</span>
      </div>
    </div>
  )
}
