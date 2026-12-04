// Sign-in calls to the FastAPI auth routes (backend/routes/auth.py). The session is an
// HTTP-only cookie the browser sends with every /api request; this code never sees it.
// /session, /google and /logout check the request's Origin, which the Vite dev proxy keeps.
export type User = { expiresAt?: number; id: number; username: string; email: string; first_name: string | null; last_name: string | null }

const useMock = import.meta.env?.VITE_USE_MOCK !== 'false'
const MOCK_USER: User = { id: 0, username: 'demo', email: 'demo@example.com', first_name: 'Demo', last_name: null }

// The backend's error as one sentence: a string detail, or the first field error of a 422
async function failure(res: Response): Promise<Error> {
  const body = await res.json().catch(() => null)
  const detail = body?.detail
  if (typeof detail === 'string') return new Error(detail)
  if (Array.isArray(detail) && detail[0]) {
    const field = String(detail[0].loc?.at(-1) ?? 'field').replace('_', ' ')
    return new Error(`${field[0].toUpperCase()}${field.slice(1)}: ${String(detail[0].msg).replace(/^Value error, /, '')}`)
  }
  return new Error(res.status >= 500 ? 'The server had a problem. Please try again.' : `Request failed (${res.status})`)
}

const post = (path: string, body: BodyInit, json = true) => fetch(`/api/auth${path}`, {
  method: 'POST', body, headers: json ? { 'Content-Type': 'application/json' } : undefined,
})

// The public Google web client ID, or null when Google sign-in is off on the server
export async function authConfig(): Promise<{ google_client_id: string | null }> {
  if (useMock) return { google_client_id: null }
  const res = await fetch('/api/auth/config')
  return res.ok ? res.json() : { google_client_id: null }
}

async function sessionUser(res: Response): Promise<User> {
  const user: User = await res.json()
  const expires = Number(res.headers.get('X-Session-Expires')) * 1000
  const serverTime = Date.parse(res.headers.get('Date') ?? '') || Date.now()
  if (expires) user.expiresAt = Date.now() + expires - serverTime
  return user
}

// The signed-in user, or null when the session is missing or expired
export async function me(): Promise<User | null> {
  if (useMock) return MOCK_USER
  const res = await fetch('/api/auth/me', { cache: 'no-store' })
  if (res.status === 401) return null
  if (!res.ok) throw await failure(res)
  return sessionUser(res)
}

// Username or email, and password: starts the session cookie
export async function signIn(identifier: string, password: string): Promise<User> {
  if (useMock) return MOCK_USER
  const res = await post('/session', new URLSearchParams({ username: identifier, password }), false)
  if (!res.ok) throw await failure(res)
  return sessionUser(res)
}

export async function signUp(fields: { username: string; email: string; password: string; first_name?: string }): Promise<User | void> {
  if (useMock) return MOCK_USER
  const res = await post('/register', JSON.stringify({ ...fields, first_name: fields.first_name || null }))
  if (!res.ok) throw await failure(res)
}

// Email links can be opened directly, including in a fresh browser session.
const emailActions = ['verify-email', 'reset-password', 'forgot-password', 'resend-verification'] as const
export type EmailAction = typeof emailActions[number]

export function emailActionFromPath(path: string): EmailAction | undefined {
  return emailActions.find(action => path === '/' + action || path === '/' + action + '/')
}

export async function submitEmailAction(action: EmailAction, fields: { email: string } | { token: string; password: string }) {
  const res = await post(`/${action}`, JSON.stringify(fields))
  if (!res.ok) throw await failure(res)
}

// Google's ID token from its button. An email that already has a password account needs
// that password once to link Google to it: then this returns { linkAs: username }.
export async function googleSignIn(credential: string, password?: string): Promise<User | { linkAs: string }> {
  const res = await post('/google', JSON.stringify({ credential, password: password ?? null }))
  if (res.ok) return sessionUser(res)
  if (res.status === 409) {
    const body = await res.clone().json().catch(() => null)
    if (body?.detail?.code === 'password_required') return { linkAs: String(body.detail.username) }
  }
  throw await failure(res)
}

export async function signOut(): Promise<void> {
  if (useMock) return
  const res = await post('/logout', '', false)
  if (res.status !== 204) throw await failure(res)
}

// Google Identity Services, loaded once on first use
type GoogleId = {
  initialize(options: { client_id: string; callback: (response: { credential: string }) => void; ux_mode?: 'popup' }): void
  renderButton(parent: HTMLElement, options: Record<string, string | number>): void
}
declare global { interface Window { google?: { accounts: { id: GoogleId } } } }

let gsi: Promise<GoogleId> | null = null
export function loadGoogle(): Promise<GoogleId> {
  gsi ??= new Promise<GoogleId>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.async = true
    script.onload = () => (window.google ? resolve(window.google.accounts.id) : reject(new Error('Google sign-in did not load.')))
    script.onerror = () => { gsi = null; reject(new Error('Google sign-in is unavailable right now.')) }
    document.head.append(script)
  })
  return gsi
}
