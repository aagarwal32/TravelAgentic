// Calendar date helpers. Dates are 'YYYY-MM-DD' strings in local time, the shape the backend takes. They're built
// from year/month/day numbers, never through toISOString(), which would shift them to UTC.
export const pad = (n: number) => String(n).padStart(2, '0')
export const isoDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
export const parse = (s: string) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d) }
export const addDays = (s: string, n: number) => { const d = parse(s); d.setDate(d.getDate() + n); return isoDate(d) }
export const monthStart = (s: string) => s.slice(0, 8) + '01'
export const addMonths = (first: string, n: number) => { const d = parse(first); d.setMonth(d.getMonth() + n); return isoDate(d) }

// Airlines sell about a year ahead, so the calendar stops there
export const MONTHS_AHEAD = 12
export const WEEKDAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']
export const monthName = (first: string) => parse(first).toLocaleDateString('en-US', { month: 'long', year: 'numeric' })
export const longName = (s: string) => parse(s).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })
export const shortName = (s: string) => parse(s).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })


// The same day in another month, or that month's last day when it's shorter (Jan 31 -> Feb 28)
export const sameDayInMonth = (s: string, n: number) => {
  const d = parse(s)
  const last = new Date(d.getFullYear(), d.getMonth() + n + 1, 0).getDate()
  return isoDate(new Date(d.getFullYear(), d.getMonth() + n, Math.min(d.getDate(), last)))
}
