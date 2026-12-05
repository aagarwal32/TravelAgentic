import { motion } from 'motion/react'
import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

// A dialog over the whole page: a dimmed backdrop (clicking it closes), Esc closes, and focus
// moves into the dialog and back to where it was when it closes. Rendered in <body> so the
// chat panel's scrolling and clipping don't affect it. The hotel card ignores clicks and Esc
// inside a dialog (see HotelCard), so closing one doesn't also deselect the hotel.
export function Modal({ label, onClose, children, onKeyDown, wide }: {
  label: string; onClose: () => void; children: ReactNode
  onKeyDown?: (e: KeyboardEvent) => void // extra keys, like ← and → in the photo viewer
  wide?: boolean
}) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    box.current?.focus()
    return () => before?.focus?.()
  }, [])
  return createPortal(
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.15 }}
      data-modal className="fixed inset-0 z-50 grid place-items-center bg-slate-950/75 p-4 backdrop-blur-sm"
      // React passes events up through the portal to the hotel card; they stop here
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div ref={box} role="dialog" aria-modal="true" aria-label={label} tabIndex={-1}
        onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose() } else onKeyDown?.(e) }}
        className={`glass relative max-h-[90dvh] w-full overflow-y-auto rounded-3xl p-5 outline-none [scrollbar-width:thin] ${wide ? 'max-w-4xl' : 'max-w-lg'}`}>
        <button type="button" onClick={onClose} aria-label="Close"
          className="absolute top-3 right-3 z-10 grid size-8 place-items-center rounded-full bg-slate-950/60 text-slate-200 ring-1 ring-white/15 transition
            hover:bg-slate-950/80 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60">
          <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
            <path d="M6 6l8 8M14 6l-8 8" />
          </svg>
        </button>
        {children}
      </div>
    </motion.div>,
    document.body,
  )
}

// A round ‹ or › button, for stepping through photos
export function ArrowButton({ dir, onClick, label, className = '' }: {
  dir: 'prev' | 'next'; onClick: () => void; label: string; className?: string
}) {
  return (
    <button type="button" onClick={onClick} aria-label={label}
      className={`grid size-9 place-items-center rounded-full bg-slate-950/70 text-white ring-1 ring-white/20 backdrop-blur transition
        hover:bg-slate-950/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60 disabled:opacity-0 ${className}`}>
      <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d={dir === 'prev' ? 'M12.5 5 7.5 10l5 5' : 'M7.5 5l5 5-5 5'} />
      </svg>
    </button>
  )
}
