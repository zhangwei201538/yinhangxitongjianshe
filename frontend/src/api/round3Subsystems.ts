import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export interface PortalServiceHealth {
  id: string
  product_line: string
  service_name: string
  status: 'healthy' | 'degraded' | 'outage' | 'unknown' | string
  sla_30d_pct: number | null
  summary: string
  updated_at?: string | null
}

export interface PortalMaintenanceWindow {
  id: string
  title: string
  product_line: string
  starts_at: string
  ends_at: string
  impact_level: string
}

export interface PortalServiceRequestItem {
  id: string
  title: string
  request_type: 'env' | 'permission' | 'release_window' | string
  product_line: string
  status: 'submitted' | 'approving' | 'approved' | 'executing' | 'completed' | 'rejected' | string
  current_stage_index: number
  stages: string[]
  requester: string
  created_at: string
}

export interface DrBcmSystemItem {
  id: string
  system_code: string
  system_name: string
  tier: 'core' | 'important' | 'general' | string
  rto_target_min: number | null
  rto_actual_min: number | null
  rpo_target_min: number | null
  rpo_actual_min: number | null
  last_drill_at: string | null
  status: 'compliant' | 'warning' | 'unverified' | string
}

export interface DrBcmRunbookStep {
  id: string
  title: string
  owner: string
  status: 'pending' | 'running' | 'done' | 'failed' | string
  note?: string
}

export interface SshRecordingItem {
  id: string
  session_id: string
  username: string
  hostname: string
  started_at: string
  duration_seconds: number
  size_bytes: number
}

export interface ActiveSshSessionItem {
  session_id: string
  username: string
  hostname: string
  client_ip: string
  started_at: string
}

export interface HandoverItem {
  id: string
  shift_name: string
  outgoing_user: string
  incoming_user: string
  summary: string
  open_alerts_count: number
  active_changes_count: number
  status: 'draft' | 'pending_ack' | 'acknowledged' | string
  created_at: string
  acknowledged_at?: string | null
}

export interface TopologyImpactNode {
  id: string
  name: string
  category: 'application' | 'middleware' | 'host' | 'cluster' | string
  node_type?: string
  type_id?: string
  product_line?: string | null
  tier?: string
  asset_id?: number | null
  hostname?: string | null
  status?: string
}

export interface TopologyImpactLink {
  source: string
  target: string
  relation_type?: string
  criticality?: string
}

export interface TopologyImpactResponse {
  mode?: string
  nodes: TopologyImpactNode[]
  links: TopologyImpactLink[]
  impacted_node_ids?: string[]
  impacted_business_lines?: string[]
  focus_node_id?: string | null
  data_source?: string
  source: DataSourceStatus
  message?: string
}

export interface AiopsContextResponse {
  related_changes: Array<{ id: string; cr_number: string; title: string; status: string; executed_at: string }>
  similar_wikis: Array<{ id: string; title: string; category: string }>
  recommended_runbooks: Array<{ id: string; title: string; summary: string }>
  source: DataSourceStatus
  message?: string
}

export interface FinOpsOverviewResponse {
  capacity_points: Array<{ date: string; cpu_pct: number | null; mem_pct: number | null; forecast_pct: number | null }>
  scaling_suggestions: Array<{ id: string; target: string; period: string; recommendation: string }>
  idle_assets: Array<{ id: string; hostname: string; avg_cpu_pct: number | null; owner: string; reason: string }>
  cost_allocation: Array<{ business_line: string; monthly_cost: number | null; share_pct: number | null }>
  source: DataSourceStatus
  message?: string
}

function isEndpointMissing(err: unknown): boolean {
  const status = err instanceof ApiError ? err.status : 0
  return status === 404 || status === 405 || status === 501
}

function unavailableMsg(err: unknown, endpoint: string): string {
  if (isEndpointMissing(err)) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
}

