import { MoreVertical } from 'lucide-react'
import { useCallback, useRef, useState } from 'react'
import { useDismiss } from '../hooks/useDismiss'
import { cx } from '../utils/format'

/**
 * "⋮" action menu.
 * items: [{label, icon, onClick, danger, separatorBefore}]
 */
export default function Menu({ items, label = 'More actions', up = false, buttonClassName = 'icon-btn icon-btn-sm', icon: Icon = MoreVertical }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  const close = useCallback(() => setOpen(false), [])
  useDismiss(ref, close, open)

  return (
    <div className="menu" ref={ref}>
      <button
        type="button"
        className={buttonClassName}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        onClick={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setOpen((o) => !o)
        }}
      >
        <Icon size={18} />
      </button>
      {open && (
        <div className={cx('menu-list', up && 'up')} role="menu">
          {items.filter(Boolean).map((item, index) => (
            <div key={item.label}>
              {item.separatorBefore && index > 0 && <div className="menu-sep" />}
              <button
                type="button"
                role="menuitem"
                className={cx('menu-item', item.danger && 'danger')}
                onClick={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  setOpen(false)
                  item.onClick()
                }}
              >
                {item.icon && <item.icon size={16} aria-hidden="true" />}
                {item.label}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
