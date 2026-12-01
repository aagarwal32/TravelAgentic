import * as mock from './mock.ts'
import type { TripResponse } from './types.ts'

// The backend has no trip routes yet, so the in-browser mock is the default.
// Set VITE_USE_MOCK=false once POST /api/trips and /api/trips/{id}/resume exist.
const useMock = import.meta.env.VITE_USE_MOCK !== 'false'

async function post(path: string, body: unknown): Promise<TripResponse> {
  const res = await fetch(`/api${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail, () => null)
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${res.status})`)
  }
  return res.json()
}

export const startTrip = (text: string) =>
  useMock ? mock.startTrip(text) : post('/trips', { text })

export const resumeTrip = (id: string, resume: unknown) =>
  useMock ? mock.resumeTrip(id, resume) : post(`/trips/${encodeURIComponent(id)}/resume`, { resume })
