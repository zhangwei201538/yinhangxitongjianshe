import { api } from '@/api/client'
import {
  mapBackendChange,
  type ChangeExecutionPayload,
  type ChangePostReviewPayload,
  type ChangeRequestCreatePayload,
  type ChangeRequestItem,
  type BackendChangeRequest,
  type ChangeStageConfigItem,
  type EmergencyExemptionPayload,
  type EmergencyExemptionRecord,
} from './itsm'

/**
 * ITSM authoritative write & workbench surface.
 * Host ownership (C3): `itsm_hub` only. Shared read-only surfaces stay in `itsm.ts`.
 */
export type {
  ChangeExecutionPayload,
  ChangePostReviewPayload,
  ChangeRequestCreatePayload,
  ChangeStageConfigItem,
  EmergencyExemptionPayload,
  EmergencyExemptionRecord,
} from './itsm'

function unwrapItem<T>(res: { item?: T } | T): T {
  if (res && typeof res === 'object' && 'item' in res && (res as { item?: T }).item) {
    return (res as { item: T }).item
  }
  return res as T
}

function toIsoUtcOrUndefined(raw?: string): string | undefined {
  const value = (raw || '').trim()
  if (!value) return undefined
  if (/(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return value
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString()
}

export async function createChangeRequest(payload: ChangeRequestCreatePayload): Promise<ChangeRequestItem> {
  const body: Record<string, unknown> = {
    title: payload.title.trim(),
    application: payload.app_code.trim(),
    system_tier: payload.app_tier,
    change_type: payload.change_level,
    impact_scope: payload.impact_summary.trim(),
    rollback_plan: payload.rollback_plan.trim(),
    cab_approvers: Array.from(new Set((payload.cab_approvers || []).map((s) => s.trim()).filter(Boolean))),
    emergency_exemption_no: (payload.freeze_exemption_ref || '').trim(),
  }
  if (payload.description?.trim()) body.description = payload.description.trim()
  const plannedStart = toIsoUtcOrUndefined(payload.planned_window_start)
  const plannedEnd = toIsoUtcOrUndefined(payload.planned_window_end)
  if (plannedStart) body.planned_start = plannedStart
  if (plannedEnd) body.planned_end = plannedEnd
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>('/itsm/changes', body)
  return mapBackendChange(unwrapItem(res))
}

export async function submitChangeRequest(crId: number): Promise<ChangeRequestItem> {
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(`/itsm/changes/${crId}/submit`, {})
  return mapBackendChange(unwrapItem(res))
}

export async function approveChangeRequest(
  crId: number,
  payload: { comment: string; approval_token?: string },
): Promise<ChangeRequestItem> {
  const body: { comment: string; approval_token?: string } = { comment: payload.comment.trim() }
  if (payload.approval_token) body.approval_token = payload.approval_token
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(
    `/itsm/changes/${crId}/approve`,
    body,
  )
  return mapBackendChange(unwrapItem(res))
}

export async function rejectChangeRequest(crId: number, payload: { comment: string }): Promise<ChangeRequestItem> {
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(`/itsm/changes/${crId}/reject`, {
    comment: payload.comment.trim(),
  })
  return mapBackendChange(unwrapItem(res))
}

export async function executeChangeRequest(crId: number): Promise<ChangeRequestItem> {
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(`/itsm/changes/${crId}/execute`, {})
  return mapBackendChange(unwrapItem(res))
}

export async function startPvtChangeRequest(crId: number): Promise<ChangeRequestItem> {
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(
    `/itsm/changes/${crId}/start-pvt`,
    {},
  )
  return mapBackendChange(unwrapItem(res))
}

export async function closeChangeRequestPvt(
  crId: number,
  payload: { result: 'passed' | 'failed'; summary: string; approval_token?: string },
): Promise<ChangeRequestItem> {
  const body: { result: 'passed' | 'failed'; summary: string; approval_token?: string } = {
    result: payload.result,
    summary: payload.summary.trim(),
  }
  if (payload.approval_token) body.approval_token = payload.approval_token
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(`/itsm/changes/${crId}/pvt`, body)
  return mapBackendChange(unwrapItem(res))
}

export async function rollbackChangeRequest(crId: number, payload: { reason: string }): Promise<ChangeRequestItem> {
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(`/itsm/changes/${crId}/rollback`, {
    reason: payload.reason.trim(),
  })
  return mapBackendChange(unwrapItem(res))
}

export async function configureChangeApprovals(crId: number, stages: ChangeStageConfigItem[]): Promise<unknown> {
  return api.post(`/itsm/changes/${crId}/approvals`, {
    stages: stages.map((item) => ({
      stage: item.stage.trim(),
      required_role: item.required_role,
    })),
  })
}

export async function decideChangeApprovalStage(
  crId: number,
  stage: string,
  payload: { decision: 'approved' | 'rejected'; comment: string },
): Promise<ChangeRequestItem> {
  const res = await api.post<{ item: BackendChangeRequest } | BackendChangeRequest>(
    `/itsm/changes/${crId}/approvals/${encodeURIComponent(stage)}/decide`,
    { decision: payload.decision, comment: payload.comment.trim() },
  )
  return mapBackendChange(unwrapItem(res))
}

export async function recordChangeExecution(crId: number, payload: ChangeExecutionPayload): Promise<unknown> {
  return api.post(`/itsm/changes/${crId}/executions`, {
    center: payload.center,
    external_run_ref: payload.external_run_ref.trim(),
    result: payload.result.trim(),
    evidence_digest: payload.evidence_digest.trim(),
  })
}

export async function submitChangePostReview(crId: number, payload: ChangePostReviewPayload): Promise<unknown> {
  return api.post(`/itsm/changes/${crId}/post-review`, {
    outcome: payload.outcome.trim(),
    incident_ref: (payload.incident_ref || '').trim(),
    lesson: payload.lesson.trim(),
    action_items: payload.action_items.map((item) => item.trim()).filter(Boolean),
  })
}

export async function createEmergencyExemption(payload: EmergencyExemptionPayload): Promise<EmergencyExemptionRecord> {
  const ticketId = Number(payload.ticket_id)
  if (!Number.isInteger(ticketId) || ticketId < 1) {
    throw new Error('工单 ID 必须为正整数')
  }
  const res = await api.post<{ item?: EmergencyExemptionRecord } | EmergencyExemptionRecord>(
    '/itsm/emergency-exemptions',
    {
      ticket_id: ticketId,
      reason: payload.reason.trim(),
      expires_at: toIsoUtcOrUndefined(payload.expires_at) || payload.expires_at.trim(),
      reviewer: payload.reviewer.trim(),
    },
  )
  return unwrapItem(res)
}

export type ProblemStatus = 'new' | 'assessing' | 'root_cause_known' | 'change_in_progress' | 'resolved' | 'closed'

export type KnowledgeStatus = 'draft' | 'in_review' | 'published' | 'retired'

export const PROBLEM_FLOW: readonly ProblemStatus[] = [
  'new',
  'assessing',
  'root_cause_known',
  'change_in_progress',
  'resolved',
  'closed',
]

export interface ProblemRecord {
  id: number
  problem_no: string
  title: string
  description: string
  severity: string
  status: ProblemStatus
  application_id: number | null
  service_id: number | null
  owner: string
  assigned_to: string
  root_cause: string
  workaround: string
  evidence: Array<Record<string, unknown>>
  change_ref: string | null
  execution_ref: string | null
  execution_evidence_digest: string | null
  resolution_summary: string
  reopen_reason: string | null
  reopen_count: number
  workflow_instance_id: number | null
  correlation_id: string
  created_by: string
  created_at: string
  updated_at: string
  resolved_at: string | null
  closed_at: string | null
}

export interface ProblemIncidentLink {
  id: number
  problem_id: number
  incident_source: 'major_incident_report' | 'obs_incident' | 'external'
  incident_id: number | null
  incident_ref: string
  evidence_digest: string
  linked_by: string
  created_at: string
}

export interface KnownErrorRecord {
  id: number
  known_error_no: string
  problem_id: number | null
  title: string
  symptom: string
  root_cause: string
  workaround: string
  status: KnowledgeStatus
  workflow_instance_id: number | null
  created_by: string
  reviewed_by: string
  published_at: string | null
  retired_at: string | null
  retire_reason: string | null
  created_at: string
  updated_at: string
}

export interface KnowledgeArticleRecord {
  id: number
  article_no: string
  title: string
  summary: string
  content: string
  category: string
  status: KnowledgeStatus
  workflow_instance_id: number | null
  author: string
  reviewer: string
  published_at: string | null
  retired_at: string | null
  retire_reason: string | null
  created_at: string
  updated_at: string
}

export type ImprovementStatus = 'open' | 'in_progress' | 'completed' | 'cancelled'
export type ImprovementPriority = 'low' | 'medium' | 'high' | 'critical'

export interface ImprovementActionRecord {
  id: number
  action_no: string
  title: string
  description: string
  source_type: 'post_review' | 'incident' | 'problem' | 'known_error'
  source_ref: string
  problem_id: number | null
  owner: string
  priority: ImprovementPriority
  status: ImprovementStatus
  due_at: string | null
  completed_at: string | null
  created_by: string
  created_at: string
  updated_at: string
}

export interface SlaCalendarRecord {
  id: number
  code: string
  name: string
  timezone: string
  weekly_schedule: Record<string, Array<[string, string]>>
  holidays: string[]
  enabled: boolean
  created_at: string
  updated_at: string
}

export interface SlaEscalationRule {
  at_percent: number
  level: number
  notify_roles: string[]
}

export interface SlaPolicyRecord {
  id: number
  code: string
  name: string
  description: string
  service_id: number | null
  severity: string
  response_minutes: number
  resolution_minutes: number
  calendar_id: number
  pause_statuses: string[]
  escalation_rules: SlaEscalationRule[]
  enabled: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface SlaTrackerRecord {
  id: number
  tracker_id: number
  policy_id: number
  policy_code: string
  calendar_id: number
  subject_type: string
  subject_id: number
  started_at: string
  paused_at: string | null
  pause_reason: string | null
  paused: boolean
  state: string
  last_state: string
  elapsed_seconds: number
  remaining_seconds: number | null
  resolution_remaining_seconds: number | null
  response_remaining_seconds: number | null
  breached: boolean
  resolution_breached: boolean
  response_breached: boolean
  escalation_level: number
  consumed_percent: number
  projected_due_at: string | null
  evaluated_at: string
  updated_at: string
}

export interface OrganizationRecord {
  id: number
  code: string
  name: string
  parent_id: number | null
  status: string
  owner: string
  description: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface VendorRecord {
  id: number
  code: string
  name: string
  status: string
  risk_level: string
  contact_ref: string
  description: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface ServiceCatalogRecord {
  id: number
  code: string
  name: string
  description: string
  criticality: string
  status: string
  owning_org_id: number
  vendor_id: number
  owner_username: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface MasterDataListEnvelope<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface IncidentWriteResult {
  id: number
  incident_no?: string
  status?: string
}

export const itsmPortalApi = {
  // Problems
  listProblems: () => api.get<{ items: ProblemRecord[]; total: number }>('/itsm/problems'),
  getProblem: async (problemId: number) =>
    unwrapItem(await api.get<{ item: ProblemRecord }>(`/itsm/problems/${problemId}`)),
  createProblem: async (payload: {
    title: string
    description?: string
    severity?: string
    owner?: string
    assigned_to?: string
    root_cause?: string
    workaround?: string
    application_id?: number
    service_id?: number
    evidence?: Array<Record<string, unknown>>
  }) => unwrapItem(await api.post<{ item: ProblemRecord }>('/itsm/problems', payload)),
  transitionProblem: async (
    problemId: number,
    payload: {
      status: ProblemStatus
      root_cause?: string
      workaround?: string
      resolution_summary?: string
      evidence?: Array<Record<string, unknown>>
    },
  ) => unwrapItem(await api.post<{ item: ProblemRecord }>(`/itsm/problems/${problemId}/transition`, payload)),
  reopenProblem: async (problemId: number, reason: string) =>
    unwrapItem(await api.post<{ item: ProblemRecord }>(`/itsm/problems/${problemId}/reopen`, { reason })),
  listProblemIncidents: (problemId: number) =>
    api.get<{ items: ProblemIncidentLink[]; total: number }>(`/itsm/problems/${problemId}/incidents`),
  linkProblemIncident: async (
    problemId: number,
    payload: {
      incident_source: 'major_incident_report' | 'obs_incident' | 'external'
      incident_id?: number
      incident_ref: string
      evidence_digest: string
    },
  ) => unwrapItem(await api.post<{ item: ProblemIncidentLink }>(`/itsm/problems/${problemId}/incidents`, payload)),
  setProblemChangeReference: async (
    problemId: number,
    payload: { change_ref?: string; execution_ref?: string; evidence_digest?: string },
  ) => unwrapItem(await api.post<{ item: ProblemRecord }>(`/itsm/problems/${problemId}/change-reference`, payload)),
  // Known errors
  listKnownErrors: () => api.get<{ items: KnownErrorRecord[]; total: number }>('/itsm/known-errors'),
  createKnownError: async (payload: {
    title: string
    symptom?: string
    root_cause?: string
    workaround?: string
    problem_id?: number
  }) => unwrapItem(await api.post<{ item: KnownErrorRecord }>('/itsm/known-errors', payload)),
  submitKnownErrorReview: async (knownErrorId: number) =>
    unwrapItem(await api.post<{ item: KnownErrorRecord }>(`/itsm/known-errors/${knownErrorId}/submit-review`, {})),
  retireKnownError: async (knownErrorId: number, reason: string) =>
    unwrapItem(
      await api.post<{ item: KnownErrorRecord }>(`/itsm/known-errors/${knownErrorId}/retire`, {
        reason,
      }),
    ),
  // Knowledge
  listKnowledge: () => api.get<{ items: KnowledgeArticleRecord[]; total: number }>('/itsm/knowledge'),
  createKnowledge: async (payload: {
    title: string
    summary?: string
    content: string
    category?: string
    author?: string
  }) => unwrapItem(await api.post<{ item: KnowledgeArticleRecord }>('/itsm/knowledge', payload)),
  submitKnowledgeReview: async (articleId: number) =>
    unwrapItem(await api.post<{ item: KnowledgeArticleRecord }>(`/itsm/knowledge/${articleId}/submit-review`, {})),
  retireKnowledge: async (articleId: number, reason: string) =>
    unwrapItem(
      await api.post<{ item: KnowledgeArticleRecord }>(`/itsm/knowledge/${articleId}/retire`, {
        reason,
      }),
    ),
  // Improvement actions
  listImprovementActions: () =>
    api.get<{ items: ImprovementActionRecord[]; total: number }>('/itsm/improvement-actions'),
  createImprovementAction: async (payload: {
    title: string
    description?: string
    source_type: 'post_review' | 'incident' | 'problem' | 'known_error'
    source_ref: string
    problem_id?: number
    owner?: string
    priority?: ImprovementPriority
    status?: ImprovementStatus
  }) => unwrapItem(await api.post<{ item: ImprovementActionRecord }>('/itsm/improvement-actions', payload)),
  patchImprovementAction: async (
    actionId: number,
    payload: {
      title?: string
      description?: string
      owner?: string
      priority?: ImprovementPriority
      status?: ImprovementStatus
    },
  ) => unwrapItem(await api.patch<{ item: ImprovementActionRecord }>(`/itsm/improvement-actions/${actionId}`, payload)),
  // SLA (backend business-calendar computed)
  listSlaCalendars: () => api.get<{ items: SlaCalendarRecord[]; total: number }>('/itsm/sla/calendars'),
  createSlaCalendar: async (payload: {
    code: string
    name: string
    timezone: string
    weekly_schedule: Record<string, Array<[string, string]>>
    holidays?: string[]
  }) => unwrapItem(await api.post<{ item: SlaCalendarRecord }>('/itsm/sla/calendars', payload)),
  listSlaPolicies: () => api.get<{ items: SlaPolicyRecord[]; total: number }>('/itsm/sla/policies'),
  createSlaPolicy: async (payload: {
    code: string
    name: string
    description?: string
    severity?: string
    response_minutes: number
    resolution_minutes: number
    calendar_id: number
    pause_statuses?: string[]
  }) => unwrapItem(await api.post<{ item: SlaPolicyRecord }>('/itsm/sla/policies', payload)),
  listSlaTrackers: () => api.get<{ items: SlaTrackerRecord[]; total: number }>('/itsm/sla/trackers'),
  startSlaTracker: async (payload: {
    policy_id: number
    subject_type: 'problem' | 'improvement' | 'knowledge'
    subject_id: number
  }) => unwrapItem(await api.post<{ item: SlaTrackerRecord }>('/itsm/sla/trackers', payload)),
  pauseSlaTracker: async (trackerId: number, reason: string) =>
    unwrapItem(await api.post<{ item: SlaTrackerRecord }>(`/itsm/sla/trackers/${trackerId}/pause`, { reason })),
  resumeSlaTracker: async (trackerId: number) =>
    unwrapItem(await api.post<{ item: SlaTrackerRecord }>(`/itsm/sla/trackers/${trackerId}/resume`, {})),
  evaluateSlaTracker: async (trackerId: number) =>
    unwrapItem(await api.post<{ item: SlaTrackerRecord }>(`/itsm/sla/trackers/${trackerId}/evaluate`, {})),
  // Incident writes (authoritative on itsm_hub)
  createIncident: async (payload: {
    title: string
    severity?: string
    application?: string
    summary?: string
    impact_scope?: string
    root_cause?: string
    action_items?: Array<Record<string, unknown>>
  }) => api.post<{ item: IncidentWriteResult } | IncidentWriteResult>('/itsm/incidents', payload),
  updateIncident: async (
    incidentId: number,
    payload: { title?: string; severity?: string; root_cause?: string; regulatory_report?: string; status?: string },
  ) => api.put(`/itsm/incidents/${incidentId}`, payload),
  closeIncident: async (incidentId: number) => api.post(`/itsm/incidents/${incidentId}/close`, {}),
  closeIncidentAction: async (incidentId: number, actionIndex: number, completionNote: string) =>
    api.post(`/itsm/incidents/${incidentId}/actions/${actionIndex}/close`, {
      completion_note: completionNote,
    }),
  // Master data registry
  listOrganizations: () => api.get<MasterDataListEnvelope<OrganizationRecord>>('/master-data/organizations'),
  createOrganization: async (payload: { code: string; name: string; owner?: string; description?: string }) =>
    api.post<OrganizationRecord>('/master-data/organizations', payload),
  patchOrganization: async (
    id: number,
    payload: { code?: string; name?: string; owner?: string; description?: string; status?: string },
  ) => api.patch<OrganizationRecord>(`/master-data/organizations/${id}`, payload),
  listVendors: () => api.get<MasterDataListEnvelope<VendorRecord>>('/master-data/vendors'),
  createVendor: async (payload: {
    code: string
    name: string
    risk_level?: string
    contact_ref?: string
    description?: string
  }) => api.post<VendorRecord>('/master-data/vendors', payload),
  patchVendor: async (
    id: number,
    payload: {
      code?: string
      name?: string
      status?: string
      risk_level?: string
      contact_ref?: string
      description?: string
    },
  ) => api.patch<VendorRecord>(`/master-data/vendors/${id}`, payload),
  listServiceCatalog: () => api.get<MasterDataListEnvelope<ServiceCatalogRecord>>('/master-data/service-catalog'),
  createServiceCatalog: async (payload: {
    code: string
    name: string
    owning_org_id: number
    vendor_id: number
    criticality?: string
    owner_username?: string
    description?: string
  }) => api.post<ServiceCatalogRecord>('/master-data/service-catalog', payload),
  patchServiceCatalog: async (
    id: number,
    payload: { name?: string; status?: string; criticality?: string; description?: string },
  ) => api.patch<ServiceCatalogRecord>(`/master-data/service-catalog/${id}`, payload),
}
