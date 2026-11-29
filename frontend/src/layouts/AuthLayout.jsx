import { BookOpen, Clapperboard, Music } from 'lucide-react'
import { Link } from 'react-router-dom'
import Logo from '../components/Logo'
import ThemeToggle from '../components/ThemeToggle'
import { useTheme } from '../contexts/ThemeContext'
import { ART } from '../utils/art'

const FEATURES = [
  { icon: BookOpen, title: 'Books', text: 'Track your reading' },
  { icon: Clapperboard, title: 'Movies', text: 'Organize your watchlist' },
  { icon: Music, title: 'Music', text: 'Build your music library' },
]

/** Split screen from the login design: brand story on the left, form card on the right. */
export default function AuthLayout({ children }) {
  const { theme } = useTheme()
  return (
    <div className="auth">
      <section className="auth-visual" style={{ backgroundImage: `url(${ART.login[theme]})` }}>
        <Link to="/login" className="auth-brand" aria-label="Curio">
          <Logo tagline size={46} wordSize={34} />
          <span className="auth-brand-line" aria-hidden="true" />
        </Link>
        <div className="auth-copy">
          <p className="eyebrow">Your personal collection hub</p>
          <h1>
            Collect what you love.
            <br />
            <span className="accent">Discover what’s next.</span>
          </h1>
          <p>Manage your books, movies, and music in one place, get personalized recommendations, and never lose track of your interests.</p>
        </div>
        <div className="auth-features">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <div className="auth-feature" key={title}>
              <span className="stat-icon">
                <Icon size={22} aria-hidden="true" />
              </span>
              <strong>{title}</strong>
              <span>{text}</span>
            </div>
          ))}
        </div>
      </section>
      <section className="auth-panel">
        <div className="auth-theme">
          <ThemeToggle />
        </div>
        {children}
      </section>
    </div>
  )
}
