// Self-check for the calendar's date math. Run: node src/dates.check.ts
import assert from 'node:assert/strict'
import { addDays, addMonths, isoDate, monthStart, sameDayInMonth } from './dates.ts'

// Local dates, never shifted to UTC: late evening stays on the same day
assert.equal(isoDate(new Date(2027, 2, 12, 23, 30)), '2027-03-12')
assert.equal(addDays('2027-02-28', 1), '2027-03-01')
assert.equal(addDays('2028-02-28', 1), '2028-02-29') // leap year
assert.equal(addDays('2027-01-01', -1), '2026-12-31')
// Daylight saving changes don't skip or repeat a day
assert.equal(addDays('2027-03-13', 1), '2027-03-14')
assert.equal(addDays('2027-11-06', 1), '2027-11-07')
assert.equal(monthStart('2027-03-12'), '2027-03-01')
assert.equal(addMonths('2027-12-01', 1), '2028-01-01')
// Page Up/Down from the 31st lands on the shorter month's last day
assert.equal(sameDayInMonth('2027-01-31', 1), '2027-02-28')
assert.equal(sameDayInMonth('2027-03-31', -1), '2027-02-28')
assert.equal(sameDayInMonth('2027-05-15', 1), '2027-06-15')
console.log('calendar dates ok')
