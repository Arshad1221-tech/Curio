import { ArrowRight, AtSign, Lock, Mail, User } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Field, IconInput, PasswordInput } from '../components/Fields'
import { LogoMark } from '../components/Logo'
import { useAuth } from '../contexts/AuthContext'
import AuthLayout from '../layouts/AuthLayout'

const USERNAME_RE = /^[A-Za-z0-9_.-]{3,30}$/
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/

/* Same rules as the backend's UserCreate schema, checked early for instant feedback. */
function validate(v) {
  const errors = {}
  if (!USERNAME_RE.test(v.username.trim())) errors.username = 'Use 3–30 letters, numbers, dots, dashes or underscores'
  if (!EMAIL_RE.test(v.email.trim())) errors.email = 'Enter a valid email address'
  if (v.password.length < 8) errors.password = 'Use at least 8 characters'
  else if (!/[A-Za-z]/.test(v.password) || !/\d/.test(v.password)) errors.password = 'Include at least one letter and one number'
  if (v.confirm_password !== v.password) errors.confirm_password = 'Passwords do not match'
  return errors
}

export default function RegisterPage() {
  const { register } = useAuth()
  const navigate = useNavigate()
  const [values, setValues] = useState({ username: '', email: '', display_name: '', password: '', confirm_password: '' })
  const [errors, setErrors] = useState({})
  const [busy, setBusy] = useState(false)

  const set = (name) => (e) => setValues((v) => ({ ...v, [name]: e.target.value }))

  async function submit(event) {
    event.preventDefault()
    if (busy) return
    const problems = validate(values)
    setErrors(problems)
    if (Object.keys(problems).length) return
    setBusy(true)
    try {
      await register({ ...values, username: values.username.trim(), email: values.email.trim() })
      navigate('/dashboard', { replace: true })
    } catch (error) {
      setErrors({ ...error.fields, form: Object.keys(error.fields || {}).length ? '' : error.message })
      setBusy(false)
    }
  }

  return (
    <AuthLayout>
      <div className="auth-card">
        <div className="auth-card-head">
          <LogoMark size={42} />
          <h2>
            Create your <span className="accent">account</span>
          </h2>
          <p>Start collecting the books, movies and music you love.</p>
        </div>
        <form className="auth-form" onSubmit={submit} noValidate>
          {errors.form && (
            <div className="alert alert-error" role="alert">
              {errors.form}
            </div>
          )}
          <Field label="Username" error={errors.username} hint="3–30 letters, numbers, dots, dashes or underscores">
            {(props) => <IconInput {...props} icon={AtSign} autoComplete="username" value={values.username} onChange={set('username')} autoFocus />}
          </Field>
          <Field label="Email" error={errors.email}>
            {(props) => <IconInput {...props} icon={Mail} type="email" autoComplete="email" value={values.email} onChange={set('email')} />}
          </Field>
          <Field label="Display name (optional)" error={errors.display_name}>
            {(props) => <IconInput {...props} icon={User} autoComplete="name" maxLength={80} value={values.display_name} onChange={set('display_name')} />}
          </Field>
          <Field label="Password" error={errors.password} hint="At least 8 characters, including a letter and a number">
            {(props) => <PasswordInput {...props} icon={Lock} autoComplete="new-password" value={values.password} onChange={set('password')} />}
          </Field>
          <Field label="Confirm password" error={errors.confirm_password}>
            {(props) => <PasswordInput {...props} icon={Lock} autoComplete="new-password" value={values.confirm_password} onChange={set('confirm_password')} />}
          </Field>
          <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
            {busy && <span className="spinner" />}
            {busy ? 'Creating account…' : 'Create account'}
            {!busy && <ArrowRight size={18} />}
          </button>
        </form>
        <p className="auth-foot">
          Already have an account? <Link to="/login">Log in</Link>
        </p>
      </div>
    </AuthLayout>
  )
}
