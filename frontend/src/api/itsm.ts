import { api } from '@/api/client'
import type { SubsystemKey } from '@/config/subsystems'

export type DataSourceStatus = 'live' | 'unavailable'

export type InboxCategory = 'approval' | 'dual_control' | 'incident'

export interface InboxItem {
  id: string
  category: InboxCategory
  title: string
  subtitle: string
  priority: 'P1' | 'P2' | 'P3' | 'normal'
  app_code?: string
  env?: 'dev' | 'preprod' | 'prod'
  subsystem: SubsystemKey
  target_path: string
  resource_id?: string
  applicant?: string
  created_at: string
  read?: boolean
}

export interface InboxResponse {
  unread_count: number
  p1_unclaimed_count?: number
  items: InboxItem[]
  source?: DataSourceStatus
  message?: string
  counts?: Record<string, number>
}

export interface InboxUnreadSummary {
  unread_count: number
  p1_unclaimed_count: number
  source: DataSourceStatus
}

export type ChangeLevel = 'standard' | 'major' | 'emergency'
export type ChangeStatus =
  'draft' | 'pending_cab' | 'approved' | 'executing' | 'pvt_pending' | 'closed' | 'failed' | 'rolled_back' | 'rejected'

export const POST_REVIEW_OUTCOMES = ['succeeded', 'partial', 'failed', 'rolled_back'] as const
export type ChangePostReviewOutcome = (typeof POST_REVIEW_OUTCOMES)[number]

export const EXECUTION_RESULTS = ['succeeded', 'passed', 'failed', 'rolled_back'] as const
export type ChangeExecutionResult = (typeof EXECUTION_RESULTS)[number]

export interface ChangeApprovalRecord {
  id?: number
  stage: string
  required_role?: string
  level?: number
  approver: string
  reviewer?: string
  decision: 'approved' | 'rejected' | 'pending'
  comment: string
  aam_verified?: boolean
  approval_token_ref?: string
  decided_at: string | null
}

export interface ChangeStageConfigItem {
  stage: string
  required_role: 'operator' | 'admin'
}

export interface ChangeCalendarFreezeWindow {
  id?: number | string
  title?: string
  name?: string
  application?: string
  start?: string
  end?: string
  starts_at?: string
  ends_at?: string
  reason?: string
}

export interface ChangeCalendarConflict {
  application?: string
  window?: string
  detail?: string
  reason?: string
  change_ids?: Array<number | string>
}

export interface ChangeCalendarResponse {
  freeze_windows: ChangeCalendarFreezeWindow[]
  changes: ChangeRequestItem[]
  capacity_conflicts: ChangeCalendarConflict[]
  source: DataSourceStatus
  message?: string
}

export interface ChangeExecutionPayload {
  center: 'release' | 'pipeline' | 'manual'
  external_run_ref: string
  result: string
  evidence_digest: string
}

export interface ChangePostReviewPayload {
  outcome: string
  incident_ref?: string
  lesson: string
  action_items: string[]
}

export interface EmergencyExemptionPayload {
  ticket_id: number
  reason: string
  expires_at: string
  reviewer: string
}

export interface EmergencyExemptionRecord {
  id: number
  exemption_no: string
  ticket_id: number
  reason: string
  expires_at: string
  reviewer: string
  status: string
  active: boolean
  post_review_id?: number | null
  reviewed_at?: string | null
  created_by?: string
  created_at?: string
}

export interface ChangeMetricsResponse {
  active_freeze_windows: number | null
  avg_approval_hours: number | null
  change_success_rate: number | null
  rollback_rate: number | null
  unreviewed_count: number | null
  source: DataSourceStatus
  message?: string
}

export interface ChangeRequestItem {
  id: number
  cr_number: string
  title: string
  description?: string
  app_code: string
  app_tier: 'A' | 'B' | 'C' | string
  env?: 'dev' | 'preprod' | 'prod'
  change_level: ChangeLevel
  status: ChangeStatus
  impact_summary: string
  rollback_plan: string
  planned_window_start: string
  planned_window_end: string
  freeze_exemption_ref?: string
  requester: string
  cab_approvers: string[]
  dual_approval_required: boolean
  required_approvals: number
  cab_approvals: ChangeApprovalRecord[]
  pvt_result?: 'passed' | 'failed' | 'rolled_back' | string
  pvt_note?: string
  pvt_verified_by?: string
  pvt_verified_at?: string | null
  created_at: string
  updated_at?: string
}

