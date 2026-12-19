import { escapeHtml, toFiniteNumber } from '@/utils/escapeHtml'

interface TopologyTooltipParams {
  dataType?: string
  data?: {
    name?: unknown
    status?: unknown
    ip?: unknown
    value?: unknown
    category?: number
  }
}

interface HeatmapTooltipParams {
  value?: [number, number, unknown]
}

interface HeatmapLike {
  hosts?: string[]
  metrics?: string[]
}

/** 状态文案：unknown 表示远程采集失败，避免直接显示英文大写 UNKNOWN。 */
const STATUS_TEXT: Record<string, string> = {
  unknown: '未知（采集失败）',
}

function themeModifier(theme: 'light' | 'dark'): 'is-dark' | 'is-light' {
  return theme === 'dark' ? 'is-dark' : 'is-light'
}

/** Topology node tooltip. Every backend-derived string is HTML-escaped and styled via CSS classes (CSP-safe). */
export function topologyTooltip(params: TopologyTooltipParams, theme: 'light' | 'dark' = 'light'): string {
  if (params.dataType !== 'node' || !params.data) return ''
  const d = params.data
  const mod = themeModifier(theme)
  const hint = d.category === 2 ? `<div class="chart-tip-hint ${mod}">点击查看节点时序监控 →</div>` : ''
  const rawStatus = String(d.status ?? 'online')
  const statusText = STATUS_TEXT[rawStatus] ?? rawStatus.toUpperCase()
  return `<div class="chart-tip-title ${mod}">${escapeHtml(d.name)}</div>
          <div>状态: <b>${escapeHtml(statusText)}</b></div>
          ${d.ip ? `<div>IP: ${escapeHtml(d.ip)}</div>` : ''}
          <div>指标: ${escapeHtml(d.value || '-')}</div>${hint}`
}

/** Heatmap cell tooltip. Host/metric are escaped; the numeric value is coerced and styled via CSS classes. */
export function heatmapTooltip(
  p: HeatmapTooltipParams,
  heatmap: HeatmapLike,
  theme: 'light' | 'dark' = 'light',
): string {
  const value = p.value ?? [0, 0, 0]
  const host = heatmap.hosts?.[Number(value[1])] ?? '-'
  const metric = heatmap.metrics?.[Number(value[0])] ?? '-'
  const numeric = toFiniteNumber(value[2])
  const mod = themeModifier(theme)
  return `<b>${escapeHtml(host)}</b><br/>${escapeHtml(metric)}: <span class="chart-tip-value ${mod}">${escapeHtml(numeric)}%</span>`
}
