// Saved travel plans (backend/routes/plans.py). A finished plan is saved for its owner as
// soon as it's generated; anyone can browse saved plans on Explore without signing in.
// Visitors get only the public fields below: no owner, account, chat or booking ids.
import { fetchPrivate, SignedOut } from './api.ts'
import { mockGetPlan, mockListPlans, mockSavePlan } from './mock.ts'
import type { TripResponse } from './types.ts'

const useMock = import.meta.env?.VITE_USE_MOCK !== 'false'

export const PAGE_SIZE = 12 // plans per page (the backend allows up to 50)

// The dates the trip was planned with, as given: an exact departure or a window
export type PlanDates = {
  depart_date: string | null; flexible_start: string | null; flexible_end: string | null
  return_date: string | null; nights: number | null
}
export type PlanFlightLeg = {
  origin: string; destination: string; depart_at: string; arrive_at: string
  duration_min: number; stops: number; carriers: string[]
}
export type PlanFlight = {
  recommended: boolean; total_usd: number; per_person_usd: number; tags: string[]; from_alternative_airport: boolean
  outbound: PlanFlightLeg; inbound: PlanFlightLeg | null
  red_eye: boolean | null; overnight_layover: boolean | null; airport_change: boolean | null; carry_on_included: boolean | null
}
export type PlanFlights = { status: string; prices_fetched_at: string | null; stops_relaxed: boolean; options: PlanFlight[] }
export type PlanHotel = {
  role: 'cheapest' | 'better_value' | 'upscale' | 'other'; name: string | null; total_usd: number; per_night_usd: number
  rating: number | null; distance_km: number | null; latitude: number | null; longitude: number | null; address: string | null
}
export type PlanStay = {
  status: string; checkin: string | null; checkout: string | null; rooms: number | null
  hotel_budget_usd: number | null; over_budget: boolean | null; sandbox_prices: boolean; prices_fetched_at: string | null
  distances_from: 'city_center' | 'requested_area'; hotels: PlanHotel[]
}
export type ItineraryItem = {
  date: string; kind: 'outbound_flight' | 'check_in' | 'check_out' | 'return_flight'
  time: string | null; origin: string | null; destination: string | null
}
export type PlanSummary = {
  id: string; saved_at: string; origin: string; destination: string; mode: 'fly' | 'drive'
  trip_type: 'one_way' | 'round_trip' | null; dates: PlanDates; travelers: number; budget_usd: number | null
  flight_total_usd: number | null; hotel_from_usd: number | null; hotel_count: number
}
export type Plan = PlanSummary & { flights: PlanFlights | null; stay: PlanStay | null; itinerary: ItineraryItem[] }
export type PlanPage = { items: PlanSummary[]; total: number; limit: number; offset: number }

async function failure(res: Response, fallback: string): Promise<Error> {
  const detail = await res.json().then((d) => d.detail, () => null)
  return new Error(typeof detail === 'string' ? detail : fallback)
}

// A request that never reached the server (offline, server down) gets a plain sentence
async function reach(request: () => Promise<Response>): Promise<Response> {
  try {
    return await request()
  } catch (e) {
    if (e instanceof SignedOut || (e instanceof DOMException && e.name === 'AbortError')) throw e
    throw new Error('Couldn’t reach the server. Check your connection and try again.')
  }
}

// Save a finished plan (POST /api/plans). Only the trip's id and its run's id are sent: the
// server reads the plan from its own record of the run, so retrying never plans again or
// repeats a search, and saving the same run twice returns the same plan.
export async function savePlan(trip: TripResponse): Promise<Plan> {
  const generation = trip.generation
  if (!generation) throw new Error('This plan isn’t finished, so it can’t be saved yet.')
  if (useMock) return mockSavePlan(trip)
  const res = await reach(() => fetchPrivate('/api/plans', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ trip_id: Number(trip.id), generation_id: generation.id }),
  }))
  if (!res.ok) throw await failure(res, `Couldn’t save your plan (error ${res.status}). Try again.`)
  return res.json()
}

// Saved plans, newest first (GET /api/plans: public, no sign-in)
export async function listPlans(offset = 0, limit = PAGE_SIZE, signal?: AbortSignal): Promise<PlanPage> {
  if (useMock) return mockListPlans(offset, limit)
  const res = await reach(() => fetch(`/api/plans?offset=${offset}&limit=${limit}`, { cache: 'no-store', signal }))
  if (!res.ok) throw await failure(res, `Couldn’t load saved plans (error ${res.status}).`)
  return res.json()
}

// One saved plan (GET /api/plans/{id}: public), or null when there's no such plan
export async function getPlan(id: string, signal?: AbortSignal): Promise<Plan | null> {
  if (useMock) return mockGetPlan(id)
  const res = await reach(() => fetch(`/api/plans/${encodeURIComponent(id)}`, { cache: 'no-store', signal }))
  if (res.status === 404 || res.status === 422) return null
  if (!res.ok) throw await failure(res, `Couldn’t load this plan (error ${res.status}).`)
  return res.json()
}
