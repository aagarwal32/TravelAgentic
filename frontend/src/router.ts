import { useEffect, useState } from 'react'

// The app's pages and their URLs. Vite serves index.html for every path (SPA fallback),
// so /explore or /account can be opened or refreshed directly.
export type Page = 'agent' | 'explore' | 'account' | 'login'
const PATHS: Record<Page, string> = { agent: '/', explore: '/explore', account: '/account', login: '/login' }

const fromPath = (path: string): Page =>
  (Object.entries(PATHS).find(([, p]) => p === path.replace(/\/+$/, '') || (p === '/' && path === '/'))?.[0] as Page) ?? 'agent'

// The current page and a way to go to another, kept in step with the URL and the back button
export function usePage(): [Page, (page: Page) => void] {
  const [page, setPage] = useState<Page>(() => fromPath(location.pathname))
  useEffect(() => {
    const back = () => setPage(fromPath(location.pathname))
    addEventListener('popstate', back)
    return () => removeEventListener('popstate', back)
  }, [])
  const go = (next: Page) => {
    if (location.pathname !== PATHS[next]) history.pushState(null, '', PATHS[next])
    setPage(next)
    scrollTo({ top: 0 })
  }
  return [page, go]
}
