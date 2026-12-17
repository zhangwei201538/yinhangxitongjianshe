/** Shared display helpers previously duplicated across views. */

const STATUS_LABELS: Record<string, string> = {
  online: '在线',
  warning: '警告',
  critical: '严重',
  offline: '离线',
  unknown: '未知（采集失败）',
  completed: '已完成',
  partial_failed: '部分失败',
  failed: '失败',
  pending: '排队中',
  running: '执行中',
  success: '成功',
  resolved: '已恢复',
  acknowledged: '已确认',
  firing: '触发中',
  info: '信息',
  INFO: '信息',
  WARN: '警告',
  ERROR: '错误',
  DEBUG: '调试',
  up: '运行中',
  down: '已停止',
}

/** Human-readable (Chinese) label for English status enums used in lists. */
export function statusLabel(status: string): string {
  if (!status) return '—'
  const key = status.trim()
  return STATUS_LABELS[key] ?? STATUS_LABELS[key.toLowerCase()] ?? STATUS_LABELS[key.toUpperCase()] ?? key
}

/** Tailwind badge classes for asset/job/alert status values. */
export function statusBadgeClass(status: string): string {
  const normalized = (status || '').trim().toLowerCase()
  if (['online', 'completed', 'success', 'resolved', 'info'].includes(normalized)) {
    return 'status-badge status-badge-success'
  }
  if (['warning', 'partial_failed', 'acknowledged', 'warn', 'pending'].includes(normalized)) {
    return 'status-badge status-badge-warning'
  }
  if (normalized === 'running') {
    return 'status-badge status-badge-info'
  }
  if (['critical', 'firing', 'failed', 'error'].includes(normalized)) {
    return 'status-badge status-badge-danger'
  }
  return 'status-badge status-badge-neutral'
}

/** Tailwind bar color for a usage percentage (0-100). */
export function barColor(value: number): string {
  if (value >= 90) return 'bg-rose-600'
  if (value >= 80) return 'bg-amber-500'
  return 'bg-brand-600'
}

/** Whether the current session may execute commands / SSH on this asset. */
export function canExecOn(asset: { auth_type: string }, isOperator: boolean, isAdmin: boolean): boolean {
  if (!isOperator) return false
  if (asset.auth_type === 'local' && !isAdmin) return false
  return true
}

/** Human-readable telemetry source label so simulated metrics are never confused with real hosts. */
export function telemetrySourceLabel(authType: string): string {
  if (authType === 'local') return '本机真实采集'
  if (authType === 'password' || authType === 'key') return 'SSH采集/TCP探活'
  return '仿真数据'
}

export function telemetrySourceBadgeClass(authType: string): string {
  if (authType === 'local') return 'status-badge status-badge-success'
  if (authType === 'password' || authType === 'key') return 'status-badge status-badge-info'
  return 'status-badge status-badge-warning'
}