export interface ChangeRequestCreatePayload {
  title: string
  description?: string
  app_code: string
  app_tier: 'A' | 'B' | 'C'
  change_level: ChangeLevel
  impact_summary: string
  rollback_plan: string
  planned_window_start?: string
  planned_window_end?: string
  freeze_exemption_ref?: string
  cab_approvers: string[]
}

export interface ActionItemRecord {
  id: string
  title: string
  owner: string
  due_date: string
  status: 'open' | 'in_progress' | 'done'
}

export type RegulatoryReportStatus = 'reported' | 'not_recorded'

export interface MajorIncidentReportItem {
  id: number
  incident_code: string
  title: string
  severity: 'P1' | 'P2' | 'P3' | 'P4' | string
  status: 'open' | 'investigating' | 'reported' | 'correcting' | 'closed' | string
  affected_systems: string[]
  impact_scope?: string
  commander: string
  regulatory_report?: string
  regulatory_report_status: RegulatoryReportStatus
  regulatory_deadline?: string | null
  started_at: string
  rca_summary: string
  action_items: ActionItemRecord[]
}

interface BackendChangeApproval {
  id?: number
  change_id?: number
  stage?: string
  required_role?: string
  approver?: string
  reviewer?: string
  level?: number
  decision?: string
  comment?: string
  aam_verified?: boolean
  decided_at?: string | null
  created_at?: string | null
}

export interface BackendChangeRequest {
  id: number
  change_no?: string
  title?: string
  description?: string
  change_type?: string
  application_id?: number | null
  application?: string
  system_tier?: string
  system_classification?: string
  impact_scope?: string
  rollback_plan?: string
  planned_start?: string | null
  planned_end?: string | null
  status?: string
  applicant?: string
  cab_approvers?: string[]
  dual_approval_required?: boolean
  required_approvals?: number
  emergency_exemption_no?: string
  emergency_exemption_note?: string
  pvt_result?: string
  pvt_summary?: string
  pvt_verified_by?: string | null
  pvt_verified_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  approvals?: BackendChangeApproval[]
}

interface BackendActionItem {
  id?: number | string
  title?: string
  owner?: string
  due_date?: string
  status?: string
}

interface BackendMajorIncident {
  id: number
  incident_no?: string
  title?: string
  severity?: string
  application?: string
  summary?: string
  impact_scope?: string
  regulatory_report?: string
  root_cause?: string
  rca?: string
  action_items?: BackendActionItem[]
  status?: string
  detected_at?: string | null
  created_by?: string | null
}

interface BackendInboxItem {
  id: string
  type?: string
  source?: string
  entity_id?: number | string
  approval_id?: number
  title?: string
  description?: string
  priority?: string
  status?: string
  created_at?: string | null
  link?: string
  actions?: string[]
}

interface BackendInboxResponse {
  generated_at?: string
  user?: string
  counts?: Record<string, number>
  items?: BackendInboxItem[]
}

const VALID_CHANGE_LEVELS = new Set<ChangeLevel>(['standard', 'major', 'emergency'])
const VALID_CHANGE_STATUSES = new Set<ChangeStatus>([
  'draft',
  'pending_cab',
  'approved',
  'executing',
  'pvt_pending',
  'closed',
  'failed',
  'rolled_back',
  'rejected',
])

export function defaultPostReviewOutcome(
  change: Pick<ChangeRequestItem, 'status' | 'pvt_result'>,
): ChangePostReviewOutcome {
  if (change.status === 'rolled_back' || change.pvt_result === 'rolled_back') return 'rolled_back'
  if (change.status === 'failed' || change.pvt_result === 'failed') return 'failed'
  return 'succeeded'
}
const VALID_PRIORITIES = new Set<InboxItem['priority']>(['P1', 'P2', 'P3', 'normal'])

