// Where saving a finished plan to Explore stands (plans.ts savePlan), shown above its results.
// A failed save leaves the plan on screen and offers a retry, which only saves: it never
// plans again or repeats a search.
export type SaveState = {
  generation: string // the finished run being saved (TripResponse.generation.id)
  status: 'saving' | 'saved' | 'failed' | 'unsaved' // unsaved: a reopened plan that was never saved
  planId?: string // once saved: its public id, for its page on Explore
  error?: string
}

export function PlanSave({ state, onSave, onView }: { state: SaveState; onSave: () => void; onView: (planId: string) => void }) {
  const button = (label: string, onClick: () => void) => (
    <button type="button" onClick={onClick}
      className="shrink-0 rounded-full border border-white/15 px-4 py-1.5 text-xs font-semibold text-slate-100 transition
        hover:border-emerald-300/50 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/50">
      {label}
    </button>
  )
  return (
    <div className="glass flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-2xl px-4 py-3 text-sm" data-save-status={state.status}>
      {state.status === 'saving' && (
        <p role="status" className="flex items-center gap-2 text-slate-300">
          <span aria-hidden className="size-2 animate-pulse rounded-full bg-sky-300" />
          Saving your plan to Explore…
        </p>
      )}
      {state.status === 'saved' && <>
        <p role="status" className="min-w-0 text-slate-300">
          <span className="font-medium text-emerald-200">Saved to Explore.</span> Anyone can view it there; your name and account aren’t shown.
        </p>
        {state.planId && button('View on Explore', () => onView(state.planId!))}
      </>}
      {state.status === 'failed' && <>
        <p role="alert" className="min-w-0 text-rose-200">
          {state.error || 'Couldn’t save your plan.'} Your plan is still here.
        </p>
        {button('Retry save', onSave)}
      </>}
      {state.status === 'unsaved' && <>
        <p className="min-w-0 text-slate-300">This plan isn’t on Explore yet. Saving shares it publicly, without your name or account.</p>
        {button('Save plan', onSave)}
      </>}
    </div>
  )
}
