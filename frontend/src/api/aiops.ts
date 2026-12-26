import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export interface AiopsContextResponse {
  related_changes: Array<{ id: string; cr_number: string; title: string; status: string; executed_at: string }>
  similar_wikis: Array<{ id: string; title: string; category: string }>
  recommended_runbooks: Array<{ id: string; title: string; summary: string }>
  source: DataSourceStatus
  message?: string
}

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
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
