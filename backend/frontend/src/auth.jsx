import React, {createContext, useCallback, useContext, useEffect, useState} from 'react'
import {api} from './api'

const AuthContext = createContext(null)
export const useAuth = () => useContext(AuthContext)

export function AuthProvider({children}) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    api.me().then(r => setUser(r.user)).catch(() => setUser(null)).finally(() => setLoading(false))
  }, [])

  const login = useCallback(async () => {
    const {auth_url} = await api.githubLogin()
    window.location.href = auth_url
  }, [])

  const loginWithPassword = useCallback(async (credentials) => {
    const result = await api.login(credentials)
    setUser(result.user)
    return result.user
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.logout()
    } finally {
      setUser(null)
    }
  }, [])

  return <AuthContext.Provider value={{user, loading, login, loginWithPassword, logout}}>{children}</AuthContext.Provider>
}
