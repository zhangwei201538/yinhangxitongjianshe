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
    return 'bg-emerald-500/15 text-emerald-300 border border-emerald-400/40'
  }
  if (['warning', 'partial_failed', 'acknowledged', 'warn'].includes(normalized)) {
    return 'bg-amber-500/15 text-amber-300 border border-amber-400/40'
  }
  if (normalized === 'running') {
    return 'bg-brand-500/15 text-brand-300 border border-brand-400/40'
  }
  if (normalized === 'pending') {
    return 'bg-amber-400/10 text-amber-200 border border-amber-400/30'
  }
  if (['critical', 'firing', 'failed', 'error'].includes(normalized)) {
    return 'bg-rose-500/20 text-rose-300 border border-rose-400/50'
  }
  if (normalized === 'unknown') {
    return 'bg-slate-500/15 text-slate-300 border border-slate-400/40'
  }
  return 'bg-slate-600/20 text-slate-400 border border-slate-500/40'
}

/** Tailwind bar color for a usage percentage (0-100). */
export function barColor(value: number): string {
  if (value >= 90) return 'bg-rose-500'
  if (value >= 80) return 'bg-amber-400'
  return 'bg-brand-400'
}

/** Whether the current session may execute commands / SSH on this asset. */
export function canExecOn(asset: { auth_type: string }, isOperator: boolean, isAdmin: boolean): boolean {
  if (!isOperator) return false
  if (asset.auth_type === 'local' && !isAdmin) return false
  return true
}