export async function fetchPortalStatus(): Promise<{
  items: PortalServiceHealth[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<
      { items?: PortalServiceHealth[]; product_lines?: PortalServiceHealth[] } | PortalServiceHealth[]
    >('/portal/status-page', {
      timeoutMs: 6000,
    })
    const items = Array.isArray(res) ? res : (res.items ?? res.product_lines ?? [])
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
    const res = await api.get<{ items?: PortalMaintenanceWindow[] } | PortalMaintenanceWindow[]>(
      '/portal/maintenance-windows',
      { timeoutMs: 6000 },
    )
    return { items: Array.isArray(res) ? res : (res.items ?? []), source: 'live' }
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
    const res = await api.get<{ items?: PortalServiceRequestItem[] } | PortalServiceRequestItem[]>(
      '/portal/service-requests',
      { timeoutMs: 6000 },
    )
    return { items: Array.isArray(res) ? res : (res.items ?? []), source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/portal/service-requests') }
  }
}

export async function submitPortalRequest(payload: {
  title: string
  request_type: string
  product_line: string
  detail: string
}): Promise<PortalServiceRequestItem> {
  return api.post<PortalServiceRequestItem>('/portal/service-requests', payload)
}

export async function fetchDrBcmSystems(): Promise<{
  systems: DrBcmSystemItem[]
  steps: DrBcmRunbookStep[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const [targetsRes, runbooksRes] = await Promise.all([
      api.get<{ items?: DrBcmSystemItem[]; systems?: DrBcmSystemItem[] } | DrBcmSystemItem[]>('/dr-bcm/targets', {
        timeoutMs: 6000,
      }),
      api
        .get<{ items?: Array<{ steps?: DrBcmRunbookStep[] }>; runbook_steps?: DrBcmRunbookStep[] }>(
          '/dr-bcm/runbooks',
          {
            timeoutMs: 6000,
          },
        )
        .catch(() => ({ items: [], runbook_steps: [] })),
    ])
    const systems = Array.isArray(targetsRes) ? targetsRes : (targetsRes.items ?? targetsRes.systems ?? [])
    const steps = runbooksRes.runbook_steps ?? runbooksRes.items?.[0]?.steps ?? []
    return { systems, steps, source: 'live' }
  } catch (err) {
    return { systems: [], steps: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/dr-bcm/targets') }
  }
}

export async function executeDrBcmStep(
  stepId: string,
  executionId: string | number = 1,
): Promise<{ ok: boolean; status?: string }> {
  return api.post<{ ok: boolean; status?: string }>(
    `/dr-bcm/executions/${encodeURIComponent(String(executionId))}/steps/${encodeURIComponent(stepId)}/advance`,
    {},
  )
}

export async function triggerDrBcmFailback(reason: string, executionId: string | number = 1): Promise<{ ok: boolean }> {
  return api.post<{ ok: boolean }>(`/dr-bcm/executions/${encodeURIComponent(String(executionId))}/rollback`, { reason })
}

export async function downloadDrBcmReport(executionId: string | number = 1): Promise<void> {
  await api.download(
    `/dr-bcm/executions/${encodeURIComponent(String(executionId))}/report`,
    `dr-bcm-report-${executionId}.json`,
  )
}

export async function listSshRecordings(q = ''): Promise<{
  items: SshRecordingItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const qs = q.trim() ? `?username=${encodeURIComponent(q.trim())}` : ''
    const res = await api.get<{ items?: SshRecordingItem[] } | SshRecordingItem[]>(`/pam/sessions${qs}`, {
      timeoutMs: 6000,
    })
    return { items: Array.isArray(res) ? res : (res.items ?? []), source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/pam/sessions') }
  }
}

export async function fetchRecordingCast(id: string): Promise<{ events: Array<[number, string, string]> }> {
  return api.get<{ events: Array<[number, string, string]> }>(`/pam/sessions/${encodeURIComponent(id)}/replay`, {
    timeoutMs: 8000,
  })
}

export async function listActiveSshSessions(): Promise<{
  items: ActiveSshSessionItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: ActiveSshSessionItem[] } | ActiveSshSessionItem[]>('/pam/sessions/active', {
      timeoutMs: 6000,
    })
    return { items: Array.isArray(res) ? res : (res.items ?? []), source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/pam/sessions/active') }
  }
}

export async function killSshSession(sessionId: string): Promise<{ ok: boolean }> {
  return api.post<{ ok: boolean }>(`/pam/sessions/${encodeURIComponent(sessionId)}/terminate`, {})
}

export async function verifyWormArchive(archiveId: string): Promise<{ ok: boolean; digest?: string; detail?: string }> {
  return api.post<{ ok: boolean; digest?: string; detail?: string }>(
    `/compliance/bundles/${encodeURIComponent(archiveId)}/verify`,
    {},
  )
}

export async function fetchRegulatoryPreview(incidentId: string | number = 1): Promise<{
  content: string
  generated_at?: string
  source: DataSourceStatus
  message?: string
}> {
  const path = `/compliance/major-incidents/${encodeURIComponent(String(incidentId))}/regulatory-report`
  try {
    const res = await api.get<{ content?: string; markdown?: string; generated_at?: string }>(path, {
      timeoutMs: 6000,
    })
    return { content: res.content || res.markdown || '', generated_at: res.generated_at, source: 'live' }
  } catch (err) {
    return {
      content: '',
      source: 'unavailable',
      message: unavailableMsg(err, `/api/v1${path}`),
    }
  }
}

export async function listHandovers(): Promise<{
  items: HandoverItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: HandoverItem[] } | HandoverItem[]>('/obs-collab/handovers', {
      timeoutMs: 6000,
    })
    return { items: Array.isArray(res) ? res : (res.items ?? []), source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/obs-collab/handovers') }
  }
}

