import { useEffect, useState } from 'react'

// The map's look: Mapbox Standard's day or night light preset. "auto" follows the time of
// day in the US (the app only plans US trips), using US Central time as the middle of it.
export type MapTheme = 'auto' | 'light' | 'dark'
export type Preset = 'day' | 'night'

const KEY = 'travelagentic.mapTheme'
export const DAY_START_HOUR = 7, NIGHT_START_HOUR = 19 // Central time

export function usPreset(now = new Date()): Preset {
  const hour = Number(new Intl.DateTimeFormat('en-US', { hour: 'numeric', hourCycle: 'h23', timeZone: 'America/Chicago' }).format(now))
  return hour >= DAY_START_HOUR && hour < NIGHT_START_HOUR ? 'day' : 'night'
}

export const presetFor = (theme: MapTheme, now = new Date()): Preset =>
  theme === 'light' ? 'day' : theme === 'dark' ? 'night' : usPreset(now)

// The viewer's choice, kept in this browser (it can be unavailable, e.g. private mode)
export function useMapTheme(): [MapTheme, (theme: MapTheme) => void, Preset] {
  const [theme, setTheme] = useState<MapTheme>(() => {
    try {
      const saved = localStorage.getItem(KEY)
      return saved === 'light' || saved === 'dark' ? saved : 'auto'
    } catch { return 'auto' }
  })
  const [preset, setPreset] = useState<Preset>(() => presetFor(theme))
  useEffect(() => {
    const update = () => setPreset(presetFor(theme))
    update()
    if (theme !== 'auto') return
    const timer = setInterval(update, 5 * 60 * 1000) // catch sunrise and sunset in the US
    return () => clearInterval(timer)
  }, [theme])
  const choose = (next: MapTheme) => {
    setTheme(next)
    try { if (next === 'auto') localStorage.removeItem(KEY); else localStorage.setItem(KEY, next) } catch { /* not saved */ }
  }
  return [theme, choose, preset]
}
