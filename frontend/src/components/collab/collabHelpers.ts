import {
  BookOpenCheck,
  CheckCircle2,
  ExternalLink,
  Send,
} from '@lucide/vue'
export { BookOpenCheck, CheckCircle2, ExternalLink, Send }

export type CollabStatus = 'open' | 'investigating' | 'resolved'

export function severityMeta(severity: string): { label: string; tone: 'danger' | 'warning' | 'info' } {
  const norm = (severity || '').toLowerCase()
  if (norm === 'critical') return { label: '严重 P1', tone: 'danger' }
  if (norm === 'warning') return { label: '告警 P2', tone: 'warning' }
  return { label: '提示 P3', tone: 'info' }
}

export function statusMeta(status: string): { label: string; tone: 'danger' | 'warning' | 'success' } {
  const norm = (status || '').toLowerCase()
  if (norm === 'resolved') return { label: '已解决', tone: 'success' }
  if (norm === 'investigating') return { label: '排查中', tone: 'warning' }
  return { label: '待排查', tone: 'danger' }
}
