import { useCallback, useEffect, useState } from 'react'

const UP_KEYS = new Set(['ArrowUp', 'PageUp', 'Home'])

// Keep a scroll box at its bottom while its content grows (the agent's comments, a streamed
// reply), the way a chat follows new messages. Growth is seen with a ResizeObserver on
// `content`, so every kind counts: a new line, text wrapping, a status line appearing.
// Only the reader stops it: scrolling up with the wheel, a touch drag or a key. The scroll
// position alone can't tell: content shrinking (one card swapping for another) also moves
// it up, and that used to switch following off by mistake. Reaching the bottom again
// resumes it.
//
// It takes the elements, not refs: a ref doesn't say when its element mounts, so a box that
// appeared after following switched on (the chat panel replacing the start screen) was
// never watched. Pass `useElement()`'s setter as the element's `ref`.
export function useFollowBottom(box: HTMLElement | null, inner: HTMLElement | null, enabled: boolean) {
  useEffect(() => {
    if (!enabled || !box || !inner) return
    const smooth = !matchMedia('(prefers-reduced-motion: reduce)').matches
    let following = true
    const nearBottom = () => box.scrollHeight - box.scrollTop - box.clientHeight < 40
    const follow = () => {
      if (following && !nearBottom()) box.scrollTo({ top: box.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
    }
    const stop = () => { if (box.scrollHeight > box.clientHeight) following = false }
    const onWheel = (e: WheelEvent) => { if (e.deltaY < 0) stop() }
    const onKey = (e: KeyboardEvent) => { if (UP_KEYS.has(e.key)) stop() }
    const onScroll = () => { if (!following && nearBottom()) following = true }
    const observer = new ResizeObserver(follow)
    observer.observe(inner)
    box.addEventListener('wheel', onWheel, { passive: true })
    box.addEventListener('touchmove', stop, { passive: true })
    box.addEventListener('keydown', onKey)
    box.addEventListener('scroll', onScroll, { passive: true })
    follow()
    return () => {
      observer.disconnect()
      box.removeEventListener('wheel', onWheel)
      box.removeEventListener('touchmove', stop)
      box.removeEventListener('keydown', onKey)
      box.removeEventListener('scroll', onScroll)
    }
  }, [box, inner, enabled])
}

// An element held in state, with a stable callback ref to pass as `ref`
export function useElement<T extends HTMLElement>(): [T | null, (el: T | null) => void] {
  const [el, setEl] = useState<T | null>(null)
  return [el, useCallback((next: T | null) => setEl(next), [])]
}
