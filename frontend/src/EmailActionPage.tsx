import { useEffect, useLayoutEffect, useState, type FormEvent } from 'react'
import { submitEmailAction, type EmailAction } from './auth.ts'
import { useMapTheme } from './map/theme.ts'

const pages = {
  'verify-email': { title: 'Verify your email', button: 'Verify email', success: 'Email verified. You can sign in now.' },
  'reset-password': { title: 'Choose a new password', button: 'Reset password', success: 'Password updated. Sign in with your new password.' },
  'forgot-password': { title: 'Forgot your password?', button: 'Send reset link', success: 'If this address has a password account, check your email for a reset link.' },
  'resend-verification': { title: 'Resend verification email', button: 'Send verification link', success: 'If this address is awaiting verification, check your email for a new link.' },
} satisfies Record<EmailAction, { title: string; button: string; success: string }>

export function EmailActionPage({ action }: { action: EmailAction }) {
  const { title, button, success } = pages[action]
  // Light or dark like the rest of the app (the same day/night setting)
  const day = useMapTheme()[2] === 'day'
  useLayoutEffect(() => { document.documentElement.dataset.theme = day ? 'light' : 'dark' }, [day])
  const needsToken = action === 'verify-email' || action === 'reset-password'
  const [token, setToken] = useState(() => new URLSearchParams(location.hash.slice(1)).get('token') ?? '')
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    document.title = title + ' · TravelAgentic'
    if (location.hash) history.replaceState(null, '', location.pathname)
  }, [title])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const fields = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      await submitEmailAction(action, needsToken
        ? { token, password: String(fields.get('password')) }
        : { email: String(fields.get('email')).trim() })
      setDone(true)
      setToken('')
    } catch (e) {
      setError(e instanceof TypeError ? 'Connection interrupted. Please try again.' : e instanceof Error ? e.message : 'Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className={`grid min-h-dvh place-items-center px-4 font-sans text-slate-100 ${day ? 'bg-[#dbe7f6]' : 'bg-[#03040c]'}`}>
      <section className="glass grid w-full max-w-md gap-5 rounded-[28px] p-7">
        <h1 className="text-3xl font-semibold">{title}</h1>
        {done ? <p role="status">{success}</p> : needsToken && !token ? (
          <p role="alert">Open the full link from your email, or request a new one below.</p>
        ) : (
          <form className="grid gap-4" onSubmit={submit}>
            {action === 'verify-email' && (
              <p className="text-sm text-slate-300">
                To confirm it’s you, enter the password you chose when you signed up. This way, if someone
                else signed up with your email, opening this link can’t activate their account. Don’t know
                the password? Use <a className="text-sky-200 underline" href="/forgot-password">Forgot password</a> to choose your own.
              </p>
            )}
            <label className="grid gap-2 text-sm text-slate-200">
              {needsToken ? action === 'verify-email' ? 'Signup password' : 'New password' : 'Email'}
              <input className="rounded-2xl border border-white/15 bg-white/5 px-4 py-3 text-white focus:outline-sky-300 light:bg-paper"
                type={needsToken ? 'password' : 'email'} name={needsToken ? 'password' : 'email'}
                autoComplete={needsToken ? action === 'verify-email' ? 'current-password' : 'new-password' : 'email'}
                minLength={needsToken ? 8 : undefined} maxLength={needsToken ? 128 : 255} required />
            </label>
            {error && <p role="alert" className="text-sm text-rose-200">{error}</p>}
            <button disabled={busy} className="rounded-full bg-sky-300 px-5 py-3 font-semibold text-slate-950 disabled:opacity-60">
              {busy ? 'One moment…' : button}
            </button>
          </form>
        )}
        {needsToken && !done && <a className="text-sm text-sky-200 underline"
          href={action === 'verify-email' ? '/resend-verification' : '/forgot-password'}>Request a new link</a>}
        {action === 'verify-email' && !done && <a className="text-sm text-sky-200 underline" href="/forgot-password">Forgot password?</a>}
        <a className="text-sm text-sky-200 underline" href="/login">Back to sign in</a>
      </section>
    </main>
  )
}
