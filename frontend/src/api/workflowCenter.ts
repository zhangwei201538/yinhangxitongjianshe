import { api } from '@/api/client'

/**
 * Unified workflow center API module.
 * Host ownership (C3): `itsm_hub` only. All decisions come from the real workflow engine.
 */
export type WorkflowInstanceStatus = 'running' | 'approved' | 'rejected' | 'timed_out' | 'cancelled'
export type WorkflowOutcome = 'pending' | 'approved' | 'rejected' | 'unknown'
export type WorkflowApprovalMode = 'all' | 'any'
export type WorkflowStageStatus = 'pending' | 'active' | 'approved' | 'rejected' | 'skipped' | 'timed_out'

export interface WorkflowStageSpec {
  stage_key: string
  name: string
  approval_mode: WorkflowApprovalMode
  required_roles: string[]
  required_count?: number | null
  due_minutes?: number | null
  escalation_target?: string | null
}

export interface WorkflowDefinitionRecord {
  id: number
  key: string
  version: number
  name: string
  description: string
  stages: WorkflowStageSpec[]
  status: 'active' | 'retired'
  created_by: string
  created_at: string
}

export interface WorkflowStageRecord {
  id: number
  instance_id: number
  stage_key: string
  name: string
  position: number
  approval_mode: WorkflowApprovalMode
  required_roles: string[]
  status: WorkflowStageStatus
  required_count: number
  decided_count: number
  due_at: string | null
  escalated_at: string | null
  escalation_target: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
}

export interface WorkflowDecisionRecord {
  id: number
  instance_id: number
  stage_id: number
  reviewer: string
  acted_as: string | null
  decision: 'approve' | 'reject'
  comment: string
  evidence: Record<string, unknown>
  correlation_id: string
  created_at: string
}

export interface WorkflowEventRecord {
  id: number
  instance_id: number
  stage_id: number | null
  event_type: string
  payload: Record<string, unknown>
  correlation_id: string
  created_at: string
}

export interface WorkflowInstanceSummary {
  id: number
  instance_no: string
  definition_id: number
  definition_key: string
  definition_version: number
  business_type: string
  business_id: string
  title: string
  status: WorkflowInstanceStatus
  outcome: WorkflowOutcome
  current_stage: string | null
  context: Record<string, unknown>
  correlation_id: string
  idempotency_key: string
  created_by: string
  created_at: string
  updated_at: string
  completed_at: string | null
}

export interface WorkflowInstanceDetail extends WorkflowInstanceSummary {
  stages: WorkflowStageRecord[]
  decisions: WorkflowDecisionRecord[]
  events: WorkflowEventRecord[]
}

export interface WorkflowDelegationRecord {
  id: number
  delegator: string
  delegate: string
  workflow_key: string | null
  starts_at: string
  ends_at: string
  enabled: boolean
  active: boolean
  reason: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface WorkflowDecisionInput {
  decision: 'approve' | 'reject'
  comment: string
  evidence?: Record<string, unknown>
}

export interface WorkflowDelegationInput {
  delegate: string
  starts_at: string
  ends_at: string
  enabled?: boolean
  reason?: string
  delegator?: string
}

function unwrapItem<T>(res: { item?: T } | T): T {
  if (res && typeof res === 'object' && 'item' in res && (res as { item?: T }).item) {
    return (res as { item: T }).item
  }
  return res as T
}

export const workflowCenterApi = {
  listDefinitions: () => api.get<{ items: WorkflowDefinitionRecord[]; total: number }>('/workflow/definitions'),
  registerDefinition: async (payload: {
    key: string
    version: number
    name: string
    description?: string
    stages: WorkflowStageSpec[]
  }) => unwrapItem(await api.post<{ item: WorkflowDefinitionRecord }>('/workflow/definitions', payload)),
  listInstances: () => api.get<{ items: WorkflowInstanceSummary[]; total: number }>('/workflow/instances'),
  startInstance: async (payload: {
    definition_key: string
    business_type: string
    business_id: string | number
    title?: string
    context?: Record<string, unknown>
    idempotency_key?: string
  }) => unwrapItem(await api.post<{ item: WorkflowInstanceDetail }>('/workflow/instances', payload)),
  getInstance: async (instanceId: number) =>
    unwrapItem(await api.get<{ item: WorkflowInstanceDetail }>(`/workflow/instances/${instanceId}`)),
  decide: (instanceId: number, stageKey: string, payload: WorkflowDecisionInput) =>
    api.post<{ item: WorkflowDecisionRecord; instance: WorkflowInstanceDetail }>(
      `/workflow/instances/${instanceId}/stages/${encodeURIComponent(stageKey)}/decisions`,
      payload,
    ),
  delegate: async (instanceId: number, payload: WorkflowDelegationInput) =>
    unwrapItem(
      await api.post<{ item: WorkflowDelegationRecord }>(`/workflow/instances/${instanceId}/delegate`, payload),
    ),
  listDelegations: () => api.get<{ items: WorkflowDelegationRecord[]; total: number }>('/workflow/delegations'),
  createDelegation: async (payload: WorkflowDelegationInput & { workflow_key?: string }) =>
    unwrapItem(await api.post<{ item: WorkflowDelegationRecord }>('/workflow/delegations', payload)),
}
