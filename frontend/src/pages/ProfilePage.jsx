import { CalendarDays, Folder, Heart, Layers, Star, UserRound } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Field } from '../components/Fields'
import StatCard from '../components/StatCard'
import { useAuth } from '../contexts/AuthContext'
import { useToast } from '../contexts/ToastContext'
import { useAsync } from '../hooks/useAsync'
import { profile, stats as statsApi } from '../services/api'
import { formatDate, initials } from '../utils/format'

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/

export default function ProfilePage() {
  const { user, refreshUser } = useAuth()
  const toast = useToast()
  const stats = useAsync((signal) => statsApi.get({ signal }), [])
  const [values, setValues] = useState({ display_name: '', email: '', bio: '' })
  const [errors, setErrors] = useState({})
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (user) setValues({ display_name: user.display_name || '', email: user.email || '', bio: user.bio || '' })
  }, [user])

  const set = (name) => (e) => setValues((v) => ({ ...v, [name]: e.target.value }))
  const dirty = user && (values.display_name !== (user.display_name || '') || values.email !== user.email || values.bio !== (user.bio || ''))

  async function submit(event) {
    event.preventDefault()
    if (!EMAIL_RE.test(values.email.trim())) {
      setErrors({ email: 'Enter a valid email address' })
      return
    }
    setBusy(true)
    setErrors({})
    try {
      await profile.update({ ...values, email: values.email.trim() })
      await refreshUser()
      toast('Your profile has been updated')
    } catch (error) {
      setErrors({ ...error.fields, form: Object.keys(error.fields || {}).length ? '' : error.message })
    } finally {
      setBusy(false)
    }
  }

  const s = stats.data
  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Profile</h1>
          <p className="page-sub">How you appear in Curio and on your shared collections.</p>
        </div>
      </div>

      <div className="profile-grid">
        <section className="card panel profile-card" aria-label="Profile summary">
          <span className="avatar avatar-lg" aria-hidden="true">
            {initials(user?.display_name || user?.username)}
          </span>
          <h2>{user?.display_name || user?.username}</h2>
          <p className="muted">@{user?.username}</p>
          {user?.bio && <p className="profile-bio">{user.bio}</p>}
          <p className="muted profile-since">
            <CalendarDays size={15} aria-hidden="true" /> Member since {formatDate(user?.created_at, { month: 'long', year: 'numeric' })}
          </p>
        </section>

        <div style={{ display: 'grid', gap: 18 }}>
          <div className="stat-grid two">
            <StatCard icon={Layers} label="Items" value={s?.total_items ?? 0} loading={!s} to="/collections" />
            <StatCard icon={Heart} label="Favourites" value={s?.favourites_count ?? 0} loading={!s} to="/collections?favourites=1" />
            <StatCard icon={Folder} label="Collections" value={s?.collections_count ?? 0} loading={!s} to="/collections" />
            <StatCard icon={Star} label="Average rating" value={s?.average_rating ?? '–'} unit={s?.average_rating ? '/ 5' : ''} loading={!s} />
          </div>

          <section className="card panel" aria-labelledby="details-title">
            <h2 className="panel-title" id="details-title">
              <UserRound size={20} /> Profile details
            </h2>
            <form onSubmit={submit} className="settings-form" noValidate>
              {errors.form && <div className="alert alert-error">{errors.form}</div>}
              <div className="form-row">
                <Field label="Username" hint="Usernames can’t be changed.">
                  {(props) => <input {...props} className="input" value={user?.username || ''} disabled />}
                </Field>
                <Field label="Display name" error={errors.display_name}>
                  {(props) => <input {...props} className="input" maxLength={80} value={values.display_name} onChange={set('display_name')} />}
                </Field>
              </div>
              <Field label="Email" error={errors.email}>
                {(props) => <input {...props} className="input" type="email" maxLength={255} value={values.email} onChange={set('email')} autoComplete="email" />}
              </Field>
              <Field label="Bio" error={errors.bio}>
                {(props) => <textarea {...props} className="textarea" maxLength={500} value={values.bio} onChange={set('bio')} placeholder="A few words about what you love to read, watch and listen to." />}
              </Field>
              <div>
                <button type="submit" className="btn btn-primary" disabled={busy || !dirty}>
                  {busy && <span className="spinner" />} Save changes
                </button>
              </div>
            </form>
          </section>
        </div>
      </div>
    </>
  )
}