export async function createHandover(payload: {
  shift_name: string
  incoming_user: string
  summary: string
}): Promise<HandoverItem> {
  return api.post<HandoverItem>('/obs-collab/handovers', payload)
}

export async function acknowledgeHandover(id: string): Promise<HandoverItem> {
  return api.post<HandoverItem>(`/obs-collab/handovers/${encodeURIComponent(id)}/ack`, {})
}

export async function fetchTopologyImpact(nodeId?: string): Promise<TopologyImpactResponse> {
  try {
    const trimmed = nodeId?.trim() ?? ''
    const qs = trimmed ? `?mode=graph&focus=${encodeURIComponent(trimmed)}` : '?mode=graph'
    const res = await api.get<Omit<TopologyImpactResponse, 'source'>>(`/cmdb/topology/impact${qs}`, {
      timeoutMs: 6000,
    })
    return {
      mode: res.mode,
      nodes: res.nodes ?? [],
      links: res.links ?? [],
      impacted_node_ids: res.impacted_node_ids ?? [],
      impacted_business_lines: res.impacted_business_lines ?? [],
      focus_node_id: res.focus_node_id ?? null,
      data_source: res.data_source,
      source: 'live',
    }
  } catch (err) {
    return {
      nodes: [],
      links: [],
      source: 'unavailable',
      message: unavailableMsg(err, '/api/v1/cmdb/topology/impact?mode=graph'),
    }
  }
}

export async function fetchAiopsContext(incidentId?: string | number): Promise<AiopsContextResponse> {
  const id = incidentId ?? 1
  const path = `/obs-collab/incidents/${encodeURIComponent(String(id))}/aiops-context`
  try {
    const res = await api.get<Omit<AiopsContextResponse, 'source'>>(path, {
      timeoutMs: 6000,
    })
    return {
      related_changes: res.related_changes ?? [],
      similar_wikis: res.similar_wikis ?? [],
      recommended_runbooks: res.recommended_runbooks ?? [],
      source: 'live',
    }
  } catch (err) {
    return {
      related_changes: [],
      similar_wikis: [],
      recommended_runbooks: [],
      source: 'unavailable',
      message: unavailableMsg(err, `/api/v1${path}`),
    }
  }
}

export async function fetchFinOpsOverview(): Promise<FinOpsOverviewResponse> {
  try {
    const [forecastRes, zombieRes, costRes] = await Promise.all([
      api.get<Partial<FinOpsOverviewResponse>>('/finops/capacity/forecast', { timeoutMs: 6000 }),
      api
        .get<{ items?: FinOpsOverviewResponse['idle_assets']; idle_assets?: FinOpsOverviewResponse['idle_assets'] }>(
          '/finops/zombie-assets',
          { timeoutMs: 6000 },
        )
        .catch(() => ({ items: [], idle_assets: [] })),
      api
        .get<{
          items?: FinOpsOverviewResponse['cost_allocation']
          cost_allocation?: FinOpsOverviewResponse['cost_allocation']
        }>('/finops/cost-allocation', { timeoutMs: 6000 })
        .catch(() => ({ items: [], cost_allocation: [] })),
    ])
    return {
      capacity_points: forecastRes.capacity_points ?? [],
      scaling_suggestions: forecastRes.scaling_suggestions ?? [],
      idle_assets: zombieRes.idle_assets ?? zombieRes.items ?? [],
      cost_allocation: costRes.cost_allocation ?? costRes.items ?? [],
      source: 'live',
    }
  } catch (err) {
    return {
      capacity_points: [],
      scaling_suggestions: [],
      idle_assets: [],
      cost_allocation: [],
      source: 'unavailable',
      message: unavailableMsg(err, '/api/v1/finops/capacity/forecast'),
    }
  }
}
