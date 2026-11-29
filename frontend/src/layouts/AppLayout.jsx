import { Bookmark, Compass, Download, Home, Layers, LogOut, Menu as MenuIcon, Settings, Sparkles, User, X } from 'lucide-react'
import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import Logo from '../components/Logo'
import MenuDropdown from '../components/Menu'
import SearchBox from '../components/SearchBox'
import { PageLoader } from '../components/States'
import ThemeToggle from '../components/ThemeToggle'
import { useAuth } from '../contexts/AuthContext'
import { LibraryProvider } from '../contexts/LibraryContext'
import { useTheme } from '../contexts/ThemeContext'
import { useToast } from '../contexts/ToastContext'
import { useDebounce } from '../hooks/useDebounce'
import { useHotkey } from '../hooks/useDismiss'
import { profile } from '../services/api'
import { ART } from '../utils/art'
import { cx, initials } from '../utils/format'

const NAV = [
  { to: '/dashboard', label: 'Dashboard', icon: Home },
  { to: '/collections', label: 'My Collections', icon: Layers },
  { to: '/discover', label: 'Discover', icon: Compass },
  { to: '/recommendations', label: 'Recommendations', icon: Sparkles },
  { to: '/wishlist', label: 'Wishlist', icon: Bookmark },
]
const ACCOUNT_NAV = [
  { to: '/settings', label: 'Settings', icon: Settings },
  { to: '/profile', label: 'Profile', icon: User },
]

/* Search scopes: live filtering on list pages, online search on Discover. */
const SEARCH = {
  '/collections': { live: true, placeholder: 'Search your collections…' },
  '/wishlist': { live: true, placeholder: 'Search your wishlist…' },
  '/discover': { live: false, placeholder: 'Search books, movies, music online…', target: '/discover' },
}

function Sidebar({ open, onClose }) {
  const { theme } = useTheme()
  return (
    <>
      {open && <div className="sidebar-scrim" onClick={onClose} aria-hidden="true" />}
      <aside className={cx('sidebar', open && 'open')} aria-label="Main navigation">
        <button type="button" className="icon-btn icon-btn-sm sidebar-close" onClick={onClose} aria-label="Close menu">
          <X size={18} />
        </button>
        <Link to="/dashboard" className="sidebar-brand" aria-label="Curio dashboard">
          <Logo tagline size={40} wordSize={28} />
        </Link>
        <nav className="nav">
          {NAV.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} className={({ isActive }) => cx('nav-link', isActive && 'active')}>
              <Icon size={20} aria-hidden="true" />
              {label}
            </NavLink>
          ))}
          <div className="nav-sep" role="separator" />
          {ACCOUNT_NAV.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} className={({ isActive }) => cx('nav-link', isActive && 'active')}>
              <Icon size={20} aria-hidden="true" />
              {label}
            </NavLink>
          ))}
        </nav>
        <img className="sidebar-art" src={ART.sidebar[theme]} alt="" />
      </aside>
    </>
  )
}

function Topbar({ onOpenMenu }) {
  const { user, logout } = useAuth()
  const toast = useToast()
  const navigate = useNavigate()
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const scope = SEARCH[location.pathname]
  const urlQuery = params.get('q') || ''
  // The input owns its text; the URL (?q=) follows after a short pause. Binding the
  // input straight to the URL drops keystrokes, because navigation updates are
  // deferred (transitions) while the user is still typing.
  const [draft, setDraft] = useState(scope ? urlQuery : '')
  const pushed = useRef(urlQuery)
  const debouncedDraft = useDebounce(draft, 200)
  const inputRef = useRef(null)

  useEffect(() => {
    // New page, or ?q= changed by a link: show what the URL says.
    if (urlQuery !== pushed.current || !scope) {
      setDraft(scope ? urlQuery : '')
      pushed.current = urlQuery
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname, urlQuery])

  useEffect(() => {
    if (!scope?.live || debouncedDraft === urlQuery) return
    pushed.current = debouncedDraft
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (debouncedDraft) next.set('q', debouncedDraft)
        else next.delete('q')
        return next
      },
      { replace: true },
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedDraft])

  const focusSearch = useCallback(() => inputRef.current?.focus(), [])
  useHotkey('k', focusSearch)

  function change(value) {
    setDraft(value)
  }

  function submit(value) {
    if (scope?.live) return
    const q = value.trim()
    if (!q) return
    navigate(`${scope?.target || '/collections'}?q=${encodeURIComponent(q)}`)
  }

  async function signOut() {
    try {
      await logout()
      navigate('/login', { replace: true })
    } catch (error) {
      toast(error.message, 'error')
    }
  }

  return (
    <header className="topbar">
      <button type="button" className="icon-btn menu-toggle" onClick={onOpenMenu} aria-label="Open menu">
        <MenuIcon size={20} />
      </button>
      <SearchBox
        ref={inputRef}
        value={draft}
        onChange={change}
        onSubmit={submit}
        placeholder={scope?.placeholder || 'Search books, movies, music…'}
        label={scope?.placeholder || 'Search your library'}
      />
      <div className="topbar-actions">
        <ThemeToggle />
        <MenuDropdown
          label="Account menu"
          buttonClassName="avatar"
          icon={() => <span aria-hidden="true">{initials(user?.display_name || user?.username)}</span>}
          items={[
            { label: 'Profile', icon: User, onClick: () => navigate('/profile') },
            { label: 'Settings', icon: Settings, onClick: () => navigate('/settings') },
            { label: 'Export library (PDF)', icon: Download, onClick: () => window.open(profile.libraryPdfUrl(), '_blank', 'noopener') },
            { label: 'Log out', icon: LogOut, onClick: signOut, danger: true, separatorBefore: true },
          ]}
        />
      </div>
    </header>
  )
}

export default function AppLayout() {
  const [menuOpen, setMenuOpen] = useState(false)
  const location = useLocation()

  useEffect(() => {
    setMenuOpen(false)
    document.getElementById('main')?.focus({ preventScroll: true })
    window.scrollTo({ top: 0 })
  }, [location.pathname])

  return (
    <LibraryProvider>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <div className="app">
        <Sidebar open={menuOpen} onClose={() => setMenuOpen(false)} />
        <div className="main">
          <Topbar onOpenMenu={() => setMenuOpen(true)} />
          <main id="main" className="content" tabIndex={-1} style={{ outline: 'none' }}>
            <Suspense fallback={<PageLoader />}>
              <div className="page-enter" key={location.pathname}>
                <Outlet />
              </div>
            </Suspense>
          </main>
        </div>
      </div>
    </LibraryProvider>
  )
}
