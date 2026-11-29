import { Star } from 'lucide-react'

export function Stars({ rating, size = 14 }) {
  if (!rating) return null
  return (
    <span className="stars" role="img" aria-label={`Rated ${rating} out of 5`}>
      {[1, 2, 3, 4, 5].map((n) => (
        <Star key={n} size={size} fill={n <= rating ? 'currentColor' : 'none'} className={n <= rating ? '' : 'is-empty'} aria-hidden="true" />
      ))}
    </span>
  )
}

/** Interactive 1–5 star input; clicking the current rating clears it. */
export function StarInput({ value, onChange, size = 24, disabled = false, label = 'Your rating' }) {
  const current = Number(value) || 0
  return (
    <div className="star-input" role="radiogroup" aria-label={label}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          type="button"
          role="radio"
          aria-checked={current === n}
          aria-label={`${n} star${n > 1 ? 's' : ''}`}
          className={n <= current ? 'is-on' : ''}
          disabled={disabled}
          onClick={() => onChange(current === n ? '' : n)}
        >
          <Star size={size} fill={n <= current ? 'currentColor' : 'none'} />
        </button>
      ))}
    </div>
  )
}
