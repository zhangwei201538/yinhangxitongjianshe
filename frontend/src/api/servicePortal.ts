import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export interface PortalServiceHealth {
  id: string
  code: string
  product_line: string
  service_name: string
  tier?: string
  tier_label?: string
  status: 'green' | 'yellow' | 'red' | 'unknown' | string
  health_label: string
  sla_target_pct: number | null
  sla_30d_pct: number | null
  sla_status: string
  sla_reason: string
  summary: string
  updated_at?: string | null
}

export interface PortalMaintenanceWindow {
  id: string
  code: string
  title: string
  product_line: string
  affected_channels: string[]
  affected_applications: string[]
  starts_at: string
  ends_at: string
  impact_level: string
  status: string
}

export interface PortalProgressNode {
  id: number
  node_key: string
  sequence: number
  name: string
  status: 'pending' | 'in_progress' | 'completed' | 'rejected' | string
  actor_username?: string
  comment?: string
}

export interface PortalServiceRequestItem {
  id: string
  request_no: string
  title: string
  reason: string
  request_type: 'environment' | 'permission' | 'release_window' | string
  request_type_label: string
  application_id: number | null
  application_code: string
  application_name: string
  environment: string
  permission_name: string
  planned_start: string | null
  planned_end: string | null
  priority: string
  status: 'pending' | 'in_progress' | 'completed' | 'rejected' | string
  requester: string
  progress: PortalProgressNode[]
  current_node_id: number | null
  created_at: string
}

export interface PortalServiceRequestCreatePayload {
  request_type: 'environment' | 'permission' | 'release_window'
  title: string
  reason: string
  application_id?: number
  application_code?: string
  environment?: string
  permission_name?: string
  planned_start?: string
  planned_end?: string
  priority?: 'low' | 'medium' | 'high'
}

interface BackendPortalSla {
  target_sla_pct?: number | null
  actual_sla_pct?: number | null
  status?: string
  data_available?: boolean
  reason?: string
}

interface BackendPortalAppHealth {
  id: number
  code?: string
  name?: string
  tier?: string
  tier_label?: string
  product_line?: string
  health?: string
  health_label?: string
  health_reasons?: Array<{ kind?: string; severity?: string; ref?: string; message?: string }>
}

interface BackendPortalTierGroup {
  tier?: string
  tier_label?: string
  health?: string
  health_label?: string
  applications?: BackendPortalAppHealth[]
  sla?: BackendPortalSla
}

interface BackendPortalProductLine {
  product_line?: string
  department?: string
  health?: string
  status?: string
  health_label?: string
  system_tiers?: BackendPortalTierGroup[]
  tiers?: BackendPortalTierGroup[]
  sla?: BackendPortalSla
}

interface BackendPortalStatusPage {
  generated_at?: string | null
  product_lines?: BackendPortalProductLine[]
  sla?: BackendPortalSla
}

interface BackendPortalMaintenance {
  id: number | string
  code?: string
  title?: string
  starts_at?: string
  ends_at?: string
  affected_channels?: string[]
  affected_applications?: string[]
  impact_level?: string
  status?: string
}

interface BackendPortalProgressNode {
  id: number
  node_key?: string
  sequence?: number
  name?: string
  status?: string
  actor_username?: string
  comment?: string
}

interface BackendPortalServiceRequest {
  id: number | string
  request_no?: string
  request_type?: string
  request_type_label?: string
  title?: string
  reason?: string
  application_id?: number | null
  application_code?: string
  application_name?: string
  environment?: string
  permission_name?: string
  planned_start?: string | null
  planned_end?: string | null
  priority?: string
  status?: string
  requester_username?: string
  progress?: BackendPortalProgressNode[]
  current_node_id?: number | null
  created_at?: string
}

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
}

function defaultHealthLabel(health: string): string {
  if (health === 'green') return '正常'
  if (health === 'yellow') return '关注'
  if (health === 'red') return '故障'
  return '待采集'
}

function toIsoDateTime(raw?: string): string | undefined {
  const trimmed = (raw || '').trim()
  if (!trimmed) return undefined
  if (/(?:Z|[+-]\d{2}:\d{2})$/i.test(trimmed)) return trimmed
  const parsed = new Date(trimmed)
  return Number.isNaN(parsed.getTime()) ? trimmed : parsed.toISOString()
}

function mapPortalRequest(raw: BackendPortalServiceRequest): PortalServiceRequestItem {
  const progress: PortalProgressNode[] = Array.isArray(raw.progress)
    ? raw.progress.map((node, idx) => ({
        id: Number(node.id ?? idx + 1),
        node_key: String(node.node_key || ''),
        sequence: Number(node.sequence ?? idx + 1),
        name: String(node.name || node.node_key || `节点 ${idx + 1}`),
        status: String(node.status || 'pending'),
        actor_username: node.actor_username || '',
        comment: node.comment || '',
      }))
    : []
  return {
    id: String(raw.id),
    request_no: String(raw.request_no || ''),
    title: String(raw.title || ''),
    reason: String(raw.reason || ''),
    request_type: String(raw.request_type || 'environment'),
    request_type_label: String(raw.request_type_label || raw.request_type || ''),
    application_id: typeof raw.application_id === 'number' ? raw.application_id : null,
    application_code: String(raw.application_code || ''),
    application_name: String(raw.application_name || ''),
    environment: String(raw.environment || ''),
    permission_name: String(raw.permission_name || ''),
    planned_start: raw.planned_start ?? null,
    planned_end: raw.planned_end ?? null,
    priority: String(raw.priority || 'medium'),
    status: String(raw.status || 'pending'),
    requester: String(raw.requester_username || ''),
    progress,
    current_node_id: typeof raw.current_node_id === 'number' ? raw.current_node_id : null,
    created_at: String(raw.created_at || ''),
  }
}

