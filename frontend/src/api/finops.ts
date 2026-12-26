import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export type FinOpsSectionStatus = 'ok' | 'insufficient_data' | 'unavailable' | 'mapping_error'

export interface FinOpsSectionState {
  status: FinOpsSectionStatus
  message?: string
}

export interface FinOpsAppRef {
  id: number
  code: string
  name: string
  department?: string
}

export interface FinOpsCapacityPoint {
  asset_id: number
  hostname: string
  status: string
  applications: FinOpsAppRef[]
  cpu_pct: number | null
  mem_pct: number | null
  disk_pct: number | null
  forecast_pct: number | null
  cpu_projected_pct: number | null
  mem_projected_pct: number | null
  disk_projected_pct: number | null
}

export interface FinOpsScalingSuggestion {
  id: string
  asset_id: number
  hostname: string
  resource: string
  alert_level: string
  current_usage_pct: number | null
  projected_usage_pct: number | null
  projected_peak_pct: number | null
  reason: string
}

export interface FinOpsIdleAsset {
  asset_id: number
  hostname: string
  asset_status: string
  region: string
  group_name: string
  applications: FinOpsAppRef[]
  avg_cpu_pct: number | null
  max_cpu_pct: number | null
  avg_memory_pct: number | null
  max_memory_pct: number | null
  sample_count: number
  observed_span_hours: number | null
  matched_rule: string
  recommendation: string
}

export interface FinOpsAllocatedResources {
  cpu_cores: number
  memory_gb: number
  disk_gb: number
}

export interface FinOpsCostDepartmentItem {
  business_line: string
  asset_count: number
  application_count: number
  applications: FinOpsAppRef[]
  allocated_resources: FinOpsAllocatedResources
  monthly_cost: number | null
  share_pct: number | null
  cost_status: string
  capacity_incomplete: boolean
}

export interface FinOpsCostApplicationItem {
  application_id: number
  code: string
  name: string
  department: string
  asset_count: number
  allocated_resources: FinOpsAllocatedResources
  monthly_cost: number | null
  cost_status: string
  capacity_incomplete: boolean
}

export interface FinOpsOverviewResponse {
  capacity_points: FinOpsCapacityPoint[]
  scaling_suggestions: FinOpsScalingSuggestion[]
  idle_assets: FinOpsIdleAsset[]
  cost_allocation: FinOpsCostDepartmentItem[]
  cost_by_application: FinOpsCostApplicationItem[]
  currency: string
  cost_pricing_complete: boolean
  sections: {
    forecast: FinOpsSectionState
    zombies: FinOpsSectionState
    cost: FinOpsSectionState
  }
  source: DataSourceStatus
  message?: string
}

interface BackendFinOpsMetricResult {
  status?: string
  current_usage_pct?: number | null
  projected_usage_pct?: number | null
  projected_peak_pct?: number | null
  alert_level?: string
  reason?: string
}

interface BackendFinOpsForecastItem {
  asset_id?: number
  hostname?: string
  status?: string
  applications?: Array<{ id?: number; code?: string; name?: string; department?: string }>
  metrics?: {
    cpu?: BackendFinOpsMetricResult
    memory?: BackendFinOpsMetricResult
    disk?: BackendFinOpsMetricResult
  }
}

interface BackendFinOpsHighWaterAlert {
  asset_id?: number
  hostname?: string
  resource?: string
  alert_level?: string
  current_usage_pct?: number | null
  projected_usage_pct?: number | null
  projected_peak_pct?: number | null
  reason?: string
}

interface BackendFinOpsForecastResponse {
  status?: string
  items?: BackendFinOpsForecastItem[]
  high_water_alerts?: BackendFinOpsHighWaterAlert[]
}

interface BackendFinOpsZombieItem {
  asset_id?: number
  hostname?: string
  asset_status?: string
  region?: string
  group_name?: string
  applications?: Array<{ id?: number; code?: string; name?: string; department?: string }>
  sample_count?: number
  observed_span_hours?: number | null
  avg_cpu_pct?: number | null
  max_cpu_pct?: number | null
  avg_memory_pct?: number | null
  max_memory_pct?: number | null
  matched_rule?: string
  recommendation?: string
}

interface BackendFinOpsZombieResponse {
  status?: string
  items?: BackendFinOpsZombieItem[]
}

interface BackendFinOpsCostResources {
  cpu_cores?: number
  memory_gb?: number
  disk_gb?: number
}

interface BackendFinOpsDepartmentCost {
  department?: string
  asset_count?: number
  application_count?: number
  applications?: Array<{ id?: number; code?: string; name?: string }>
  allocated_resources?: BackendFinOpsCostResources
  capacity_incomplete?: boolean
  estimated_monthly_cost?: number | null
  cost_status?: string
}

interface BackendFinOpsApplicationCost {
  application_id?: number
  code?: string
  name?: string
  department?: string
  asset_count?: number
  allocated_resources?: BackendFinOpsCostResources
  capacity_incomplete?: boolean
  estimated_monthly_cost?: number | null
  cost_status?: string
}

