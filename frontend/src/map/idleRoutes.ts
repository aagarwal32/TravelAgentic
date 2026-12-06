import type { LngLat } from './geo.ts'

// The example trips typed into the empty query box (Tab fills one in), each with the route the
// idle globe draws behind it while it's on screen: a hint of how the agent works. Positions are
// fixed here (no lookups). `stops`: indexes into `points` where the route pauses, like a
// connection; `drive`: drawn dashed. A single point only pulses (no starting city).
export type IdleRoute = { text: string; points: LngLat[]; stops?: number[]; drive?: boolean }

export const EXAMPLES: IdleRoute[] = [
  { text: 'Chicago to Austin, Feb 12–16, $1,500', points: [[-87.63, 41.88], [-97.74, 30.27]] },
  { text: 'Road trip Atlanta → Nashville in January', points: [[-84.39, 33.75], [-86.78, 36.16]], drive: true },
  { text: 'NYC for a weekend near Central Park', points: [[-73.97, 40.78]] },
  // Now and then a connection: Seattle to Denver through Salt Lake City
  { text: 'Seattle to Denver in March, 2 people', points: [[-122.33, 47.61], [-111.89, 40.76], [-104.99, 39.74]], stops: [1] },
]

// The animation's clock, in ms: the first pulse, then the line draws (all legs together take
// DRAW_MS), pausing STOP_MS after each connection; a circle pulses as the line reaches each point
export const IDLE_TIMING = { start: 250, draw: 1700, stop: 650, pulse: 1300 }

// Where the animation is `elapsed` ms in: how much of each leg is drawn (0 to 1, eased), and
// when each circle pulses ([point index, ms]). A lone city pulses twice and draws nothing.
export function idleTimeline(route: Pick<IdleRoute, 'points' | 'stops'>, elapsed: number) {
  const { start, draw, stop } = IDLE_TIMING
  const legs = route.points.length - 1
  if (legs < 1) return { drawn: [] as number[], pulses: [[0, 0], [0, start + draw]] as [number, number][], end: start + draw + IDLE_TIMING.pulse }
  const legMs = draw / legs
  const starts = Array.from({ length: legs }, (_, k) => start + k * legMs + (route.stops ?? []).filter((s) => s <= k).length * stop)
  const drawn = starts.map((t0) => {
    const t = Math.min(1, Math.max(0, (elapsed - t0) / legMs))
    return 1 - (1 - t) ** 2
  })
  const pulses: [number, number][] = route.points.map((_, k) => [k, k === 0 ? 0 : starts[k - 1] + legMs])
  return { drawn, pulses, end: pulses[pulses.length - 1][1] + IDLE_TIMING.pulse }
}