const LINK_PREFIX_TO_SUBSYSTEM: ReadonlyArray<[string, SubsystemKey]> = [
  ['/aam', 'aam'],
  ['/dev-release', 'dev-release'],
  ['/release-audit', 'release-audit'],
  ['/infra', 'infra'],
  ['/obs', 'obs'],
  ['/itsm', 'itsm'],
]

const SOURCE_TO_SUBSYSTEM: Record<string, SubsystemKey> = {
  aam: 'aam',
  'dev-release': 'dev-release',
  'release-audit': 'release-audit',
  infra: 'infra',
  alerting: 'infra',
  obs: 'obs',
  itsm: 'itsm',
}

function errorText(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return `${fallback}：${err.message}`
  return fallback
}

function mapApproval(raw: BackendChangeApproval): ChangeApprovalRecord {
  const decision = raw.decision === 'approved' || raw.decision === 'rejected' ? raw.decision : 'pending'
  const verified = Boolean(raw.aam_verified)
  const stage =
    typeof raw.stage === 'string' && raw.stage.trim()
      ? raw.stage.trim()
      : typeof raw.level === 'number'
        ? `第 ${raw.level} 级会签`
        : 'CAB 会签'
  const reviewer = raw.reviewer || raw.approver || ''
  return {
    id: raw.id,
    level: raw.level,
    stage,
    required_role: raw.required_role || '',
    approver: reviewer,
    reviewer,
    decision,
    comment: raw.comment || '',
    aam_verified: verified,
    approval_token_ref: verified ? '已核验' : '',
    decided_at: raw.decided_at ?? null,
  }
}

export function mapBackendChange(raw: BackendChangeRequest): ChangeRequestItem {
  const levelRaw = String(raw.change_type || 'standard').toLowerCase() as ChangeLevel
  const statusRaw = String(raw.status || 'draft').toLowerCase() as ChangeStatus
  return {
    id: Number(raw.id),
    cr_number: raw.change_no || '',
    title: raw.title || '',
    description: raw.description || '',
    app_code: raw.application || '',
    app_tier: raw.system_tier || '',
    change_level: VALID_CHANGE_LEVELS.has(levelRaw) ? levelRaw : 'standard',
    status: VALID_CHANGE_STATUSES.has(statusRaw) ? statusRaw : 'draft',
    impact_summary: raw.impact_scope || '',
    rollback_plan: raw.rollback_plan || '',
    planned_window_start: raw.planned_start || '',
    planned_window_end: raw.planned_end || '',
    freeze_exemption_ref: raw.emergency_exemption_no || '',
    requester: raw.applicant || '',
    cab_approvers: Array.isArray(raw.cab_approvers) ? raw.cab_approvers.map(String) : [],
    dual_approval_required: Boolean(raw.dual_approval_required),
    required_approvals: typeof raw.required_approvals === 'number' ? raw.required_approvals : 1,
    cab_approvals: Array.isArray(raw.approvals) ? raw.approvals.map(mapApproval) : [],
    pvt_result: raw.pvt_result || undefined,
    pvt_note: raw.pvt_summary || '',
    pvt_verified_by: raw.pvt_verified_by || undefined,
    pvt_verified_at: raw.pvt_verified_at ?? null,
    created_at: raw.created_at || '',
    updated_at: raw.updated_at ?? undefined,
  }
}

export function mapBackendIncident(raw: BackendMajorIncident): MajorIncidentReportItem {
  const regulatoryReport = (raw.regulatory_report || '').trim()
  const application = (raw.application || '').trim()
  const actions: ActionItemRecord[] = Array.isArray(raw.action_items)
    ? raw.action_items.map((item, idx) => {
        const s = String(item.status || 'open').toLowerCase()
        const status: ActionItemRecord['status'] =
          s === 'closed' ? 'done' : s === 'in_progress' ? 'in_progress' : 'open'
        return {
          id: String(item.id ?? idx + 1),
          title: item.title || '',
          owner: item.owner || '',
          due_date: item.due_date || '',
          status,
        }
      })
    : []
  return {
    id: Number(raw.id),
    incident_code: raw.incident_no || '',
    title: raw.title || '',
    severity: raw.severity || '',
    status: raw.status || 'open',
    affected_systems: application ? [application] : [],
    impact_scope: raw.impact_scope || '',
    commander: raw.created_by || '',
    regulatory_report: regulatoryReport,
    regulatory_report_status: regulatoryReport ? 'reported' : 'not_recorded',
    regulatory_deadline: null,
    started_at: raw.detected_at || '',
    rca_summary: (raw.root_cause || '').trim() || (raw.rca || '').trim(),
    action_items: actions,
  }
}

