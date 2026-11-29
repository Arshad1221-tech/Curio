import { useId } from 'react'

/** Curio mark: a tangerine "C" cradling an open book (recreated from the design references). */
export function LogoMark({ size = 40 }) {
  const id = useId()
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id={`${id}-c`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#ffb766" />
          <stop offset="0.55" stopColor="#f68e29" />
          <stop offset="1" stopColor="#e0650c" />
        </linearGradient>
        <linearGradient id={`${id}-p`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#ffffff" />
          <stop offset="1" stopColor="#ffe3c2" />
        </linearGradient>
      </defs>
      <path d="M37.6 13.2A17 17 0 1 0 37.6 34.8" fill="none" stroke={`url(#${id}-c)`} strokeWidth="6.2" strokeLinecap="round" />
      <path d="M17.6 23.2c3.6-1.5 6.9-1 9.5 1.4v10.5c-2.6-2.2-5.9-2.8-9.5-1.5z" fill={`url(#${id}-p)`} />
      <path d="M36.6 23.2c-3.6-1.5-6.9-1-9.5 1.4v10.5c2.6-2.2 5.9-2.8 9.5-1.5z" fill="#ffd2a1" />
      <path d="M16 34.4c3.9-1.3 7.6-.8 11.1 1.8 3.5-2.6 7.2-3.1 11.1-1.8" fill="none" stroke={`url(#${id}-c)`} strokeWidth="2.4" strokeLinecap="round" />
    </svg>
  )
}

export default function Logo({ size = 40, tagline = false, wordSize = 28 }) {
  return (
    <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 4 }}>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        <LogoMark size={size} />
        <span style={{ fontWeight: 800, fontSize: wordSize, letterSpacing: '-0.03em', color: 'var(--text)' }}>Curio</span>
      </span>
      {tagline && <span className="brand-tagline">COLLECT · DISCOVER · ORGANIZE</span>}
    </span>
  )
}
