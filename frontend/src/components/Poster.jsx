import { memo, useEffect, useState } from 'react'
import { useAutoCover } from '../hooks/useAutoCover'
import { cx } from '../utils/format'
import { isSquare, typeMeta } from '../utils/media'

/**
 * Cover art with a styled fallback. Images load lazily, fade in, and fall back
 * to a gradient tile with the title when missing or broken. With `autoCover`
 * a missing cover is looked up through the backend.
 *
 * `natural` keeps the artwork's own shape (square for music); otherwise every
 * poster uses the same frame so grids line up, and square album art is shown
 * whole over a soft blurred fill instead of being cropped.
 */
function Poster({ item, autoCover = null, onCoverFound, className, children, natural = false }) {
  const url = useAutoCover(item, autoCover, onCoverFound)
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  const Icon = typeMeta(item.media_type).icon
  const square = isSquare(item.media_type)
  const contained = square && !natural

  useEffect(() => {
    setLoaded(false)
    setFailed(false)
  }, [url])

  return (
    <div className={cx('poster', natural && square && 'square', contained && 'contained', className)} data-type={item.media_type}>
      {(!url || failed || !loaded) && (
        <div className="poster-fallback" aria-hidden="true">
          <Icon size={26} />
          {!loaded && url && !failed ? null : <span>{item.title}</span>}
        </div>
      )}
      {url && !failed && contained && loaded && <div className="poster-blur" style={{ backgroundImage: `url("${url}")` }} aria-hidden="true" />}
      {url && !failed && (
        <img
          src={url}
          alt=""
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          className={loaded ? 'is-loaded' : ''}
          onLoad={() => setLoaded(true)}
          onError={() => setFailed(true)}
        />
      )}
      {children}
    </div>
  )
}

export default memo(Poster)