function mapInboxCategory(rawType?: string): InboxCategory {
  if (rawType === 'dual_control') return 'dual_control'
  if (rawType === 'change_approval' || rawType === 'permission_request' || rawType === 'release_approval') {
    return 'approval'
  }
  return 'incident'
}

function deriveInboxSubsystem(link: string, source?: string): SubsystemKey {
  for (const [prefix, key] of LINK_PREFIX_TO_SUBSYSTEM) {
    if (link === prefix || link.startsWith(`${prefix}/`) || link.startsWith(`${prefix}?`)) return key
  }
  if (source && SOURCE_TO_SUBSYSTEM[source]) return SOURCE_TO_SUBSYSTEM[source]
  return 'release-audit'
}

function stripSubsystemPrefix(link: string): string {
  for (const [prefix] of LINK_PREFIX_TO_SUBSYSTEM) {
    if (link === prefix) return '/'
    if (link.startsWith(`${prefix}/`) || link.startsWith(`${prefix}?`)) {
      const rest = link.slice(prefix.length)
      return rest.startsWith('/') ? rest || '/' : `/${rest}`
    }
  }
  return link
}

function canonicalizeInboxTargetPath(raw: BackendInboxItem, stripped: string): string {
  const entityId = raw.entity_id !== undefined && raw.entity_id !== null ? String(raw.entity_id).trim() : ''
  const [pathPart, queryPart = ''] = stripped.split('?', 2)
  const params = new URLSearchParams(queryPart)

  if (raw.type === 'alert') {
    params.set('tab', 'monitor-collab')
    params.set('view', 'alerts')
    if (entityId) params.set('alert', entityId)
    return `${pathPart || '/'}?${params.toString()}`
  }
  if (raw.type === 'incident') {
    params.set('tab', 'incident')
    if (entityId) params.set('incident', entityId)
    return `${pathPart || '/'}?${params.toString()}`
  }
  if (raw.type === 'permission_request') {
    params.set('tab', 'permissions')
    if (entityId) params.set('request', entityId)
    return `${pathPart || '/'}?${params.toString()}`
  }
  if (raw.type === 'release_approval') {
    params.set('tab', 'workbench')
    if (entityId && !params.get('approval')) params.set('approval', entityId)
    return `${pathPart || '/'}?${params.toString()}`
  }
  if (raw.type === 'change_approval') {
    params.set('tab', 'changes')
    if (entityId && !params.get('change') && !params.get('cr')) params.set('change', entityId)
    return `${pathPart || '/'}?${params.toString()}`
  }
  return stripped
}

export function mapBackendInboxItem(raw: BackendInboxItem): InboxItem {
  const safeLink =
    typeof raw.link === 'string' && raw.link.startsWith('/') && !raw.link.startsWith('//') ? raw.link : '/'
  const priorityRaw = String(raw.priority || '').trim() as InboxItem['priority']
  const stripped = stripSubsystemPrefix(safeLink)
  const isChangeApproval = raw.type === 'change_approval'
  return {
    id: String(raw.id),
    category: mapInboxCategory(raw.type),
    title: raw.title || '',
    subtitle: raw.description || '',
    priority: VALID_PRIORITIES.has(priorityRaw) ? priorityRaw : 'normal',
    subsystem: isChangeApproval ? 'itsm' : deriveInboxSubsystem(safeLink, raw.source),
    // Backend links carry the subsystem prefix (e.g. /release-audit?tab=itsm); each standalone
    // app serves its SPA at "/", and its catch-all redirect would drop the query string.
    target_path: canonicalizeInboxTargetPath(raw, stripped),
    resource_id: raw.entity_id !== undefined && raw.entity_id !== null ? String(raw.entity_id) : undefined,
    created_at: raw.created_at || '',
    read: false,
  }
}

