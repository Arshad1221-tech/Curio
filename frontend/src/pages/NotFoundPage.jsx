import { Compass } from 'lucide-react'
import { Link } from 'react-router-dom'
import { EmptyState } from '../components/States'

export default function NotFoundPage() {
  return (
    <EmptyState
      icon={Compass}
      title="Page not found"
      action={
        <Link className="btn btn-primary" to="/dashboard">
          Back to dashboard
        </Link>
      }
    >
      We couldn’t find the page you were looking for.
    </EmptyState>
  )
}
