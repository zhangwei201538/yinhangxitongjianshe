import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export interface HandoverSummaryBucket<T = Record<string, unknown>> {
  count: number
  items: T[]
}

export interface HandoverSummary {
  generated_at?: string
  unresolved_alerts: HandoverSummaryBucket<{ id?: number; rule_name?: string; severity?: string; message?: string }>
  open_incidents: HandoverSummaryBucket<{ id?: number; code?: string; title?: string; severity?: string }>
  in_progress_changes: HandoverSummaryBucket<{ id?: number; change_no?: string; title?: string; status?: string }>
  counts: {
    unresolved_alerts: number
    open_incidents: number
    in_progress_changes: number
    total: number
  }
}

export interface HandoverItem {
  id: number
  handover_no: string
  shift_date: string
  outgoing_operator: string
  outgoing_role: string
  incoming_operator: string
  incoming_role: string
  status: 'pending_ack' | 'acknowledged' | string
  notes: string
  counts: {
    unresolved_alerts: number
    open_incidents: number
    in_progress_changes: number
    total: number
  }
  summary: HandoverSummary
  ack_comment: string
  acknowledged_by: string
  acknowledged_at: string | null
  created_at: string
}

export interface HandoverCreatePayload {
  incoming_operator: string
  notes: string
  shift_date?: string
}

interface BackendHandoverCounts {
  unresolved_alerts?: number
  open_incidents?: number
  in_progress_changes?: number
  total?: number
}

interface BackendHandoverBucket<T = Record<string, unknown>> {
  count?: number
  items?: T[]
}

interface BackendHandoverSummary {
  generated_at?: string
  unresolved_alerts?: BackendHandoverBucket<{ id?: number; rule_name?: string; severity?: string; message?: string }>
  open_incidents?: BackendHandoverBucket<{ id?: number; code?: string; title?: string; severity?: string }>
  in_progress_changes?: BackendHandoverBucket<{ id?: number; change_no?: string; title?: string; status?: string }>
  counts?: BackendHandoverCounts
}

interface BackendHandoverItem {
  id: number
  handover_no?: string
  shift_date?: string
  outgoing_operator?: string
  outgoing_role?: string
  incoming_operator?: string
  incoming_role?: string
  status?: string
  notes?: string
  counts?: BackendHandoverCounts
  summary?: BackendHandoverSummary
  ack_comment?: string
  acknowledged_by?: string
  acknowledged_at?: string | null
  created_at?: string
}

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
}

function mapHandover(raw: BackendHandoverItem): HandoverItem {
  const alertsBucket = raw.summary?.unresolved_alerts
  const incidentsBucket = raw.summary?.open_incidents
  const changesBucket = raw.summary?.in_progress_changes
  const alertItems = Array.isArray(alertsBucket?.items) ? alertsBucket.items : []
  const incidentItems = Array.isArray(incidentsBucket?.items) ? incidentsBucket.items : []
  const changeItems = Array.isArray(changesBucket?.items) ? changesBucket.items : []
  const unresolvedAlerts = Number(raw.counts?.unresolved_alerts ?? alertsBucket?.count ?? alertItems.length ?? 0)
  const openIncidents = Number(raw.counts?.open_incidents ?? incidentsBucket?.count ?? incidentItems.length ?? 0)
  const inProgressChanges = Number(raw.counts?.in_progress_changes ?? changesBucket?.count ?? changeItems.length ?? 0)
  const total = Number(
    raw.counts?.total ?? raw.summary?.counts?.total ?? unresolvedAlerts + openIncidents + inProgressChanges,
  )
  const counts = {
    unresolved_alerts: unresolvedAlerts,
    open_incidents: openIncidents,
    in_progress_changes: inProgressChanges,
    total,
  }
  return {
    id: Number(raw.id),
    handover_no: String(raw.handover_no || ''),
    shift_date: String(raw.shift_date || ''),
    outgoing_operator: String(raw.outgoing_operator || ''),
    outgoing_role: String(raw.outgoing_role || ''),
    incoming_operator: String(raw.incoming_operator || ''),
    incoming_role: String(raw.incoming_role || ''),
    status: String(raw.status || 'pending_ack'),
    notes: String(raw.notes || ''),
    counts,
    summary: {
      generated_at: raw.summary?.generated_at,
      unresolved_alerts: { count: unresolvedAlerts, items: alertItems },
      open_incidents: { count: openIncidents, items: incidentItems },
      in_progress_changes: { count: inProgressChanges, items: changeItems },
      counts,
    },
    ack_comment: String(raw.ack_comment || ''),
    acknowledged_by: String(raw.acknowledged_by || ''),
    acknowledged_at: raw.acknowledged_at ?? null,
    created_at: String(raw.created_at || ''),
  }
}

export async function listHandovers(): Promise<{
  items: HandoverItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendHandoverItem[] } | BackendHandoverItem[]>('/obs-collab/handovers', {
      timeoutMs: 6000,
    })
    const rows = Array.isArray(res) ? res : (res.items ?? [])
    return { items: rows.map(mapHandover), source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/obs-collab/handovers') }
  }
}

export async function createHandover(payload: HandoverCreatePayload): Promise<HandoverItem> {
  const body: Record<string, unknown> = {
    incoming_operator: payload.incoming_operator.trim(),
    notes: payload.notes.trim(),
  }
  if (payload.shift_date?.trim()) {
    body.shift_date = payload.shift_date.trim()
  }
  const created = await api.post<BackendHandoverItem>('/obs-collab/handovers', body)
  return mapHandover(created)
}

export async function acknowledgeHandover(id: number | string, comment = ''): Promise<HandoverItem> {
  const updated = await api.post<BackendHandoverItem>(`/obs-collab/handovers/${encodeURIComponent(String(id))}/ack`, {
    comment: comment.trim(),
  })
  return mapHandover(updated)
}