function inboxReadStorageKey(username?: string): string {
  const safeUser = (username || 'anonymous')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_.-]/g, '_')
  return `aether-ops-inbox-read:${safeUser || 'anonymous'}`
}

export function loadLocalInboxReadIds(username?: string): Set<string> {
  try {
    const raw = window.localStorage.getItem(inboxReadStorageKey(username))
    if (!raw) return new Set()
    const parsed = JSON.parse(raw) as unknown
    if (!Array.isArray(parsed)) return new Set()
    return new Set(parsed.filter((v): v is string => typeof v === 'string'))
  } catch {
    return new Set()
  }
}

export function saveLocalInboxReadId(id: string, username?: string): Set<string> {
  const set = loadLocalInboxReadIds(username)
  set.add(id)
  // Keep bounded so localStorage never grows unbounded.
  const entries = Array.from(set).slice(-500)
  try {
    window.localStorage.setItem(inboxReadStorageKey(username), JSON.stringify(entries))
  } catch {
    // Storage may be full or disabled in restricted browser modes.
  }
  return new Set(entries)
}

export async function fetchUnifiedInbox(username?: string): Promise<InboxResponse> {
  try {
    const res = await api.get<BackendInboxResponse>('/itsm/inbox', { timeoutMs: 6000 })
    const localRead = loadLocalInboxReadIds(username)
    const items = Array.isArray(res.items)
      ? res.items.map((raw) => {
          const mapped = mapBackendInboxItem(raw)
          const backendRead = Boolean((raw as BackendInboxItem & { read?: boolean }).read)
          return { ...mapped, read: backendRead || localRead.has(mapped.id) }
        })
      : []
    const p1Unclaimed = items.filter((i) => !i.read && i.category === 'incident' && i.priority === 'P1').length
    return {
      unread_count: items.filter((i) => !i.read).length,
      p1_unclaimed_count: p1Unclaimed,
      items,
      counts: res.counts,
      source: 'live',
    }
  } catch (err) {
    return {
      unread_count: 0,
      p1_unclaimed_count: 0,
      items: [],
      source: 'unavailable',
      message: errorText(err, '未接入：/api/v1/itsm/inbox 暂不可用'),
    }
  }
}

interface BackendUnreadCountResponse {
  unread_count?: number
  p1_unclaimed_count?: number
  p1_unclaimed?: number
  p1_count?: number
  counts?: Record<string, number>
}

export async function fetchInboxUnreadCount(username?: string): Promise<InboxUnreadSummary> {
  try {
    const res = await api.get<BackendUnreadCountResponse>('/itsm/inbox/unread-count', { timeoutMs: 5000 })
    const unread = typeof res?.unread_count === 'number' ? Math.max(0, res.unread_count) : 0
    const p1 =
      typeof res?.p1_unclaimed_count === 'number'
        ? Math.max(0, res.p1_unclaimed_count)
        : typeof res?.p1_unclaimed === 'number'
          ? Math.max(0, res.p1_unclaimed)
          : typeof res?.p1_count === 'number'
            ? Math.max(0, res.p1_count)
            : typeof res?.counts?.p1_unclaimed === 'number'
              ? Math.max(0, res.counts.p1_unclaimed)
              : 0
    return { unread_count: unread, p1_unclaimed_count: p1, source: 'live' }
  } catch {
    // Graceful degradation when D-33 unread-count endpoint is not mounted yet.
    const fallback = await fetchUnifiedInbox(username)
    return {
      unread_count: fallback.unread_count,
      p1_unclaimed_count: fallback.p1_unclaimed_count ?? 0,
      source: fallback.source ?? 'unavailable',
    }
  }
}

