import { useEffect, useMemo, useRef, useState } from 'react'
import { prefersReducedMotion } from '../map/geo.ts'
import { dwell, replayAll, type Item } from './reduce.ts'

// Plays the live items one at a time, each on screen for its dwell time, however fast the
// backend sent them. `complete` means the request is over (results or an error), so once
// the last item has had its time, playback is finished and the results can show.
// Skip (or reduced motion) jumps to the end; speed 2 halves every wait.
export function usePlayback(items: Item[], complete: boolean) {
  const [played, setPlayed] = useState(0) // items applied; items.length + 1 = the last one's time is up
  const [skipped, setSkipped] = useState(false)
  const [speed, setSpeed] = useState(1)
  // When the item on screen has had its time. A ref, so items arriving don't restart it.
  const nextAt = useRef(0)

  // A new run starts with no items: start over (state adjusted during render, not in an effect)
  if (items.length === 0 && (played !== 0 || skipped)) {
    setPlayed(0)
    setSkipped(false)
  }
  const instant = skipped || prefersReducedMotion()
  const shown = instant ? items.length + (complete ? 1 : 0) : played

  useEffect(() => {
    // Wait for more items, unless the request is over and the last one needs its time
    if (instant || played > items.length || (played === items.length && !complete)) return
    const timer = setTimeout(() => {
      // Show the next item (or end the last one's time) and start its own dwell
      nextAt.current = performance.now() + (played < items.length ? dwell(items[played]) / speed : 0)
      setPlayed((n) => n + 1)
    }, played === 0 ? 0 : Math.max(0, nextAt.current - performance.now()))
    return () => clearTimeout(timer)
  }, [played, items, complete, instant, speed])

  const state = useMemo(() => replayAll(items.slice(0, Math.min(shown, items.length))), [items, shown])
  const active = items.length > 0
  const finished = complete && (!active || shown > items.length)
  // Waiting on the backend: every item so far has played and the request is still running
  const waiting = active && !complete && shown >= items.length
  return { state, active, playing: active && !finished, finished, waiting, speed,
    skip: () => setSkipped(true), toggleSpeed: () => setSpeed((s) => (s === 1 ? 2 : 1)) }
}

export type Playback = ReturnType<typeof usePlayback>
