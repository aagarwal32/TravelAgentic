import { useState } from 'react'
import { money } from './format.ts'
import type { FlightTrends } from './types.ts'

// Categorical slots (dark steps of the dataviz reference palette), validated against the
// glass panel's surface (#131833): every adjacent pair clears CVD ΔE 8 and normal-vision
// ΔE 15, all ≥ 3:1 contrast. Fixed order: the home route is always slot 1.
const SLOTS = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181']
const SURFACE = '#131833'
const W = 340, H = 170, PAD = { left: 40, right: 40, top: 12, bottom: 26 }

type Series = NonNullable<FlightTrends['chart']>['series'][number]

// "From Indianapolis, IN (IND)" -> "IND"; the home route -> its first airport code or "Yours"
const code = (s: Series, home?: string) => s.home ? (home ?? 'Yours') : (s.label.match(/\(([A-Z]{3})/)?.[1] ?? s.label)
const name = (s: Series) => s.home ? 'Your route' : s.label.replace(/^(From|To) /, '')

// Average fare by quarter: one line per airport the agent weighed, price up the side
export function FareChart({ trends, homeCode }: { trends: FlightTrends; homeCode?: string }) {
  const chart = trends.chart
  const [hover, setHover] = useState<number | null>(null)
  if (!chart) return null
  const series = chart.series.slice(0, SLOTS.length)
  const values = series.flatMap((s) => s.values).filter((v): v is number => v != null)
  if (!values.length) return null
  const quarters = chart.x.map((x) => x.split(' ')[0])

  // A y-axis from a round number under the cheapest to one over the priciest
  const step = Math.max(25, Math.ceil((Math.max(...values) - Math.min(...values)) / 3 / 25) * 25)
  const lo = Math.max(0, Math.floor(Math.min(...values) / step) * step), hi = Math.ceil(Math.max(...values) / step) * step + (Math.max(...values) % step === 0 ? step : 0)
  const ticks = Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => lo + i * step)
  const x = (i: number) => PAD.left + (i * (W - PAD.left - PAD.right)) / (quarters.length - 1)
  const y = (v: number) => H - PAD.bottom - ((v - lo) / (hi - lo || 1)) * (H - PAD.top - PAD.bottom)

  // Line pieces between known values; a quarter without data leaves a gap
  const pieces = (vals: (number | null)[]) => {
    const out: string[] = []
    let run: string[] = []
    vals.forEach((v, i) => {
      if (v == null) { if (run.length > 1) out.push(run.join(' ')); run = []; return }
      run.push(`${run.length ? 'L' : 'M'}${x(i)},${y(v)}`)
    })
    if (run.length > 1) out.push(run.join(' '))
    return out
  }
  // End labels at each line's last value, nudged apart so they never overlap
  const ends = series.map((s, k) => {
    const i = s.values.map((v) => v != null).lastIndexOf(true)
    return { k, i, y: i >= 0 ? y(s.values[i]!) : 0 }
  }).filter((e) => e.i >= 0).sort((a, b) => a.y - b.y)
  for (let j = 1; j < ends.length; j++) ends[j].y = Math.max(ends[j].y, ends[j - 1].y + 11)

  return (
    <figure className="mt-4">
      <div className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full overflow-visible" role="img"
          aria-label={`Average fare by quarter, ${chart.years}, for ${series.map(name).join(', ')}`}
          onMouseLeave={() => setHover(null)}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} stroke="rgb(255 255 255 / 0.08)" />
              <text x={PAD.left - 6} y={y(t)} dy="0.32em" textAnchor="end" className="fill-slate-400 font-mono text-[9px]">{money(t)}</text>
            </g>
          ))}
          {quarters.map((q, i) => (
            <text key={q} x={x(i)} y={H - 8} textAnchor="middle" className="fill-slate-400 text-[9px]">{q}</text>
          ))}
          {hover != null && <line x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={H - PAD.bottom} stroke="rgb(255 255 255 / 0.25)" />}
          {series.map((s, k) => (
            <g key={s.label}>
              {pieces(s.values).map((d) => (
                <path key={d} d={d} fill="none" stroke={SLOTS[k]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              ))}
              {s.values.map((v, i) => v != null && (
                <circle key={i} cx={x(i)} cy={y(v)} r={hover === i ? 5 : 4} fill={SLOTS[k]} stroke={SURFACE} strokeWidth={2} />
              ))}
            </g>
          ))}
          {ends.map((e) => (
            <text key={e.k} x={x(e.i) + 8} y={e.y} dy="0.32em" className="fill-slate-200 font-mono text-[9px] font-semibold">
              {code(series[e.k], homeCode)}
            </text>
          ))}
          {/* Hover targets: a full-height band per quarter, wider than the marks */}
          {quarters.map((q, i) => (
            <rect key={q} x={x(i) - (W - PAD.left - PAD.right) / (quarters.length - 1) / 2} y={0}
              width={(W - PAD.left - PAD.right) / (quarters.length - 1)} height={H} fill="transparent"
              onMouseEnter={() => setHover(i)} />
          ))}
        </svg>
        {hover != null && (
          <div className="pointer-events-none absolute top-0 rounded-xl bg-slate-950/95 px-3 py-2 text-xs shadow-xl ring-1 ring-white/10"
            style={{ left: `${(x(hover) / W) * 100}%`, transform: `translateX(${hover >= quarters.length / 2 ? '-105%' : '5%'})` }}>
            <p className="mb-1 text-slate-400">{chart.x[hover]}</p>
            {series.map((s, k) => (
              <p key={s.label} className="flex items-center gap-2 whitespace-nowrap text-slate-200">
                <span className="h-0.5 w-3 rounded-full" style={{ background: SLOTS[k] }} />
                {code(s, homeCode)} <span className="ml-auto pl-3 font-mono">{money(s.values[hover])}</span>
              </p>
            ))}
          </div>
        )}
      </div>
      {series.length > 1 && (
        <figcaption className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-300">
          {series.map((s, k) => (
            <span key={s.label} className="flex items-center gap-1.5">
              <span className="h-0.5 w-4 rounded-full" style={{ background: SLOTS[k] }} />
              {name(s)}
            </span>
          ))}
        </figcaption>
      )}
      <table className="sr-only">
        <caption>Average each-way fare by quarter, {chart.years}</caption>
        <thead><tr><th>Route</th>{quarters.map((q) => <th key={q}>{q}</th>)}</tr></thead>
        <tbody>{series.map((s) => <tr key={s.label}><th>{name(s)}</th>{s.values.map((v, i) => <td key={i}>{money(v)}</td>)}</tr>)}</tbody>
      </table>
    </figure>
  )
}
