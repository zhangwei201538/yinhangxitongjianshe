export type Role = 'viewer' | 'operator' | 'admin' | 'auditor' | 'sec_admin' | 'sys_admin'
export type RoleRequirement = 'viewer' | 'operator' | 'admin' | 'auditor'
export type TriadRole = 'sys_admin' | 'sec_admin' | 'auditor' | 'operator' | 'viewer'

export interface User {
  id: number
  username: string
  full_name: string
  role: Role
  triad_role?: TriadRole
  department?: string
  business_line?: string
  email: string
  is_active: boolean
  last_login_at: string | null
}

export interface LoginResponse {
  access_token: string
  token_type: string
  user: User
  password_change_required?: boolean
  password_change_reason?: string | null
}

export interface AuthConfig {
  demo_mode: boolean
  aam_enabled: boolean
  aam_required: boolean
  aam_provider_name: string
  local_login_enabled: boolean
}

export interface Paged<T> {
  items: T[]
  page: number
  page_size: number
  total: number
}

export interface Asset {
  id: number
  hostname: string
  ip: string
  port: number
  ssh_user: string
  auth_type: 'local' | 'password' | 'key' | 'simulated'
  group_name: string
  region: string
  os_info: string
  cpu_cores: number
  memory_gb: number
  disk_gb: number
  tags: string[]
  status: 'online' | 'warning' | 'critical' | 'offline' | 'unknown' | string
  cpu_usage: number
  mem_usage: number
  disk_usage: number
  disk_io_mbps: number
  net_in_kbps: number
  net_out_kbps: number
  load_avg: number
  services: Record<string, string>
  description: string
  last_heartbeat: string | null
  created_at: string | null
}

export interface CmdbMeta {
  groups: string[]
  regions: string[]
  tags: string[]
}

/** Result of POST /cmdb/assets/{id}/probe. `error` is optional (backend contract: may be absent). */
export interface ProbeResult {
  asset_id: number
  hostname: string
  ip: string
  reachable: boolean | null
  status: string
  cpu_usage: number
  mem_usage: number
  disk_usage: number
  load_avg: number
  error?: string | null
}

export interface DashboardKpis {
  total_nodes: number
  online_nodes: number
  warning_nodes: number
  critical_nodes: number
  offline_nodes: number
  unknown_nodes: number
  health_score: number
  avg_cpu: number
  avg_mem: number
  avg_disk: number
  total_net_in_mbps: number
  total_net_out_mbps: number
  firing_alerts_count: number
  total_batch_jobs: number
  total_audit_logs: number
}

export interface TopologyNode {
  id: string
  name: string
  category: number
  symbolSize: number
  status: string
  ip?: string
  cpu?: number
  mem?: number
  value: string
}

export interface TopologyLink {
  source: string
  target: string
}

export interface AlertEvent {
  id: number
  rule_id?: number | null
  rule_name: string
  asset_id?: number | null
  hostname: string
  severity: string
  metric: string
  current_value: number
  threshold: number
  message: string
  status: string
  dispatch_status: string
  fired_at: string | null
  acknowledged_by?: string | null
  resolved_at?: string | null
}

export interface DashboardData {
  kpis: DashboardKpis
  timeseries: {
    timestamps: string[]
    avg_cpu: number[]
    avg_mem: number[]
    total_io_mbps: number[]
    total_net_mbps: number[]
  }
  topology: { nodes: TopologyNode[]; links: TopologyLink[] }
  heatmap: { hosts: string[]; metrics: string[]; data: [number, number, number][] }
  firing_alerts: AlertEvent[]
  server_time: string
}

export interface MetricPoint {
  id: number
  asset_id: number
  hostname: string
  cpu_usage: number
  mem_usage: number
  disk_usage: number
  disk_io_mbps: number
  net_in_kbps: number
  net_out_kbps: number
  load_avg: number
  recorded_at: string
}

export interface SystemLog {
  id: number
  asset_id: number | null
  hostname: string
  service: string
  level: string
  message: string
  source: string
  created_at: string
}

export interface AlertRule {
  id: number
  name: string
  metric: string
  operator: string
  threshold: number
  severity: string
  target_group: string
  denoise_window_seconds: number
  for_seconds?: number
  notify_on_resolve?: boolean
  enabled: boolean
  is_silenced: boolean
  silenced_until: string | null
  channel_ids: number[]
  created_at: string | null
}

export interface NotificationChannel {
  id: number
  name: string
  channel_type: string
  config: Record<string, unknown>
  enabled: boolean
  created_at: string | null
}

export interface BatchJob {
  id: number
  name: string
  execution_type: string
  command: string
  target_asset_ids: number[]
  status: string
  total_targets: number
  success_count: number
  failed_count: number
  operator: string
  duration_ms: number
  created_at: string | null
  finished_at: string | null
  runner?: string
}

export interface BatchResult {
  id: number
  asset_id: number | null
  hostname: string
  ip: string
  status: string
  exit_code: number
  stdout: string
  stderr: string
  duration_ms: number
  executed_at: string | null
}

export interface BatchJobDetail extends BatchJob {
  results: BatchResult[]
}

export interface AuditLog {
  id: number
  username: string
  module: string
  action: string
  target: string
  detail: string
  client_ip: string
  status: string
  created_at: string | null
}

export interface AuditStats {
  total: number
  failed: number
  by_module: Record<string, number>
  by_user: Record<string, number>
}

/** POST /alerts/evaluate response. `skipped_rules` reports per-rule isolation failures. */
export interface EvaluateResult {
  triggered_count: number
  skipped_rules: { rule_id: number; rule_name: string; error: string }[]
}
