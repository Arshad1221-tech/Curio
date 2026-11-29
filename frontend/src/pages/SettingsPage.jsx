import { CheckCircle2, Download, KeyRound, Moon, Palette, Plug, ShieldAlert, Sun, XCircle } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Field, PasswordInput } from '../components/Fields'
import { ErrorState, SkeletonLines } from '../components/States'
import { useAuth } from '../contexts/AuthContext'
import { useTheme } from '../contexts/ThemeContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { metadata, profile } from '../services/api'
import { cx } from '../utils/format'

function PasswordForm() {
  const toast = useToast()
  const [values, setValues] = useState({ current_password: '', new_password: '', confirm_password: '' })
  const [errors, setErrors] = useState({})
  const [busy, setBusy] = useState(false)
  const set = (name) => (e) => setValues((v) => ({ ...v, [name]: e.target.value }))

  async function submit(event) {
    event.preventDefault()
    const problems = {}
    if (!values.current_password) problems.current_password = 'Enter your current password'
    if (values.new_password.length < 8) problems.new_password = 'Use at least 8 characters'
    else if (!/[A-Za-z]/.test(values.new_password) || !/\d/.test(values.new_password)) problems.new_password = 'Include at least one letter and one number'
    if (values.confirm_password !== values.new_password) problems.confirm_password = 'Passwords do not match'
    setErrors(problems)
    if (Object.keys(problems).length) return
    setBusy(true)
    try {
      await profile.changePassword(values)
      setValues({ current_password: '', new_password: '', confirm_password: '' })
      toast('Password changed. Any other signed-in devices have been logged out.')
    } catch (error) {
      setErrors({ ...error.fields, form: Object.keys(error.fields || {}).length ? '' : error.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="settings-form" noValidate>
      {errors.form && <div className="alert alert-error">{errors.form}</div>}
      <Field label="Current password" error={errors.current_password}>
        {(props) => <PasswordInput {...props} autoComplete="current-password" value={values.current_password} onChange={set('current_password')} />}
      </Field>
      <div className="form-row">
        <Field label="New password" error={errors.new_password} hint="At least 8 characters, with a letter and a number">
          {(props) => <PasswordInput {...props} autoComplete="new-password" value={values.new_password} onChange={set('new_password')} />}
        </Field>
        <Field label="Confirm new password" error={errors.confirm_password}>
          {(props) => <PasswordInput {...props} autoComplete="new-password" value={values.confirm_password} onChange={set('confirm_password')} />}
        </Field>
      </div>
      <div>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy && <span className="spinner" />} Update password
        </button>
      </div>
    </form>
  )
}

function DeleteAccount() {
  const { setUser } = useAuth()
  const navigate = useNavigate()
  const toast = useToast()
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event) {
    event.preventDefault()
    if (!password) {
      setError('Enter your password to confirm')
      return
    }
    if (!window.confirm('Delete your Curio account and all of its data permanently?')) return
    setBusy(true)
    try {
      await profile.deleteAccount(password)
      setUser(null)
      toast('Your account has been deleted', 'info')
      navigate('/login', { replace: true })
    } catch (err) {
      setError(err.fields?.delete_password || err.message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="settings-form" noValidate>
      <p className="muted">This permanently removes your account, items, tags, collections and share links. It can’t be undone.</p>
      <div className="form-row" style={{ alignItems: 'end' }}>
        <Field label="Confirm with your password" error={error}>
          {(props) => <PasswordInput {...props} autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        <div>
          <button type="submit" className="btn btn-danger" disabled={busy}>
            {busy && <span className="spinner" />} Delete account
          </button>
        </div>
      </div>
    </form>
  )
}

export default function SettingsPage() {
  const { theme, setTheme } = useTheme()
  const sources = useAsync(() => metadata.sources(), [])

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Settings</h1>
          <p className="page-sub">Appearance, security, integrations and your data.</p>
        </div>
      </div>

      <div className="settings-grid">
        <section className="card panel" aria-labelledby="appearance-title">
          <h2 className="panel-title" id="appearance-title">
            <Palette size={20} /> Appearance
          </h2>
          <div className="theme-options" role="radiogroup" aria-label="Theme">
            {[
              { key: 'dark', label: 'Dark', note: 'Deep navy', icon: Moon },
              { key: 'light', label: 'Light', note: 'Warm sand', icon: Sun },
            ].map((option) => (
              <button
                key={option.key}
                type="button"
                role="radio"
                aria-checked={theme === option.key}
                className={cx('theme-option', theme === option.key && 'is-active')}
                data-preview={option.key}
                onClick={() => setTheme(option.key)}
              >
                <span className="theme-preview" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </span>
                <span className="theme-option-label">
                  <option.icon size={16} /> {option.label} <small>· {option.note}</small>
                </span>
              </button>
            ))}
          </div>
          <p className="muted" style={{ marginTop: 12, fontSize: 13 }}>
            Your choice is saved in this browser.
          </p>
        </section>

        <section className="card panel" aria-labelledby="sources-title">
          <h2 className="panel-title" id="sources-title">
            <Plug size={20} /> Metadata sources
          </h2>
          {sources.error ? (
            <ErrorState error={sources.error} onRetry={sources.reload} />
          ) : sources.loading && !sources.data ? (
            <SkeletonLines lines={3} />
          ) : (
            <ul className="source-list">
              {sources.data.map((source) => (
                <li key={source.key}>
                  {source.enabled ? <CheckCircle2 size={18} className="ok" /> : <XCircle size={18} className="off" />}
                  <span>
                    <strong>{source.name}</strong>
                    <small>{source.note}</small>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="muted" style={{ marginTop: 12, fontSize: 13 }}>
            API keys are configured on the server (backend <code>.env</code>), never in the browser.
          </p>
        </section>

        <section className="card panel span-2" aria-labelledby="security-title">
          <h2 className="panel-title" id="security-title">
            <KeyRound size={20} /> Password
          </h2>
          <PasswordForm />
        </section>

        <section className="card panel" aria-labelledby="data-title">
          <h2 className="panel-title" id="data-title">
            <Download size={20} /> Your data
          </h2>
          <p className="muted" style={{ margin: '6px 0 14px' }}>
            Download your whole library — titles, ratings, tags and notes — as a PDF.
          </p>
          <a className="btn btn-outline" href={profile.libraryPdfUrl()} target="_blank" rel="noreferrer">
            <Download size={16} /> Export library (PDF)
          </a>
        </section>

        <section className="card panel danger-zone" aria-labelledby="danger-title">
          <h2 className="panel-title" id="danger-title">
            <ShieldAlert size={20} /> Delete account
          </h2>
          <DeleteAccount />
        </section>
      </div>
    </>
  )
}
