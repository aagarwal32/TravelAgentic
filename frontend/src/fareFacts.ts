import { money } from './format.ts'
import { recommendedOffer, type FlightOffer, type FlightOffers, type FlightSearchLog, type FlightTrends } from './types.ts'

// The two facts the fare history was meant to show, as sentences (UI feedback 6): how the
// fare for these dates compares with the route's typical fare, and whether a nearby
// airport saves money. Worked out from the results' own numbers, not an AI call, so a
// sentence never states a price the results don't hold. Fares are per person, each way: a
// round trip's price is split in half, so they compare with the typical (DOT) each-way fare.

export type FareFact = { text: string; tone: 'good' | 'bad' | 'neutral' }

// Differences smaller than this are "about the same" (a few dollars either way is noise)
const NOTICE = 10

const eachWay = (total: number, travelers: number, roundTrip: boolean) => total / Math.max(1, travelers) / (roundTrip ? 2 : 1)

// The typical each-way fare for the airports this flight actually uses: an alternative
// airport's route when it flies from (or into) one, else the home route
function typicalFor(offer: FlightOffer, trends: FlightTrends): number | null {
  if (offer.from_alternative_airport) {
    const option = trends.options?.find((o) => o.avg_fare != null
      && o.airports.includes(o.side === 'departure' ? offer.outbound.origin : offer.outbound.destination))
    return option?.avg_fare ?? null
  }
  return trends.home?.avg_fare ?? null
}

function compareWithTypical(trends: FlightTrends, offers?: FlightOffers): FareFact | null {
  const offer = recommendedOffer(offers)
  const typical = offer ? typicalFor(offer, trends) : trends.home?.avg_fare ?? null
  if (typical == null) return null
  if (!offer) return { text: `The typical fare on this route is ${money(typical)} each way.`, tone: 'neutral' }
  const fare = Math.round(eachWay(offer.per_person, 1, !!offer.inbound))
  const diff = Math.round(fare - typical)
  const vs = `about ${money(fare)} each way, against a typical ${money(typical)}`
  if (Math.abs(diff) < Math.max(NOTICE, typical * 0.05)) return { text: `Your fare is about typical for this route: ${vs}.`, tone: 'neutral' }
  return diff < 0
    ? { text: `Your fare is ${money(-diff)} below typical for this route: ${vs}.`, tone: 'good' }
    : { text: `Your fare is ${money(diff)} above typical for this route: ${vs}.`, tone: 'bad' }
}

// "from MDW", "into FLL" or "from MDW into FLL": what differs from the home airports
function via(search: FlightSearchLog, homeOrigins: string[], homeDestinations: string[]): string {
  const from = !homeOrigins.includes(search.origin), into = !homeDestinations.includes(search.destination)
  if (from && into) return `from ${search.origin} into ${search.destination}`
  return into ? `into ${search.destination}` : `from ${search.origin}`
}

// From the searches for these dates: the cheapest fare at the home airports against the
// cheapest at any nearby one (alternative, near miss or hub)
function nearbyFromSearches(offers: FlightOffers | undefined, travelers: number): FareFact | null {
  const searches = (offers?.searches ?? []).filter((s) => !s.error)
  const home = searches.filter((s) => s.kind === 'home'), nearby = searches.filter((s) => s.kind !== 'home')
  if (!home.length || !nearby.length) return null
  const fare = (s: FlightSearchLog) => s.cheapest_total == null ? null : eachWay(s.cheapest_total, travelers, !!s.return_date)
  const cheapest = (list: FlightSearchLog[]) => list.filter((s) => fare(s) != null).sort((a, b) => fare(a)! - fare(b)!)[0]
  const bestHome = cheapest(home), bestNearby = cheapest(nearby)
  if (!bestNearby) return null
  const where = via(bestNearby, home.map((s) => s.origin), home.map((s) => s.destination))
  if (!bestHome) return { text: `Only nearby airports had flights for your dates: the cheapest flies ${where}.`, tone: 'neutral' }
  const saves = Math.round(fare(bestHome)! - fare(bestNearby)!)
  return saves >= NOTICE
    ? { text: `Flying ${where} instead saves about ${money(saves)} each way per person for your dates.`, tone: 'good' }
    : { text: 'No nearby airport was cheaper for your dates.', tone: 'neutral' }
}

// Without searches at other airports: what the fare history says they typically save
function nearbyFromHistory(trends: FlightTrends): FareFact | null {
  const options = (trends.options ?? []).filter((o) => o.avg_fare != null)
  if (!options.length) return null
  const best = options.filter((o) => (o.savings_each_way ?? 0) >= NOTICE)
    .sort((a, b) => (b.savings_each_way ?? 0) - (a.savings_each_way ?? 0))[0]
  if (!best) return { text: 'Nearby airports aren’t usually cheaper on this route.', tone: 'neutral' }
  const where = `${best.side === 'departure' ? 'from' : 'into'} ${best.airports.join('/')}`
  return { text: `Flying ${where} typically saves about ${money(best.savings_each_way)} each way.`, tone: 'good' }
}

export function fareFacts(trends: FlightTrends, offers: FlightOffers | undefined, travelers: number): FareFact[] {
  const facts = [compareWithTypical(trends, offers), nearbyFromSearches(offers, travelers) ?? nearbyFromHistory(trends)]
  if (trends.home?.limited_history) facts.push({ text: 'Few recent fares on this route, so “typical” is a rough guide.', tone: 'neutral' })
  return facts.filter((f): f is FareFact => f != null)
}
