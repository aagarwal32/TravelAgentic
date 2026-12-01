import * as mock from './mock.ts'
import type { TripResponse } from './types.ts'

// The in-browser mock is the default; VITE_USE_MOCK=false uses the FastAPI trip routes.
const useMock = import.meta.env?.VITE_USE_MOCK !== 'false'

// The trip routes need a signed-in user; a 401 means the session is missing or expired
export class SignedOut extends Error {
  constructor() { super('Your session ended. Sign in again to keep planning.') }
}

// Called with each agent step's name as it finishes ("flight_search", "hotel_search", ...)
export type OnStep = (node: string) => void

// A progress event a planning step sends while it works (backend/services/agent/events.py):
// {seq, type, node, ...}. The live map (step 3 of draft 21) reads these.
export type AgentEvent = { seq: number; type: string; node: string | null; [field: string]: unknown }
export type OnEvent = (event: AgentEvent) => void

// Streams ?stream=true: newline-delimited JSON. Typed lines are progress events ({"type":
// "ping"} keep-alives are dropped); untyped lines are {"node"} when a step finishes, then
// {"trip"} or {"error"}. Aborting the signal closes the stream, and the backend stops the
// run after its current step.
async function post(path: string, body: unknown, onStep?: OnStep, signal?: AbortSignal, onEvent?: OnEvent): Promise<TripResponse> {
  const res = await fetch(`/api${path}?stream=true`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (res.status === 401) throw new SignedOut()
  if (!res.ok || !res.body) {
    const detail = await res.json().then((d) => d.detail, () => null)
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${res.status})`)
  }
  return readTripStream(res.body, onStep, onEvent)
}

// Reads the trip stream until its {"trip"} line (exported for src/api.check.ts)
export async function readTripStream(body: ReadableStream<Uint8Array<ArrayBuffer>>, onStep?: OnStep, onEvent?: OnEvent): Promise<TripResponse> {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    buffer += value ?? ''
    const lines = buffer.split('\n')
    buffer = done ? '' : lines.pop()!
    for (const line of lines.filter(Boolean)) {
      const event = JSON.parse(line)
      // Progress events also carry "node" (the step sending them), so they're told apart by "type"
      if (event.type) {
        if (event.type !== 'ping') onEvent?.(event)
        continue
      }
      if (event.node) onStep?.(event.node)
      else if (event.trip) return event.trip
      else if (event.error) throw new Error(event.error)
    }
    if (done) throw new Error('The connection closed before the trip was ready. Try again.')
  }
}

export const startTrip = (text: string, onStep?: OnStep, signal?: AbortSignal, onEvent?: OnEvent) =>
  useMock ? mock.startTrip(text) : post('/trips', { text }, onStep, signal, onEvent)

export const resumeTrip = (id: string, resume: unknown, onStep?: OnStep, signal?: AbortSignal, onEvent?: OnEvent) =>
  useMock ? mock.resumeTrip(id, resume, onStep, onEvent) : post(`/trips/${encodeURIComponent(id)}/resume`, { resume }, onStep, signal, onEvent)

// A saved trip, as the routes above return it (reopened after a page refresh), or null when
// it no longer exists (deleted, or another account's)
export async function getTrip(id: string): Promise<TripResponse | null> {
  if (useMock) return null
  const res = await fetch(`/api/trips/${encodeURIComponent(id)}`, { cache: 'no-store' })
  if (res.status === 401) throw new SignedOut()
  return res.ok ? res.json() : null
}

// The signed-in user's saved trips, newest first (GET /api/trips)
export type TripSummary = { id: string; title: string | null; destination: string | null
  status: 'chatting' | 'asking' | 'planning' | 'stopped' | 'done'; updated_at: string | null; messages?: number }

export async function deleteTrip(id: string): Promise<void> {
  if (useMock) return
  const res = await fetch(`/api/trips/${encodeURIComponent(id)}`, { method: 'DELETE' })
  if (res.status === 401) throw new SignedOut()
}
export async function listTrips(): Promise<TripSummary[]> {
  if (useMock) return []
  const res = await fetch('/api/trips', { cache: 'no-store' })
  if (res.status === 401) throw new SignedOut()
  return res.ok ? res.json() : []
}
