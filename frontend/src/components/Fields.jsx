import { Eye, EyeOff } from 'lucide-react'
import { forwardRef, useId, useState } from 'react'
import { cx } from '../utils/format'

/** Label + control + hint/error, wired up with aria attributes. */
export function Field({ label, error, hint, children, className }) {
  const id = useId()
  const describedBy = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ') || undefined
  return (
    <div className={cx('field', className)}>
      {label && (
        <label className="field-label" htmlFor={id}>
          {label}
        </label>
      )}
      {children({ id, 'aria-invalid': error ? 'true' : undefined, 'aria-describedby': describedBy })}
      {hint && !error && (
        <span className="field-hint" id={`${id}-hint`}>
          {hint}
        </span>
      )}
      {error && (
        <span className="field-error" id={`${id}-error`}>
          {error}
        </span>
      )}
    </div>
  )
}

/** Text input with an optional leading icon. */
export const IconInput = forwardRef(function IconInput({ icon: Icon, className, ...props }, ref) {
  return (
    <div className="input-wrap">
      {Icon && <Icon className="input-icon" size={18} aria-hidden="true" />}
      <input ref={ref} className={cx('input', className)} {...props} />
    </div>
  )
})

/** Password input with a show/hide (eye) button. */
export function PasswordInput({ icon: Icon, ...props }) {
  const [visible, setVisible] = useState(false)
  return (
    <div className="input-wrap has-action">
      {Icon && <Icon className="input-icon" size={18} aria-hidden="true" />}
      <input className="input" type={visible ? 'text' : 'password'} style={Icon ? undefined : { paddingLeft: 14 }} {...props} />
      <button
        type="button"
        className="input-action"
        onClick={() => setVisible((v) => !v)}
        aria-label={visible ? 'Hide password' : 'Show password'}
        aria-pressed={visible}
        title={visible ? 'Hide password' : 'Show password'}
      >
        {visible ? <EyeOff size={18} /> : <Eye size={18} />}
      </button>
    </div>
  )
}
