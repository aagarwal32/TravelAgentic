// Prefilled searches on booking sites. Duffel and LiteAPI only sell through their own
// APIs, so these open the same route/hotel and dates elsewhere; prices there can differ.
import type { FlightOffer } from './types.ts'

export function googleFlightsUrl(offer: FlightOffer, travelers = 1): string {
  const out = offer.outbound, back = offer.inbound
  const q = `Flights from ${out.origin} to ${out.destination} on ${out.depart_at.slice(0, 10)}`
    + (back ? ` through ${back.depart_at.slice(0, 10)}` : ' one way')
    + ` for ${travelers} ${travelers === 1 ? 'adult' : 'adults'}`
  return `https://www.google.com/travel/flights?q=${encodeURIComponent(q)}`
}

export function bookingUrl(hotel: { name: string | null }, where: string,
  stay: { checkin?: string; checkout?: string; rooms?: number }, travelers = 1): string {
  // Hotel name alone: Booking.com finds "Austin Marriott Downtown" but returns nothing for
  // "Austin Marriott Downtown, Austin, TX". The city is only a fallback for unnamed hotels.
  // shortcut: a chain name used in many cities may open a list; pass LiteAPI's address once the backend returns it.
  const params = new URLSearchParams({ ss: hotel.name || where })
  if (stay.checkin) params.set('checkin', stay.checkin)
  if (stay.checkout) params.set('checkout', stay.checkout)
  params.set('group_adults', String(travelers))
  params.set('no_rooms', String(stay.rooms ?? 1))
  return `https://www.booking.com/searchresults.html?${params}`
}
