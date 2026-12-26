import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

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

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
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
