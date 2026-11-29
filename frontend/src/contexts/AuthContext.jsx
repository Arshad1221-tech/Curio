import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { auth } from '../services/api'
import { onAuthExpired } from '../services/http'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  // undefined = still checking the session, null = signed out
  const [user, setUser] = useState(undefined)
  const [bootError, setBootError] = useState(null)

  const refreshUser = useCallback(async () => {
    try {
      const me = await auth.me()
      setUser(me)
      setBootError(null)
      return me
    } catch (error) {
      setUser(null)
      setBootError(error)
      return null
    }
  }, [])

  useEffect(() => {
    refreshUser()
  }, [refreshUser])

  // Any 401 from the API (expired session, password changed elsewhere) signs the UI out.
  useEffect(() => onAuthExpired(() => setUser(null)), [])

  const login = useCallback(async (identifier, password) => {
    const me = await auth.login(identifier, password)
    setUser(me)
    return me
  }, [])

  const register = useCallback(async (fields) => {
    const me = await auth.register(fields)
    setUser(me)
    return me
  }, [])

  const logout = useCallback(async () => {
    try {
      await auth.logout()
    } finally {
      setUser(null)
    }
  }, [])

  const value = useMemo(
    () => ({ user, setUser, bootError, login, register, logout, refreshUser }),
    [user, bootError, login, register, logout, refreshUser],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside AuthProvider')
  return context
}
