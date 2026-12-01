// A hotel's details for its expanded card (backend/routes/hotels.py, from LiteAPI)
import { SignedOut } from './api.ts'

export type HotelRoom = {
  name: string; description: string | null; size: string | null; sleeps: number | null
  beds: string[]; amenities: string[]; photo: string | null
}
export type RoomOffer = {
  room_name: string; board_type: string; refundable: boolean | null; total_price: number; per_night: number; sandbox?: boolean
}
export type HotelDetails = {
  hotel_id: string; name: string | null; stars: number | null; rating: number | null
  description: string | null; important_information: string | null; images: string[]; amenities: string[]
  check_in: string | null; check_out: string | null; address: string | null
  rooms: HotelRoom[]; room_offers: RoomOffer[]; room_offers_error: string | null
}
export type Stay = { checkin?: string; checkout?: string; adults: number; rooms: number }

const useMock = import.meta.env?.VITE_USE_MOCK !== 'false'
const cache = new Map<string, Promise<HotelDetails>>() // one load per hotel and stay; a reopened card is instant

export function hotelDetails(id: string, stay: Stay): Promise<HotelDetails> {
  const params = new URLSearchParams({ adults: String(stay.adults), rooms: String(stay.rooms) })
  if (stay.checkin && stay.checkout) { params.set('checkin', stay.checkin); params.set('checkout', stay.checkout) }
  const key = `${id}?${params}`
  if (!cache.has(key)) {
    const load = useMock ? Promise.resolve(mockDetails(id)) : fetch(`/api/hotels/${encodeURIComponent(id)}?${params}`).then(async (res) => {
      if (res.status === 401) throw new SignedOut()
      if (!res.ok) {
        const detail = await res.json().then((d) => d.detail, () => null)
        throw new Error(typeof detail === 'string' ? detail : `Couldn't load the hotel (${res.status})`)
      }
      return res.json() as Promise<HotelDetails>
    })
    load.catch(() => cache.delete(key)) // a failed load is tried again next time
    cache.set(key, load)
  }
  return cache.get(key)!
}

function mockDetails(id: string): HotelDetails {
  return {
    hotel_id: id, name: null, stars: 3, rating: 8.4, address: '1 Main St',
    description: 'A sample hotel description: a short walk from downtown, with a rooftop terrace and a 24-hour gym.',
    important_information: null, images: [], check_in: '3:00 PM', check_out: '11:00 AM',
    amenities: ['Free WiFi', 'Fitness center', 'Air conditioning', 'Non-smoking rooms', 'Elevator', '24-hour front desk'],
    rooms: [{ name: 'King Room', description: 'A bright room with a work desk.', size: '28 m2', sleeps: 2,
      beds: ['1 King bed'], amenities: ['Coffee maker', 'Flat-screen TV'], photo: null }],
    room_offers: [{ room_name: 'King Room', board_type: 'Room only', refundable: true, total_price: 312.4, per_night: 104.13, sandbox: true }],
    room_offers_error: null,
  }
}
