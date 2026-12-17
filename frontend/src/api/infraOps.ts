import { api } from '@/api/client'

export interface InfraCluster {
  id: number
  code: string
  name: string
  description: string
  region: string
  host_count?: number
  online_count?: number
}

export interface InfraHost {
  id: number
  cluster_id: number
  hostname: string
  role: string
  ip: string
  port: number
  ssh_user: string
  conn_timeout: number
  tofu_policy: string
  idc: string
  env: string
  spec: string
  os_info: string
  key_state: string
  fingerprint: string
  latency_ms: number | null
  status: string
  cpu_usage: number | null
  mem_usage: number | null
  disk_usage: number | null
  last_inspected_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface InfraOverview {
  hosts_total: number
  hosts_online: number
  hosts_degraded: number
  hosts_offline: number
  key_alerts: number
  gateway_routes: number
  network_policies: number
  middleware_params: number
  drills_total: number
  drills_completed: number
}

export interface HostInspection {
  id: number
  host_id: number
  cluster_id: number
  hostname: string
  status: string
  summary: string
  metrics: Record<string, number | null>
  issues: string[]
  inspected_by: string
  inspected_at: string | null
}

export interface DrillStep {
  name: string
  status: string
  at_seconds: number | null
}

export interface DrDrill {
  id: number
  code: string
  cluster_id: number
  name: string
  mode: string
  status: string
  target_rpo_seconds: number
  target_rto_seconds: number
  actual_rpo_seconds: number | null
  actual_rto_seconds: number | null
  steps: DrillStep[]
  note: string
  created_by: string
  started_by: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
}

export interface MiddlewareParam {
  id: number
  cluster_id: number
  component: string
  instance: string
  env: string
  param_key: string
  param_value: string
  unit: string
  risk_level: string
  description: string
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

export interface NetworkPolicy {
  id: number
  cluster_id: number
  name: string
  kind: 'network' | 'gateway' | string
  source: string
  destination: string
  port: number | null
  protocol: string
  action: 'allow' | 'deny' | string
  priority: number
  tls_mode: string
  enabled: boolean
  description: string
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

function clusterQuery(clusterId: number | null): string {
  return clusterId === null ? '' : `cluster_id=${clusterId}`
}

export function fetchInfraClusters() {
  return api.get<InfraCluster[]>('/infra/clusters')
}

export function fetchInfraOverview(clusterId: number | null) {
  const qs = clusterQuery(clusterId)
  return api.get<InfraOverview>(`/infra/overview${qs ? `?${qs}` : ''}`)
}

export function fetchInfraHosts(clusterId: number | null, filters: Record<string, string> = {}) {
  const params = new URLSearchParams()
  if (clusterId !== null) params.set('cluster_id', String(clusterId))
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value)
  }
  const qs = params.toString()
  return api.get<InfraHost[]>(`/infra/hosts${qs ? `?${qs}` : ''}`)
}

export function createInfraHost(payload: Partial<InfraHost>) {
  return api.post<InfraHost>('/infra/hosts', payload)
}

export function updateInfraHost(id: number, payload: Partial<InfraHost>) {
  return api.put<InfraHost>(`/infra/hosts/${id}`, payload)
}

export function deleteInfraHost(id: number) {
  return api.del<{ ok: boolean }>(`/infra/hosts/${id}`)
}

export function inspectInfraHost(id: number) {
  return api.post<HostInspection>(`/infra/hosts/${id}/inspect`, { live_probe: false })
}

export function inspectInfraHosts(payload: { cluster_id?: number; host_ids?: number[] }) {
  return api.post<{ total: number; items: HostInspection[] }>('/infra/hosts/inspect-batch', payload)
}

export function fetchInspections(clusterId: number | null, limit = 50) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (clusterId !== null) params.set('cluster_id', String(clusterId))
  return api.get<HostInspection[]>(`/infra/inspections?${params.toString()}`)
}

export function fetchDrDrills(clusterId: number | null) {
  const qs = clusterQuery(clusterId)
  return api.get<DrDrill[]>(`/infra/dr-drills${qs ? `?${qs}` : ''}`)
}

export function createDrDrill(payload: {
  cluster_id: number
  name: string
  mode: string
  target_rpo_seconds: number
  target_rto_seconds: number
  note?: string
}) {
  return api.post<DrDrill>('/infra/dr-drills', payload)
}

export function executeDrDrill(id: number) {
  return api.post<DrDrill>(`/infra/dr-drills/${id}/execute`, {})
}

export function rollbackDrDrill(id: number) {
  return api.post<DrDrill>(`/infra/dr-drills/${id}/rollback`, {})
}

export function fetchMiddlewareParams(clusterId: number | null, filters: Record<string, string> = {}) {
  const params = new URLSearchParams()
  if (clusterId !== null) params.set('cluster_id', String(clusterId))
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value)
  }
  const qs = params.toString()
  return api.get<MiddlewareParam[]>(`/infra/middleware-params${qs ? `?${qs}` : ''}`)
}

export function createMiddlewareParam(payload: Partial<MiddlewareParam>) {
  return api.post<MiddlewareParam>('/infra/middleware-params', payload)
}

export function updateMiddlewareParam(id: number, payload: Partial<MiddlewareParam>) {
  return api.put<MiddlewareParam>(`/infra/middleware-params/${id}`, payload)
}

export function deleteMiddlewareParam(id: number) {
  return api.del<{ ok: boolean }>(`/infra/middleware-params/${id}`)
}

export function fetchNetworkPolicies(clusterId: number | null, filters: Record<string, string> = {}) {
  const params = new URLSearchParams()
  if (clusterId !== null) params.set('cluster_id', String(clusterId))
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value)
  }
  const qs = params.toString()
  return api.get<NetworkPolicy[]>(`/infra/network-policies${qs ? `?${qs}` : ''}`)
}

export function createNetworkPolicy(payload: Partial<NetworkPolicy>) {
  return api.post<NetworkPolicy>('/infra/network-policies', payload)
}

export function updateNetworkPolicy(id: number, payload: Partial<NetworkPolicy>) {
  return api.put<NetworkPolicy>(`/infra/network-policies/${id}`, payload)
}

export function deleteNetworkPolicy(id: number) {
  return api.del<{ ok: boolean }>(`/infra/network-policies/${id}`)
}
