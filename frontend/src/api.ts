import * as mock from './mock.ts'
import type { TripResponse } from './types.ts'

// The in-browser mock is the default; VITE_USE_MOCK=false uses the FastAPI trip routes.
const useMock = import.meta.env.VITE_USE_MOCK !== 'false'

// Called with each agent step's name as it finishes ("flight_search", "hotel_search", ...)
export type OnStep = (node: string) => void

// Streams ?stream=true: newline-delimited JSON, {"node"} lines then {"trip"} or {"error"},
// with {"type": "ping"} keep-alive lines while a slow step runs. Aborting the signal closes
// the stream, and the backend stops the run after its current step.
async function post(path: string, body: unknown, onStep?: OnStep, signal?: AbortSignal): Promise<TripResponse> {
  const res = await fetch(`/api${path}?stream=true`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    const detail = await res.json().then((d) => d.detail, () => null)
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${res.status})`)
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    buffer += value ?? ''
    const lines = buffer.split('\n')
    buffer = done ? '' : lines.pop()!
    for (const line of lines.filter(Boolean)) {
      const event = JSON.parse(line)
      if (event.type === 'ping') continue
      if (event.node) onStep?.(event.node)
      else if (event.trip) return event.trip
      else if (event.error) throw new Error(event.error)
    }
    if (done) throw new Error('The connection closed before the trip was ready. Try again.')
  }
}

export const startTrip = (text: string, onStep?: OnStep, signal?: AbortSignal) =>
  useMock ? mock.startTrip(text) : post('/trips', { text }, onStep, signal)

export const resumeTrip = (id: string, resume: unknown, onStep?: OnStep, signal?: AbortSignal) =>
  useMock ? mock.resumeTrip(id, resume, onStep) : post(`/trips/${encodeURIComponent(id)}/resume`, { resume }, onStep, signal)
