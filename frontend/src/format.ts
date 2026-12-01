export const money = (n: number | null | undefined, cents = false) =>
  n == null ? '—' : n.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: cents ? 2 : 0 })

// "2027-02-12" -> "Fri, Feb 12" (read as a calendar date, not shifted by time zone)
export const day = (iso?: string | null) => !iso ? '—'
  : new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })

// Flight times are local to each airport, so read the clock time straight from the string
export const clock = (iso: string) => {
  const [h, m] = iso.slice(11, 16).split(':').map(Number)
  return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')}${h < 12 ? 'a' : 'p'}`
}

export const duration = (min: number) => `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, '0')}m`

export const nextDay = (a: string, b: string) => b.slice(0, 10) > a.slice(0, 10)

// "2027-03-01".."2027-03-31" -> "Mar 1–31"; across months "Mar 28 – Apr 3"
export const dayRange = (a: string, b: string) => {
  const md = (iso: string) => new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
  return a.slice(0, 7) === b.slice(0, 7) ? `${md(a)}–${Number(b.slice(8, 10))}` : `${md(a)} – ${md(b)}`
}
