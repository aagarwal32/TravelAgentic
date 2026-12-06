import { useEffect, useState } from 'react'

// The app's pages and their URLs. Vite serves index.html for every path (SPA fallback),
// so /explore or /account can be opened or refreshed directly.
export type Page = 'agent' | 'explore' | 'account' | 'login'
const PATHS: Record<Page, string> = { agent: '/', explore: '/explore', account: '/account', login: '/login' }
// A saved plan's own page on Explore: /explore/<plan id>
const PLAN_PATH = /^\/explore\/([0-9A-Za-z-]{1,64})\/?$/

type Route = { page: Page; plan: string | null }

const fromPath = (path: string): Route => {
  const plan = PLAN_PATH.exec(path)?.[1]
  if (plan) return { page: 'explore', plan }
  const trimmed = path.replace(/\/+$/, '') || '/'
  const page = (Object.keys(PATHS) as Page[]).find((p) => PATHS[p] === trimmed) ?? 'agent'
  return { page, plan: null }
}

const pathOf = ({ page, plan }: Route) => (page === 'explore' && plan ? `/explore/${encodeURIComponent(plan)}` : PATHS[page])

// The current page (and on Explore, the saved plan open, if any) and a way to go to another,
// kept in step with the URL and the back button
export function usePage(): [Page, (page: Page, plan?: string | null) => void, string | null] {
  const [route, setRoute] = useState<Route>(() => fromPath(location.pathname))
  useEffect(() => {
    const back = () => setRoute(fromPath(location.pathname))
    addEventListener('popstate', back)
    return () => removeEventListener('popstate', back)
  }, [])
  const go = (page: Page, plan: string | null = null) => {
    const next: Route = { page, plan: page === 'explore' ? plan : null }
    const path = pathOf(next)
    if (location.pathname !== path) history.pushState(null, '', path)
    setRoute(next)
    scrollTo({ top: 0 })
  }
  return [route.page, go, route.plan]
}
