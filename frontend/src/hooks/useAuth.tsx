import { useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  use,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'

import { api, session } from '../api/client'
import type { User } from '../types/api'

interface Auth {
  user: User | null
  /** True until the stored token has been checked. */
  loading: boolean
  expired: boolean
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, inviteCode: string) => Promise<void>
  logout: () => void
}

const AuthContext = createContext<Auth | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(() => session.token !== null)
  const [expired, setExpired] = useState(false)

  const logout = useCallback(() => {
    session.clear()
    setUser(null)
    queryClient.clear()
  }, [queryClient])

  useEffect(() => {
    session.onExpired(() => {
      logout()
      setExpired(true)
    })
    if (!session.token) return
    api
      .me()
      .then(setUser)
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [logout])

  const value = useMemo<Auth>(() => {
    const accept = (result: { access_token: string; user: User }) => {
      session.set(result.access_token)
      setExpired(false)
      setUser(result.user)
    }
    return {
      user,
      loading,
      expired,
      logout,
      login: async (email, password) => accept(await api.login(email, password)),
      register: async (email, password, code) => accept(await api.register(email, password, code)),
    }
  }, [user, loading, expired, logout])

  return <AuthContext value={value}>{children}</AuthContext>
}

export function useAuth(): Auth {
  const auth = use(AuthContext)
  if (!auth) throw new Error('useAuth needs AuthProvider')
  return auth
}
