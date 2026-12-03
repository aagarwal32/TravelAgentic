// The TravelAgentic mark: an upright rolling suitcase (the app plans whole trips, not just
// flights) with a four-point sparkle, the agent, cut out of it. The sparkle is a hole
// (even-odd fill), so whatever is behind the logo shows through. public/favicon.svg is the
// same drawing.
const CASE = 'M8.8 7.5H15.2A2.8 2.8 0 0 1 18 10.3V18A2.8 2.8 0 0 1 15.2 20.8H8.8A2.8 2.8 0 0 1 6 18V10.3A2.8 2.8 0 0 1 8.8 7.5Z'
const SPARKLE = 'M12 10.2Q12.5 13.65 15.8 14.15Q12.5 14.65 12 18.1Q11.5 14.65 8.2 14.15Q11.5 13.65 12 10.2Z'
const WHEELS = 'M7.5 20.8A1.3 1.3 0 0 0 10.1 20.8ZM13.9 20.8A1.3 1.3 0 0 0 16.5 20.8Z'
const HANDLE = 'M8.9 7.5V5.2A1.1 1.1 0 0 1 10 4.1H14A1.1 1.1 0 0 1 15.1 5.2V7.5'

export function Logo({ className }: { className?: string }) {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className={className}>
      <path d={HANDLE} fill="none" stroke="currentColor" strokeWidth="0.95" strokeLinecap="round" />
      <path d={`${CASE}${SPARKLE}`} fill="currentColor" fillRule="evenodd" />
      {/* Wheels: half circles under the case */}
      <path d={WHEELS} fill="currentColor" />
    </svg>
  )
}
