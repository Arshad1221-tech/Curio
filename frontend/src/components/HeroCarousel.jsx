import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useAutoCover } from '../hooks/useAutoCover'
import { cx } from '../utils/format'
import Poster from './Poster'

/**
 * Feature banner from the Discover / Recommendations designs.
 * slides: [{key, item, eyebrow, title, highlight, subtitle, actions}]
 */
export default function HeroCarousel({ slides, label = 'Featured', interval = 8000 }) {
  const [index, setIndex] = useState(0)
  const [paused, setPaused] = useState(false)
  const count = slides.length
  const go = useCallback((next) => setIndex((next + count) % count), [count])
  const reduced = useRef(typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)

  useEffect(() => {
    if (index >= count) setIndex(0)
  }, [count, index])

  useEffect(() => {
    if (paused || count < 2 || reduced.current) return undefined
    const timer = setInterval(() => setIndex((i) => (i + 1) % count), interval)
    return () => clearInterval(timer)
  }, [paused, count, interval])

  if (!count) return null
  const slide = slides[Math.min(index, count - 1)]
  return <Slide slide={slide} slides={slides} index={index} count={count} go={go} label={label} setPaused={setPaused} />
}

function Slide({ slide, slides, index, count, go, label, setPaused }) {
  const cover = useAutoCover(slide.item, slide.autoCover)
  const item = cover && cover !== slide.item.image_url ? { ...slide.item, image_url: cover } : slide.item

  return (
    <section
      className="hero-carousel card"
      aria-roledescription="carousel"
      aria-label={label}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft') go(index - 1)
        if (e.key === 'ArrowRight') go(index + 1)
      }}
    >
      {item.image_url && <div className="hero-backdrop" style={{ backgroundImage: `url("${item.image_url}")` }} aria-hidden="true" />}
      <div className="hero-shade" aria-hidden="true" />
      <div className="hero-inner" key={slide.key} aria-live="polite">
        <div className="hero-text">
          {slide.eyebrow && <span className="hero-eyebrow">{slide.eyebrow}</span>}
          <h2 className="hero-title">
            {slide.title} {slide.highlight && <span className="accent">{slide.highlight}</span>}
          </h2>
          {slide.subtitle && <p className="hero-sub">{slide.subtitle}</p>}
          {slide.actions && <div className="hero-actions">{slide.actions}</div>}
        </div>
        <div className="hero-poster">
          <Poster item={item} natural />
        </div>
      </div>
      {count > 1 && (
        <>
          <button type="button" className="hero-arrow prev" onClick={() => go(index - 1)} aria-label="Previous slide">
            <ChevronLeft size={20} />
          </button>
          <button type="button" className="hero-arrow next" onClick={() => go(index + 1)} aria-label="Next slide">
            <ChevronRight size={20} />
          </button>
          <div className="hero-dots" role="tablist" aria-label="Choose slide">
            {slides.map((s, i) => (
              <button
                key={s.key}
                type="button"
                role="tab"
                aria-selected={i === index}
                aria-label={`Slide ${i + 1} of ${count}`}
                className={cx('hero-dot', i === index && 'is-active')}
                onClick={() => go(i)}
              />
            ))}
          </div>
        </>
      )}
    </section>
  )
}
