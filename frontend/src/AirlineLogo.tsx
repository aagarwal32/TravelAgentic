import { useState } from 'react'

// An airline's symbol (its tail logo, from the flight provider), or its initials without one
export function AirlineLogo({ name, url, size = 'size-8' }: { name: string; url?: string; size?: string }) {
  const [failed, setFailed] = useState(false)
  if (url && !failed) {
    return <img src={url} alt={name} title={name} loading="lazy" onError={() => setFailed(true)}
      className={`${size} shrink-0 rounded-lg bg-paper object-contain p-1 ring-1 ring-white/10 light:ring-ink/10`} />
  }
  const initials = name.split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase()
  return <span title={name} aria-label={name} role="img"
    className={`${size} grid shrink-0 place-items-center rounded-lg bg-white/10 text-[10px] font-semibold text-slate-200 ring-1 ring-white/10 light:bg-[#e2e8f0] light:text-[#334155]`}>{initials}</span>
}
