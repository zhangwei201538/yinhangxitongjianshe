import { describe, expect, it } from 'vitest'
import { fmtTime, fmtTimeShort, normalizeIso, timeZoneLabel } from '@/utils/time'
import { useLatestRequest } from '@/composables/usePolling'

describe('timezone conversion', () => {
  it('treats backend naive datetimes as UTC', () => {
    expect(normalizeIso('2026-12-03T09:00:00')).toBe('2026-12-03T09:00:00Z')
    expect(normalizeIso('2026-12-03T09:00:00Z')).toBe('2026-12-03T09:00:00Z')
    expect(normalizeIso('2026-12-03T09:00:00+08:00')).toBe('2026-12-03T09:00:00+08:00')
  })

  it('formats local wall-clock time with a stable layout', () => {
    expect(fmtTime('2026-12-03T09:00:00')).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
    expect(fmtTimeShort('2026-12-03T09:00:00')).toMatch(/^\d{2}:\d{2}:\d{2}$/)
    // Legacy chart labels are already short.
    expect(fmtTimeShort('09:00:00')).toBe('09:00:00')
    expect(fmtTime(null)).toBe('-')
    expect(timeZoneLabel().length).toBeGreaterThan(0)
  })
})

describe('latest-request guard', () => {
  it('only accepts the newest response token', () => {
    const latest = useLatestRequest()
    const first = latest.begin()
    const second = latest.begin()
    expect(latest.isCurrent(first)).toBe(false)
    expect(latest.isCurrent(second)).toBe(true)
  })
})
