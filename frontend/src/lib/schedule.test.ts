import { describe, expect, it } from 'vitest'
import {
  addDays,
  byDay,
  dayKey,
  needsApproval,
  onDay,
  toLocalInput,
  weekStart,
  type ScheduleEntry,
} from './schedule'

const entry = (at: Date, status = 'scheduled', state: ScheduleEntry['status'] = 'planned') =>
  ({
    id: at.toISOString(),
    scheduled_at_utc: at.toISOString(),
    status: state,
    short: { status },
  }) as unknown as ScheduleEntry

describe('schedule dates', () => {
  it('starts weeks on Monday, in local time', () => {
    expect(dayKey(weekStart(new Date(2026, 11, 2, 15)))).toBe('2026-11-30') // Wednesday
    expect(dayKey(weekStart(new Date(2026, 11, 6, 23, 59)))).toBe('2026-11-30') // Sunday
    expect(dayKey(weekStart(new Date(2026, 11, 7, 0, 1)))).toBe('2026-12-07') // Monday
    expect(dayKey(addDays(new Date(2026, 11, 31), 1))).toBe('2027-01-01')
  })

  it('keeps the time of day when a post moves to another day', () => {
    const moved = onDay(new Date(2026, 11, 9), new Date(2026, 11, 7, 18, 30))
    expect(toLocalInput(moved)).toBe('2026-12-09T18:30')
  })

  it('groups posts by local day in time order', () => {
    const late = entry(new Date(2026, 11, 7, 20))
    const early = entry(new Date(2026, 11, 7, 9))
    const next = entry(new Date(2026, 11, 8, 12))
    const g = byDay([late, next, early])
    expect([...g.keys()]).toEqual(['2026-12-07', '2026-12-08'])
    expect(g.get('2026-12-07')).toEqual([early, late])
  })

  it('flags a planned post whose Short is no longer approved', () => {
    const at = new Date(2026, 11, 7, 9)
    expect(needsApproval(entry(at))).toBe(false)
    expect(needsApproval(entry(at, 'review'))).toBe(true)
    expect(needsApproval(entry(at, 'review', 'cancelled'))).toBe(false)
  })
})
