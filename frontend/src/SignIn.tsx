import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { authConfig, googleSignIn, loadGoogle, signIn, signUp, type User } from './auth.ts'

const input = 'w-full rounded-2xl border border-white/10 bg-white/5 px-4 py-3 text-white placeholder:text-slate-400 light:border-white/15 light:bg-paper light:focus:bg-paper '
  + 'outline-none transition focus:border-sky-300/60 focus:bg-white/10 focus:ring-4 focus:ring-sky-400/15'

// Sign in or create an account, with a password or Google, over the night globe.
// `notice` explains why the user is here (e.g. the session expired).
export function SignIn({ onSignedIn, notice }: { onSignedIn: (user: User) => void; notice?: string | null }) {
  const [mode, setMode] = useState<'in' | 'up'>('in')
  const [pendingEmail, setPendingEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [link, setLink] = useState<{ credential: string; username: string } | null>(null) // Google needs this account's password once
  const [google, setGoogle] = useState<'loading' | 'ready' | 'off'>('loading')
  const button = useRef<HTMLDivElement>(null)
  const done = useRef(onSignedIn)
  useEffect(() => { done.current = onSignedIn })

  async function run(call: () => Promise<User | { linkAs: string } | void>, credential?: string) {
    setBusy(true)
    setError(null)
    try {
      const result = await call()
      if (result && 'linkAs' in result) setLink({ credential: credential!, username: result.linkAs })
      else if (result) done.current(result)
    } catch (e) {
      setError(e instanceof TypeError ? 'Connection interrupted. Please try again.' : e instanceof Error ? e.message : 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }
  const runRef = useRef(run)
  useEffect(() => { runRef.current = run })

  // The Google button: drawn by Google Identity Services when the server has a client ID
  useEffect(() => {
    let live = true
    authConfig().then(async ({ google_client_id }) => {
      if (!google_client_id) { if (live) setGoogle('off'); return }
      const gsi = await loadGoogle()
      if (!live || !button.current) return
      gsi.initialize({ client_id: google_client_id, ux_mode: 'popup',
        callback: ({ credential }) => runRef.current(() => googleSignIn(credential), credential) })
      gsi.renderButton(button.current, { theme: 'filled_black', size: 'large', shape: 'pill',
        text: 'continue_with', width: Math.min(360, button.current.clientWidth || 360) })
      setGoogle('ready')
    }).catch(() => { if (live) setGoogle('off') })
    return () => { live = false }
  }, [link])

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (busy) return
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
    if (link) run(() => googleSignIn(link.credential, f.password))
    else if (mode === 'in') run(() => signIn(f.identifier.trim(), f.password))
    else run(async () => {
      const email = f.email.trim()
      const demoUser = await signUp({ username: f.username.trim(), email, password: f.password, first_name: f.first_name?.trim() })
      if (demoUser) return demoUser
      setPendingEmail(email)
    })
  }

  if (pendingEmail) return (
    <main className="relative z-10 grid min-h-dvh place-items-center px-4">
      <section className="glass grid w-full max-w-md gap-4 rounded-[28px] p-7">
        <h1 className="text-3xl font-semibold">Check your email</h1>
        <p role="status">Open the verification link sent to {pendingEmail} to finish signing up.</p>
        <a className="text-sky-200 underline" href="/resend-verification">Request another verification link</a>
        <a className="text-sky-200 underline" href="/login">Back to sign in</a>
      </section>
    </main>
  )

  const title = link ? 'Link your account' : mode === 'in' ? 'Welcome back' : 'Create your account'
  return (
    <motion.main initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -12 }} transition={{ duration: 0.35 }}
      className="relative z-10 flex min-h-dvh items-center justify-center px-4 py-24">
      <div className="glass grid w-full max-w-md gap-5 rounded-[28px] p-7">
        <div>
          <p className="text-[11px] font-semibold tracking-[0.35em] text-sky-200/80 uppercase">Your AI travel agent</p>
          <h1 className="mt-1 text-4xl font-semibold leading-tight tracking-tight text-white">{title}</h1>
          {link && <p className="mt-2 text-sm text-slate-300">Enter the password for <b className="text-white">{link.username}</b> to sign in with Google from now on.</p>}
        </div>
        {notice && !link && <p role="status" className="rounded-2xl border border-sky-300/25 bg-sky-300/10 px-4 py-3 text-sm text-sky-100">{notice}</p>}
        {!link && (
          <div role="tablist" aria-label="Sign in or create an account" className="inline-flex justify-self-start rounded-full border border-white/10 bg-white/5 p-1 text-sm">
            {(['in', 'up'] as const).map((m) => (
              <button key={m} type="button" role="tab" aria-selected={mode === m} onClick={() => { setMode(m); setError(null) }}
                className="rounded-full px-4 py-1.5 text-slate-300 transition aria-selected:bg-white/15 aria-selected:text-white">
                {m === 'in' ? 'Sign in' : 'Create account'}
              </button>
            ))}
          </div>
        )}
        <AnimatePresence mode="wait" initial={false}>
          <motion.form key={link ? 'link' : mode} onSubmit={submit} className="grid gap-3"
            initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.2 }}>
            {link ? (
              <Field label="Password"><input name="password" type="password" autoComplete="current-password" required autoFocus className={input} /></Field>
            ) : mode === 'in' ? <>
              <Field label="Username or email"><input name="identifier" autoComplete="username" autoCapitalize="none" spellCheck={false} required autoFocus className={input} /></Field>
              <Field label="Password"><input name="password" type="password" autoComplete="current-password" required className={input} /></Field>
            </> : <>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Username"><input name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} minLength={3} maxLength={25} required autoFocus className={input} /></Field>
                <Field label="First name (optional)"><input name="first_name" autoComplete="given-name" maxLength={25} className={input} /></Field>
              </div>
              <Field label="Email"><input name="email" type="email" autoComplete="email" maxLength={255} required className={input} /></Field>
              <Field label="Password" hint="8–128 characters"><input name="password" type="password" autoComplete="new-password" minLength={8} maxLength={128} required className={input} /></Field>
            </>}
            {error && <p role="alert" className="rounded-2xl border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">{error}</p>}
            <button type="submit" disabled={busy}
              className="mt-1 rounded-full bg-sky-300 px-6 py-3 font-semibold text-slate-950 shadow-[0_0_30px_rgba(56,189,248,0.45)] transition
                hover:bg-sky-200 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-sky-300/40 disabled:cursor-wait disabled:opacity-60">
              {busy ? 'One moment…' : link ? 'Link account and sign in' : mode === 'in' ? 'Sign in' : 'Create account'}
            </button>
            {link && (
              <button type="button" onClick={() => { setLink(null); setError(null) }} className="text-sm text-slate-400 transition hover:text-white">Cancel</button>
            )}
          </motion.form>
        </AnimatePresence>
        {(mode === 'in' || link) && <div className="grid gap-2 text-sm text-sky-200 underline">
          <a href="/forgot-password">Forgot password?</a>
          {!link && <a href="/resend-verification">Resend verification email</a>}
        </div>}
        {!link && google !== 'off' && (
          <div className="grid gap-4">
            <div className="flex items-center gap-3 text-xs text-slate-500"><span className="h-px flex-1 bg-white/10" />or<span className="h-px flex-1 bg-white/10" /></div>
            <div ref={button} className="flex min-h-11 justify-center [color-scheme:light]" aria-busy={google === 'loading'} />
          </div>
        )}
      </div>
    </motion.main>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="grid gap-1.5 text-sm text-slate-300">
      <span className="flex justify-between">{label}{hint && <span className="text-xs text-slate-500">{hint}</span>}</span>
      {children}
    </label>
  )
}
