import { describe, expect, it } from 'vitest'
import {
  barColor,
  statusBadgeClass,
  statusLabel,
  telemetrySourceBadgeClass,
  telemetrySourceLabel,
} from '@/utils/display'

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
    expect(statusBadgeClass('unknown')).toContain('status-badge-neutral')
    expect(statusBadgeClass('ERROR')).toContain('status-badge-danger')
    expect(statusBadgeClass('WARN')).toContain('status-badge-warning')
    expect(statusBadgeClass('running')).toContain('status-badge-info')
    expect(statusBadgeClass('pending')).toContain('status-badge-warning')
    expect(barColor(95)).toBe('bg-rose-600')
    expect(barColor(85)).toBe('bg-amber-500')
    expect(barColor(20)).toBe('bg-brand-600')
  })

  it('distinguishes real vs simulated telemetry sources', () => {
    expect(telemetrySourceLabel('local')).toBe('本机真实采集')
    expect(telemetrySourceLabel('password')).toBe('SSH采集/TCP探活')
    expect(telemetrySourceLabel('key')).toBe('SSH采集/TCP探活')
    expect(telemetrySourceLabel('simulated')).toBe('仿真数据')
    expect(telemetrySourceBadgeClass('local')).toContain('status-badge-success')
    expect(telemetrySourceBadgeClass('simulated')).toContain('status-badge-warning')
  })
})