export async function fetchPortalStatus(): Promise<{
  items: PortalServiceHealth[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<BackendPortalStatusPage>('/portal/status-page', {
      timeoutMs: 6000,
    })
    const productLines = Array.isArray(res?.product_lines) ? res.product_lines : []
    const items: PortalServiceHealth[] = []
    for (const line of productLines) {
      const lineName = String(line.product_line || line.department || '未归属产品线')
      const tiers = Array.isArray(line.system_tiers) ? line.system_tiers : Array.isArray(line.tiers) ? line.tiers : []
      for (const tierGroup of tiers) {
        const sla = tierGroup.sla || line.sla || res.sla
        const apps = Array.isArray(tierGroup.applications) ? tierGroup.applications : []
        for (const app of apps) {
          const health = String(app.health || tierGroup.health || line.health || 'unknown')
          const reasons = Array.isArray(app.health_reasons)
            ? app.health_reasons.map((r) => r.message || r.ref || '').filter(Boolean)
            : []
          items.push({
            id: String(app.id),
            code: String(app.code || ''),
            product_line: String(app.product_line || lineName),
            service_name: String(app.name || app.code || `应用 #${app.id}`),
            tier: app.tier || tierGroup.tier,
            tier_label: app.tier_label || tierGroup.tier_label,
            status: health,
            health_label: String(app.health_label || defaultHealthLabel(health)),
            sla_target_pct: typeof sla?.target_sla_pct === 'number' ? sla.target_sla_pct : null,
            sla_30d_pct: typeof sla?.actual_sla_pct === 'number' ? sla.actual_sla_pct : null,
            sla_status: String(sla?.status || 'unconfigured'),
            sla_reason: String(sla?.reason || ''),
            summary: reasons.join('；'),
            updated_at: res.generated_at ?? null,
          })
        }
      }
    }
    return { items, source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/portal/status-page') }
  }
}

export async function fetchPortalMaintenance(): Promise<{
  items: PortalMaintenanceWindow[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendPortalMaintenance[] } | BackendPortalMaintenance[]>(
      '/portal/maintenance-windows',
      { timeoutMs: 6000 },
    )
    const rows = Array.isArray(res) ? res : (res.items ?? [])
    const items: PortalMaintenanceWindow[] = rows.map((row) => {
      const channels = Array.isArray(row.affected_channels) ? row.affected_channels.map(String) : []
      const apps = Array.isArray(row.affected_applications) ? row.affected_applications.map(String) : []
      return {
        id: String(row.id),
        code: String(row.code || ''),
        title: String(row.title || ''),
        product_line: channels.join(' / ') || apps.join(', ') || '通用渠道',
        affected_channels: channels,
        affected_applications: apps,
        starts_at: String(row.starts_at || ''),
        ends_at: String(row.ends_at || ''),
        impact_level: String(row.impact_level || ''),
        status: String(row.status || ''),
      }
    })
    return { items, source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/portal/maintenance-windows') }
  }
}

export async function listPortalRequests(): Promise<{
  items: PortalServiceRequestItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendPortalServiceRequest[] } | BackendPortalServiceRequest[]>(
      '/portal/service-requests',
      { timeoutMs: 6000 },
    )
    const rows = Array.isArray(res) ? res : (res.items ?? [])
    return { items: rows.map(mapPortalRequest), source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/portal/service-requests') }
  }
}

export async function submitPortalRequest(
  payload: PortalServiceRequestCreatePayload,
): Promise<PortalServiceRequestItem> {
  const body: Record<string, unknown> = {
    request_type: payload.request_type,
    title: payload.title.trim(),
    reason: payload.reason.trim(),
    priority: payload.priority || 'medium',
  }
  if (typeof payload.application_id === 'number' && payload.application_id >= 1) {
    body.application_id = payload.application_id
  }
  if (payload.application_code?.trim()) {
    body.application_code = payload.application_code.trim()
  }
  if (payload.request_type === 'environment') {
    body.environment = (payload.environment || '').trim()
  } else if (payload.request_type === 'permission') {
    if (payload.environment?.trim()) body.environment = payload.environment.trim()
    body.permission_name = (payload.permission_name || '').trim()
  } else {
    body.environment = (payload.environment || '').trim()
    const start = toIsoDateTime(payload.planned_start)
    const end = toIsoDateTime(payload.planned_end)
    if (start) body.planned_start = start
    if (end) body.planned_end = end
  }
  const created = await api.post<BackendPortalServiceRequest>('/portal/service-requests', body)
  return mapPortalRequest(created)
}
