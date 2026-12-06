// Chats with the agent (backend/routes/chats.py): messages, the plan inside a chat, and
// the usage limits. Planning from a chat streams like the trip routes (api.ts).
import { fetchPrivate, readTripStream, type OnEvent, type OnStep } from './api.ts'
import * as mock from './mock.ts'
import type { Answer, TripResponse } from './types.ts'

const useMock = import.meta.env?.VITE_USE_MOCK !== 'false'

export type ChatMessage = {
  id: number | string; role: 'user' | 'assistant'; content: string
  // plan: a planning request; hotels: Search hotels on the current plan; summary: the agent's summary of a plan
  kind: 'chat' | 'plan' | 'hotels' | 'summary'
  stopped?: boolean // a planning request (or Search hotels) left while its questions were open
  created_at: string | null
}
export type Chat = { id: string; title: string | null; messages: ChatMessage[]; trip: TripResponse | null }
export type OnDelta = (text: string) => void

async function failure(res: Response): Promise<Error> {
  const detail = await res.json().then((d) => d.detail, () => null)
  return new Error(typeof detail === 'string' ? detail : `Request failed (${res.status})`)
}

export async function getChat(id: string): Promise<Chat | null> {
  if (useMock) return mockChats.get(id) ?? null
  const res = await fetchPrivate(`/api/chats/${encodeURIComponent(id)}`, { cache: 'no-store' })
  return res.ok ? res.json() : null
}

// Send a message (to an existing chat, or a new one when id is null). The reply streams in
// pieces to onDelta; the result is the chat's id and the saved reply.
export async function sendMessage(id: string | null, text: string, onDelta: OnDelta,
  signal?: AbortSignal): Promise<{ chatId: string; reply: ChatMessage }> {
  if (useMock) return mockSend(id, text, onDelta)
  const res = await fetchPrivate(id ? `/api/chats/${encodeURIComponent(id)}/messages` : '/api/chats', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }), signal,
  })
  if (!res.ok || !res.body) throw await failure(res)
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = '', chatId = id
  for (;;) {
    const { value, done } = await reader.read()
    buffer += value ?? ''
    const lines = buffer.split('\n')
    buffer = done ? '' : lines.pop()!
    for (const line of lines.filter(Boolean)) {
      const event = JSON.parse(line)
      if (event.type === 'chat') chatId = event.chat.id
      else if (event.type === 'text') onDelta(event.delta)
      else if (event.type === 'message') return { chatId: chatId!, reply: event.message }
      else if (event.error) throw new Error(event.error)
    }
    if (done) throw new Error('The connection closed before the reply finished. Try again.')
  }
}

// Plan from the conversation (or from `request`, e.g. a boarding-pass edit), streamed like a trip
export async function planChat(id: string, onStep?: OnStep, signal?: AbortSignal, onEvent?: OnEvent,
  request?: string): Promise<TripResponse> {
  if (useMock) return mock.startTrip(request ?? 'chat')
  const res = await fetchPrivate(`/api/chats/${encodeURIComponent(id)}/plan?stream=true`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request ? { request } : {}), signal,
  })
  if (!res.ok || !res.body) throw await failure(res)
  return readTripStream(res.body, onStep, onEvent)
}

// Leave the planner while it asks questions: the unfinished plan is dropped and the chat is
// back to chatting (its planning request is marked stopped). Returns the chat.
export async function stopPlan(id: string): Promise<Chat> {
  if (useMock) return { id, title: null, messages: mockChats.get(id)?.messages ?? [], trip: null }
  const res = await fetchPrivate(`/api/chats/${encodeURIComponent(id)}/plan/stop`, { method: 'POST' })
  if (!res.ok) throw await failure(res)
  return res.json()
}

// Search hotels on the chat's finished plan, without searching flights again: the planner asks
// for the nights (when missing) and hotel wishes (answered with resumeTrip), then searches
// hotels and adds a new summary. Streamed like a trip.
// With answers (a hotel-only boarding-pass edit: new nights or hotel wishes), it searches at
// once instead of opening the hotel cards.
export async function searchHotels(id: string, onStep?: OnStep, signal?: AbortSignal, onEvent?: OnEvent,
  answers?: Record<string, Answer>): Promise<TripResponse> {
  if (useMock) return mock.searchHotels(id, answers, onStep, onEvent)
  const res = await fetchPrivate(`/api/chats/${encodeURIComponent(id)}/plan/hotels?stream=true`, {
    method: 'POST', signal, ...(answers ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ answers }) } : {}) })
  if (!res.ok || !res.body) throw await failure(res)
  return readTripStream(res.body, onStep, onEvent)
}

// Cancel Search hotels while its cards are open: the plan stays as it was. Returns the chat.
export async function stopHotels(id: string): Promise<Chat> {
  if (useMock) return { id, title: null, messages: mockChats.get(id)?.messages ?? [], trip: await mock.cancelHotels(id) }
  const res = await fetchPrivate(`/api/chats/${encodeURIComponent(id)}/plan/hotels/stop`, { method: 'POST' })
  if (!res.ok) throw await failure(res)
  return res.json()
}

// In-browser stand-in for the mock backend: a canned reply, typed out
const mockChats = new Map<string, Chat>()
async function mockSend(id: string | null, text: string, onDelta: OnDelta) {
  const chatId = id ?? crypto.randomUUID()
  const chat = mockChats.get(chatId) ?? { id: chatId, title: text.slice(0, 80), messages: [], trip: null }
  const reply = 'Sounds fun! Where are you leaving from, and roughly when? When you know, press Plan this trip.'
  for (const word of reply.split(/(?<= )/)) { await new Promise((r) => setTimeout(r, 40)); onDelta(word) }
  const now = new Date().toISOString()
  const message: ChatMessage = { id: crypto.randomUUID(), role: 'assistant', content: reply, kind: 'chat', created_at: now }
  chat.messages.push({ id: crypto.randomUUID(), role: 'user', content: text, kind: 'chat', created_at: now }, message)
  mockChats.set(chatId, chat)
  return { chatId, reply: message }
}