export async function markInboxItemRead(id: string, username?: string): Promise<{ persisted: 'backend' | 'local' }> {
  saveLocalInboxReadId(id, username)
  try {
    await api.post(`/itsm/inbox/${encodeURIComponent(id)}/read`, {}, { timeoutMs: 5000 })
    return { persisted: 'backend' }
  } catch {
    // Endpoint not ready (404/network): already persisted in user-scoped localStorage.
    return { persisted: 'local' }
  }
}

export async function listChangeRequests(): Promise<{
  items: ChangeRequestItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendChangeRequest[] } | BackendChangeRequest[]>('/itsm/changes', {
      timeoutMs: 6000,
    })
    const rows = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items: rows.map(mapBackendChange), source: 'live' }
  } catch (err) {
    return {
      items: [],
      source: 'unavailable',
      message: errorText(err, '未接入：/api/v1/itsm/changes 暂不可用'),
    }
  }
}

export async function listMajorIncidents(): Promise<{
  items: MajorIncidentReportItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendMajorIncident[] } | BackendMajorIncident[]>('/itsm/incidents', {
      timeoutMs: 6000,
    })
    const rows = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items: rows.map(mapBackendIncident), source: 'live' }
  } catch (err) {
    return {
      items: [],
      source: 'unavailable',
      message: errorText(err, '未接入：/api/v1/itsm/incidents 暂不可用'),
    }
  }
}

export async function fetchChangeCalendar(params?: {
  application?: string
  from?: string
  to?: string
}): Promise<ChangeCalendarResponse> {
  const sp = new URLSearchParams()
  if (params?.application) sp.set('application', params.application)
  if (params?.from) sp.set('from', params.from)
  if (params?.to) sp.set('to', params.to)
  const qs = sp.toString() ? `?${sp.toString()}` : ''
  try {
    const res = await api.get<{
      freeze_windows?: ChangeCalendarFreezeWindow[]
      changes?: BackendChangeRequest[]
      capacity_conflicts?: ChangeCalendarConflict[]
    }>(`/itsm/calendar${qs}`, { timeoutMs: 6000 })
    return {
      freeze_windows: Array.isArray(res?.freeze_windows) ? res.freeze_windows : [],
      changes: Array.isArray(res?.changes) ? res.changes.map(mapBackendChange) : [],
      capacity_conflicts: Array.isArray(res?.capacity_conflicts) ? res.capacity_conflicts : [],
      source: 'live',
    }
  } catch (err) {
    const statusSuffix =
      err && typeof err === 'object' && 'status' in err && typeof (err as { status?: unknown }).status === 'number'
        ? `（HTTP ${(err as { status: number }).status}）`
        : ''
    return {
      freeze_windows: [],
      changes: [],
      capacity_conflicts: [],
      source: 'unavailable',
      message: `${errorText(err, '未接入：/api/v1/itsm/calendar 暂不可用')}${statusSuffix}`,
    }
  }
}

export async function fetchChangeMetrics(): Promise<ChangeMetricsResponse> {
  try {
    const res = await api.get<{
      active_freeze_windows?: number | null
      avg_approval_hours?: number | null
      change_success_rate?: number | null
      rollback_rate?: number | null
      unreviewed_count?: number | null
    }>('/itsm/changes/metrics', { timeoutMs: 5000 })
    return {
      active_freeze_windows: typeof res?.active_freeze_windows === 'number' ? res.active_freeze_windows : null,
      avg_approval_hours: typeof res?.avg_approval_hours === 'number' ? res.avg_approval_hours : null,
      change_success_rate: typeof res?.change_success_rate === 'number' ? res.change_success_rate : null,
      rollback_rate: typeof res?.rollback_rate === 'number' ? res.rollback_rate : null,
      unreviewed_count: typeof res?.unreviewed_count === 'number' ? res.unreviewed_count : null,
      source: 'live',
    }
  } catch (err) {
    return {
      active_freeze_windows: null,
      avg_approval_hours: null,
      change_success_rate: null,
      rollback_rate: null,
      unreviewed_count: null,
      source: 'unavailable',
      message: errorText(err, '未接入：/api/v1/itsm/changes/metrics 暂不可用'),
    }
  }
}
