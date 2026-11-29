import { ArrowRight, Lock, Mail } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Field, IconInput, PasswordInput } from '../components/Fields'
import { LogoMark } from '../components/Logo'
import { useAuth } from '../contexts/AuthContext'
import AuthLayout from '../layouts/AuthLayout'

function safeNext(value) {
  return value && value.startsWith('/') && !value.startsWith('//') ? value : '/dashboard'
}

export default function LoginPage() {
  const { login, bootError } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [values, setValues] = useState({ identifier: '', password: '' })
  const [errors, setErrors] = useState({})
  const [busy, setBusy] = useState(false)

  function validate() {
    const next = {}
    if (!values.identifier.trim()) next.identifier = 'Enter your email address or username'
    if (!values.password) next.password = 'Enter your password'
    return next
  }

  async function submit(event) {
    event.preventDefault()
    if (busy) return
    const problems = validate()
    setErrors(problems)
    if (Object.keys(problems).length) return
    setBusy(true)
    try {
      await login(values.identifier.trim(), values.password)
      navigate(safeNext(params.get('next')), { replace: true })
    } catch (error) {
      setErrors({ form: error.message })
      setBusy(false)
    }
  }

  const set = (name) => (e) => setValues((v) => ({ ...v, [name]: e.target.value }))

  return (
    <AuthLayout>
      <div className="auth-card">
        <div className="auth-card-head">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <LogoMark size={42} />
            <span style={{ fontWeight: 800, fontSize: 28, letterSpacing: '-0.03em' }}>Curio</span>
          </span>
          <h2>
            Welcome <span className="accent">back</span>
          </h2>
          <p>Log in to manage your collections and discover new favorites.</p>
        </div>

        <form className="auth-form" onSubmit={submit} noValidate>
          {(errors.form || (bootError && bootError.kind === 'network')) && (
            <div className="alert alert-error" role="alert">
              {errors.form || bootError.message}
            </div>
          )}
          <Field error={errors.identifier}>
            {(props) => (
              <IconInput
                {...props}
                icon={Mail}
                name="identifier"
                autoComplete="username"
                placeholder="Email address or username"
                aria-label="Email address or username"
                value={values.identifier}
                onChange={set('identifier')}
                autoFocus
              />
            )}
          </Field>
          <Field error={errors.password}>
            {(props) => (
              <PasswordInput
                {...props}
                icon={Lock}
                name="password"
                autoComplete="current-password"
                placeholder="Password"
                aria-label="Password"
                value={values.password}
                onChange={set('password')}
              />
            )}
          </Field>
          <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
            {busy ? <span className="spinner" /> : null}
            {busy ? 'Logging in…' : 'Log in'}
            {!busy && <ArrowRight size={18} />}
          </button>
        </form>

        <p className="auth-foot">
          Don’t have an account? <Link to="/register">Sign up</Link>
        </p>
      </div>
    </AuthLayout>
  )
}
