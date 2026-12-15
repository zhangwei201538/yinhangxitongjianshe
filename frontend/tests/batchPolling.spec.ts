import { describe, expect, it } from 'vitest'
import {
  backoffDelay,
  DETAIL_POLL_TIMEOUT_MS,
  isDeadlineExceeded,
  isTerminalStatus,
} from '@/utils/batchPolling'

describe('batch status polling', () => {
  it('recognises every backend terminal status', () => {
    expect(isTerminalStatus('completed')).toBe(true)
    expect(isTerminalStatus('partial_failed')).toBe(true)
    expect(isTerminalStatus('failed')).toBe(true)
    expect(isTerminalStatus('running')).toBe(false)
    expect(isTerminalStatus('pending')).toBe(false)
  })

  it('backs off exponentially and caps at 5 seconds', () => {
    expect(backoffDelay(0)).toBe(500)
    expect(backoffDelay(1)).toBe(750)
    expect(backoffDelay(2)).toBe(1125)
    expect(backoffDelay(3)).toBe(1688)
    expect(backoffDelay(4)).toBe(2531)
    expect(backoffDelay(5)).toBe(3797)
    expect(backoffDelay(6)).toBe(5000)
    expect(backoffDelay(20)).toBe(5000)
  })

  it('enforces the total polling deadline', () => {
    expect(DETAIL_POLL_TIMEOUT_MS).toBe(300000)
    expect(isDeadlineExceeded(1000, 999)).toBe(false)
    expect(isDeadlineExceeded(1000, 1000)).toBe(true)
  })
})
