import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { PageLoader } from '../components/States'
import { useAuth } from '../contexts/AuthContext'
import AppLayout from '../layouts/AppLayout'

// Pages are code-split so each loads only when first visited.
const LoginPage = lazy(() => import('../pages/LoginPage'))
const RegisterPage = lazy(() => import('../pages/RegisterPage'))
const DashboardPage = lazy(() => import('../pages/DashboardPage'))
const CollectionsPage = lazy(() => import('../pages/CollectionsPage'))
const CollectionDetailPage = lazy(() => import('../pages/CollectionDetailPage'))
const ItemDetailPage = lazy(() => import('../pages/ItemDetailPage'))
const DiscoverPage = lazy(() => import('../pages/DiscoverPage'))
const RecommendationsPage = lazy(() => import('../pages/RecommendationsPage'))
const WishlistPage = lazy(() => import('../pages/WishlistPage'))
const SettingsPage = lazy(() => import('../pages/SettingsPage'))
const ProfilePage = lazy(() => import('../pages/ProfilePage'))
const NotFoundPage = lazy(() => import('../pages/NotFoundPage'))

function RequireAuth({ children }) {
  const { user } = useAuth()
  const location = useLocation()
  if (user === undefined) return <PageLoader />
  if (!user) return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />
  return children
}

function PublicOnly({ children }) {
  const { user } = useAuth()
  if (user === undefined) return <PageLoader />
  if (user) return <Navigate to="/dashboard" replace />
  return children
}

export default function AppRoutes() {
  return (
    <Suspense fallback={<PageLoader />}>
      <Routes>
        <Route path="/login" element={<PublicOnly><LoginPage /></PublicOnly>} />
        <Route path="/register" element={<PublicOnly><RegisterPage /></PublicOnly>} />
        <Route
          element={
            <RequireAuth>
              <AppLayout />
            </RequireAuth>
          }
        >
          <Route index element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/collections" element={<CollectionsPage />} />
          <Route path="/collections/:id" element={<CollectionDetailPage />} />
          <Route path="/items/:id" element={<ItemDetailPage />} />
          <Route path="/discover" element={<DiscoverPage />} />
          <Route path="/recommendations" element={<RecommendationsPage />} />
          <Route path="/wishlist" element={<WishlistPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </Suspense>
  )
}
