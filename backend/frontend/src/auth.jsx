import React, {createContext, useCallback, useContext, useEffect, useState} from 'react'
import {api, getToken, setToken} from './api'

const AuthContext = createContext(null)
export const useAuth = () => useContext(AuthContext)

export function AuthProvider({children}) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    // The backend callback redirects to FRONTEND_URL?token=...; capture it, then strip it from the URL.
    const params = new URLSearchParams(window.location.search)
    const incoming = params.get('token')
    if (incoming) {
      setToken(incoming)
      params.delete('token')
      const qs = params.toString()
      window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : '') + window.location.hash)
    }
    if (!getToken()) { setLoading(false); return }
    api.me().then(r => setUser(r.user)).catch(() => setToken(null)).finally(() => setLoading(false))
  }, [])

  const login = useCallback(async () => {
    const {auth_url} = await api.githubLogin()
    window.location.href = auth_url
  }, [])

  const logout = useCallback(async () => {
    try { await api.logout() } catch {}
    setToken(null)
    setUser(null)
  }, [])

  return <AuthContext.Provider value={{user, loading, login, logout}}>{children}</AuthContext.Provider>
}
