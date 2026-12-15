import { describe, expect, it } from 'vitest'
import { barColor, statusBadgeClass, statusLabel } from '@/utils/display'

describe('display helpers', () => {
  it('maps English status enums to Chinese labels', () => {
    expect(statusLabel('online')).toBe('在线')
    expect(statusLabel('unknown')).toBe('未知（采集失败）')
    expect(statusLabel('partial_failed')).toBe('部分失败')
    expect(statusLabel('firing')).toBe('触发中')
    expect(statusLabel('INFO')).toBe('信息')
    expect(statusLabel('WARN')).toBe('警告')
    expect(statusLabel('ERROR')).toBe('错误')
    expect(statusLabel('')).toBe('—')
    // Unknown enum values are shown verbatim rather than as an empty badge.
    expect(statusLabel('custom_state')).toBe('custom_state')
  })

  it('keeps the shared badge colours and bar thresholds', () => {
    expect(statusBadgeClass('unknown')).toContain('slate')
    expect(statusBadgeClass('ERROR')).toContain('rose')
    expect(statusBadgeClass('WARN')).toContain('amber')
    expect(statusBadgeClass('running')).toContain('brand')
    expect(statusBadgeClass('pending')).toContain('amber')
    expect(barColor(95)).toBe('bg-rose-500')
    expect(barColor(85)).toBe('bg-amber-400')
    expect(barColor(20)).toBe('bg-brand-400')
  })
})
