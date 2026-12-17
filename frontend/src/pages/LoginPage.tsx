import { useQuery } from '@tanstack/react-query'
import { useId, useState, type FormEvent, type InputHTMLAttributes } from 'react'

import { api, errorMessage } from '../api/client'
import { useAuth } from '../hooks/useAuth'
import { Logo } from '../components/Logo'
import { t } from '../i18n/fr'

export function LoginPage() {
  const { login, register, expired } = useAuth()
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const value = (name: string) => (form.get(name) as string | null) ?? ''
    setBusy(true)
    setError(null)
    try {
      if (creating) await register(value('email'), value('password'), value('invite'))
      else await login(value('email'), value('password'))
    } catch (failure) {
      setError(errorMessage(failure))
      setBusy(false)
    }
  }
  const action = creating ? t.auth.signUp : t.auth.signIn

  return (
    // The ground and its pattern stay still; only the column above them scrolls.
    <div className="auth-ground relative h-full">
      <div className="auth-pattern absolute inset-0" aria-hidden="true" />
      <div className="scroll-area h-full">
        <main className="mx-auto flex min-h-full w-full max-w-sm flex-col items-center justify-center px-4 py-10">
          <p className="flex flex-col items-center gap-3 text-2xl font-semibold text-white">
            <Logo tone="light" className="h-12 w-auto" />
            {t.app.name}
          </p>
          <p className="mt-1.5 text-center text-sm text-white/70">{t.app.tagline}</p>
          <form
            key={String(creating)}
            onSubmit={submit}
            className="mt-7 w-full space-y-4 rounded-2xl bg-page p-6 shadow-2xl shadow-black/60 ring-1 ring-white/10 sm:p-8"
          >
            <h1 className="text-xl font-semibold">{action}</h1>
            {expired && !error && <p className="text-sm text-warn">{t.auth.expired}</p>}
            <Field
              label={t.auth.email}
              name="email"
              type="email"
              autoComplete="email"
              required
              autoFocus
            />
            <Field
              label={t.auth.password}
              name="password"
              type="password"
              required
              hint={creating ? t.auth.passwordHint : undefined}
              minLength={creating ? 10 : undefined}
              maxLength={128}
              autoComplete={creating ? 'new-password' : 'current-password'}
            />
            {creating && (
              <Field
                label={t.auth.invite}
                name="invite"
                autoComplete="off"
                hint={t.auth.inviteHint}
              />
            )}
            {error && (
              <p role="alert" className="text-sm text-fail">
                {error}
              </p>
            )}
            <button type="submit" className="btn w-full py-2.5" disabled={busy}>
              {action}
            </button>
            <button
              type="button"
              className="w-full text-sm text-brand underline underline-offset-2"
              onClick={() => {
                setError(null)
                setCreating(!creating)
              }}
            >
              {creating ? t.auth.toSignIn : t.auth.toSignUp}
            </button>
            <ApiStatus />
          </form>
          <p className="mt-6 text-center text-xs leading-5 text-white/60">{t.app.disclaimer}</p>
        </main>
      </div>
    </div>
  )
}

interface FieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string
  hint?: string
}

function Field({ label, hint, ...input }: FieldProps) {
  const id = useId()
  const hintId = `${id}-hint`
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        {label}
      </label>
      <input id={id} className="field" aria-describedby={hint ? hintId : undefined} {...input} />
      {hint && (
        <p id={hintId} className="mt-1 text-xs text-soft">
          {hint}
        </p>
      )}
    </div>
  )
}

function ApiStatus() {
  const { data } = useQuery({ queryKey: ['ready'], queryFn: api.ready, refetchInterval: 30_000 })
  const color = data === undefined ? 'bg-soft' : data ? 'bg-ok' : 'bg-fail'
  return (
    <p role="status" className="flex items-center justify-center gap-2 pt-2 text-xs text-soft">
      <span className={`size-2 rounded-full ${color}`} />
      {data === undefined ? t.app.apiChecking : data ? t.app.apiUp : t.app.apiDown}
    </p>
  )
}