interface BackendFinOpsCostResponse {
  status?: string
  currency?: string
  pricing?: { complete?: boolean }
  by_department?: BackendFinOpsDepartmentCost[]
  by_application?: BackendFinOpsApplicationCost[]
}

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
}

function finiteOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function mapFinOpsApps(
  raw?: Array<{ id?: number; code?: string; name?: string; department?: string }>,
): FinOpsAppRef[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((app) => ({
      id: Number(app.id ?? 0),
      code: String(app.code || '').trim(),
      name: String(app.name || '').trim(),
      department: typeof app.department === 'string' ? app.department.trim() : undefined,
    }))
    .filter((app) => app.code || app.name)
}

function mapAllocatedResources(raw?: BackendFinOpsCostResources): FinOpsAllocatedResources {
  return {
    cpu_cores: finiteOrNull(raw?.cpu_cores) ?? 0,
    memory_gb: finiteOrNull(raw?.memory_gb) ?? 0,
    disk_gb: finiteOrNull(raw?.disk_gb) ?? 0,
  }
}

export async function fetchFinOpsOverview(): Promise<FinOpsOverviewResponse> {
  const [forecastSettled, zombieSettled, costSettled] = await Promise.allSettled([
    api.get<BackendFinOpsForecastResponse>('/finops/capacity/forecast', { timeoutMs: 6000 }),
    api.get<BackendFinOpsZombieResponse>('/finops/zombie-assets', { timeoutMs: 6000 }),
    api.get<BackendFinOpsCostResponse>('/finops/cost-allocation', { timeoutMs: 6000 }),
  ])

  const allFailed =
    forecastSettled.status === 'rejected' && zombieSettled.status === 'rejected' && costSettled.status === 'rejected'

  let capacityPoints: FinOpsCapacityPoint[] = []
  let scalingSuggestions: FinOpsScalingSuggestion[] = []
  let forecastState: FinOpsSectionState = { status: 'ok' }

  if (forecastSettled.status === 'rejected') {
    forecastState = {
      status: 'unavailable',
      message: unavailableMsg(forecastSettled.reason, '/api/v1/finops/capacity/forecast'),
    }
  } else {
    const raw = forecastSettled.value
    if (!raw || typeof raw !== 'object' || !Array.isArray(raw.items) || !Array.isArray(raw.high_water_alerts)) {
      forecastState = {
        status: 'mapping_error',
        message: '容量预测接口返回结构异常，缺少 items 或 high_water_alerts 字段',
      }
    } else {
      capacityPoints = raw.items.map((item) => {
        const cpu = item.metrics?.cpu
        const mem = item.metrics?.memory
        const disk = item.metrics?.disk
        const peaks = [cpu?.projected_peak_pct, mem?.projected_peak_pct, disk?.projected_peak_pct]
          .map(finiteOrNull)
          .filter((v): v is number => v !== null)
        return {
          asset_id: Number(item.asset_id ?? 0),
          hostname: String(item.hostname || `asset-${item.asset_id ?? ''}`).trim(),
          status: String(item.status || 'insufficient_data'),
          applications: mapFinOpsApps(item.applications),
          cpu_pct: finiteOrNull(cpu?.current_usage_pct),
          mem_pct: finiteOrNull(mem?.current_usage_pct),
          disk_pct: finiteOrNull(disk?.current_usage_pct),
          forecast_pct: peaks.length > 0 ? Math.max(...peaks) : null,
          cpu_projected_pct: finiteOrNull(cpu?.projected_usage_pct),
          mem_projected_pct: finiteOrNull(mem?.projected_usage_pct),
          disk_projected_pct: finiteOrNull(disk?.projected_usage_pct),
        }
      })
      scalingSuggestions = raw.high_water_alerts.map((alert, idx) => ({
        id: `${alert.asset_id ?? idx}-${alert.resource || 'resource'}-${idx}`,
        asset_id: Number(alert.asset_id ?? 0),
        hostname: String(alert.hostname || `asset-${alert.asset_id ?? ''}`).trim(),
        resource: String(alert.resource || '').trim(),
        alert_level: String(alert.alert_level || 'warning').trim(),
        current_usage_pct: finiteOrNull(alert.current_usage_pct),
        projected_usage_pct: finiteOrNull(alert.projected_usage_pct),
        projected_peak_pct: finiteOrNull(alert.projected_peak_pct),
        reason: String(alert.reason || '').trim(),
      }))
      if (raw.status === 'insufficient_data') {
        forecastState = {
          status: 'insufficient_data',
          message: '历史监控样本不足（每指标需至少 3 个样本且跨度 ≥ 1 小时）',
        }
      }
    }
  }

  let idleAssets: FinOpsIdleAsset[] = []
  let zombieState: FinOpsSectionState = { status: 'ok' }

  if (zombieSettled.status === 'rejected') {
    zombieState = {
      status: 'unavailable',
      message: unavailableMsg(zombieSettled.reason, '/api/v1/finops/zombie-assets'),
    }
  } else {
    const raw = zombieSettled.value
    if (!raw || typeof raw !== 'object' || !Array.isArray(raw.items)) {
      zombieState = {
        status: 'mapping_error',
        message: '僵尸资产接口返回结构异常，缺少 items 字段',
      }
    } else {
      idleAssets = raw.items
        .filter((item) => Number.isInteger(Number(item.asset_id)) && Number(item.asset_id) > 0)
        .map((item) => ({
          asset_id: Number(item.asset_id),
          hostname: String(item.hostname || `asset-${item.asset_id}`).trim(),
          asset_status: String(item.asset_status || '').trim(),
          region: String(item.region || '').trim(),
          group_name: String(item.group_name || '').trim(),
          applications: mapFinOpsApps(item.applications),
          avg_cpu_pct: finiteOrNull(item.avg_cpu_pct),
          max_cpu_pct: finiteOrNull(item.max_cpu_pct),
          avg_memory_pct: finiteOrNull(item.avg_memory_pct),
          max_memory_pct: finiteOrNull(item.max_memory_pct),
          sample_count: Number(item.sample_count ?? 0),
          observed_span_hours: finiteOrNull(item.observed_span_hours),
          matched_rule: String(item.matched_rule || '').trim(),
          recommendation: String(item.recommendation || '').trim(),
        }))
      if (raw.status === 'insufficient_data') {
        zombieState = { status: 'insufficient_data', message: '观测样本或跨度不足，暂无法完成僵尸资产判定' }
      }
    }
  }

  let costAllocation: FinOpsCostDepartmentItem[] = []
  let costByApplication: FinOpsCostApplicationItem[] = []
  let currency = 'CNY'
  let costPricingComplete = false
  let costState: FinOpsSectionState = { status: 'ok' }

  if (costSettled.status === 'rejected') {
    costState = {
      status: 'unavailable',
      message: unavailableMsg(costSettled.reason, '/api/v1/finops/cost-allocation'),
    }
  } else {
    const raw = costSettled.value
    if (!raw || typeof raw !== 'object' || !Array.isArray(raw.by_department) || !Array.isArray(raw.by_application)) {
      costState = {
        status: 'mapping_error',
        message: '成本分摊接口返回结构异常，缺少 by_department 或 by_application 字段',
      }
    } else {
      currency = String(raw.currency || 'CNY').trim() || 'CNY'
      costPricingComplete = Boolean(raw.pricing?.complete)
      const totalDeptCost = raw.by_department.reduce((sum, row) => {
        const val = finiteOrNull(row.estimated_monthly_cost)
        return val !== null && val > 0 ? sum + val : sum
      }, 0)
      costAllocation = raw.by_department.map((dept) => {
        const monthlyCost = finiteOrNull(dept.estimated_monthly_cost)
        const sharePct = monthlyCost !== null && totalDeptCost > 0 ? (monthlyCost / totalDeptCost) * 100 : null
        return {
          business_line: String(dept.department || '未分配业务条线').trim(),
          asset_count: Number(dept.asset_count ?? 0),
          application_count: Number(dept.application_count ?? 0),
          applications: mapFinOpsApps(dept.applications),
          allocated_resources: mapAllocatedResources(dept.allocated_resources),
          monthly_cost: monthlyCost,
          share_pct: sharePct,
          cost_status: String(dept.cost_status || ''),
          capacity_incomplete: Boolean(dept.capacity_incomplete),
        }
      })
      costByApplication = raw.by_application.map((app) => ({
        application_id: Number(app.application_id ?? 0),
        code: String(app.code || '').trim(),
        name: String(app.name || app.code || '').trim(),
        department: String(app.department || '未分配业务条线').trim(),
        asset_count: Number(app.asset_count ?? 0),
        allocated_resources: mapAllocatedResources(app.allocated_resources),
        monthly_cost: finiteOrNull(app.estimated_monthly_cost),
        cost_status: String(app.cost_status || ''),
        capacity_incomplete: Boolean(app.capacity_incomplete),
      }))
      if (raw.status === 'insufficient_pricing') {
        costState = {
          status: 'insufficient_data',
          message: '未配置单价参数（insufficient_pricing），仅展示容量分配，不估算金额',
        }
      } else if (raw.status === 'insufficient_data') {
        costState = { status: 'insufficient_data', message: 'CMDB 资产容量不足，暂无法分摊成本' }
      }
    }
  }

  return {
    capacity_points: capacityPoints,
    scaling_suggestions: scalingSuggestions,
    idle_assets: idleAssets,
    cost_allocation: costAllocation,
    cost_by_application: costByApplication,
    currency,
    cost_pricing_complete: costPricingComplete,
    sections: {
      forecast: forecastState,
      zombies: zombieState,
      cost: costState,
    },
    source: allFailed ? 'unavailable' : 'live',
    message: allFailed ? forecastState.message : undefined,
  }
}
