import { api } from '@/api/client'

export type InboxCategory = 'approval' | 'dual_control' | 'incident'

export interface InboxItem {
  id: string
  category: InboxCategory
  title: string
  subtitle: string
  priority: 'P1' | 'P2' | 'P3' | 'normal'
  app_code?: string
  env?: 'dev' | 'preprod' | 'prod'
  subsystem: 'aam' | 'dev-release' | 'release-audit' | 'infra' | 'obs'
  target_path: string
  resource_id?: string
  applicant?: string
  created_at: string
  read?: boolean
  mock?: boolean
}

export interface InboxResponse {
  unread_count: number
  items: InboxItem[]
  source?: 'live' | 'mock_fallback'
  message?: string
}

export type ChangeLevel = 'standard' | 'major' | 'emergency'
export type ChangeStatus =
  'draft' | 'pending_cab' | 'approved' | 'executing' | 'pvt_pending' | 'closed' | 'rolled_back' | 'rejected'

export interface ChangeApprovalRecord {
  id?: number
  stage: string
  approver: string
  decision: 'approved' | 'rejected' | 'pending'
  comment: string
  approval_token_ref?: string
  decided_at: string | null
}

export interface ChangeRequestItem {
  id: number
  cr_number: string
  title: string
  app_code: string
  app_tier: 'A' | 'B' | 'C' | string
  env: 'dev' | 'preprod' | 'prod'
  change_level: ChangeLevel
  status: ChangeStatus
  impact_summary: string
  rollback_plan: string
  planned_window_start: string
  planned_window_end: string
  freeze_exemption_ref?: string
  requester: string
  cab_approvals: ChangeApprovalRecord[]
  pvt_result?: 'passed' | 'failed' | 'pending' | string
  pvt_note?: string
  pvt_verified_by?: string
  created_at: string
  updated_at?: string
}

export interface ChangeRequestCreatePayload {
  title: string
  app_code: string
  app_tier: 'A' | 'B' | 'C'
  env: 'dev' | 'preprod' | 'prod'
  change_level: ChangeLevel
  impact_summary: string
  rollback_plan: string
  planned_window_start: string
  planned_window_end: string
  freeze_exemption_ref?: string
}

export interface ActionItemRecord {
  id: string
  title: string
  owner: string
  due_date: string
  status: 'open' | 'in_progress' | 'done'
}

export interface MajorIncidentReportItem {
  id: number
  incident_code: string
  title: string
  severity: 'P1' | 'P2' | string
  status: 'investigating' | 'mitigated' | 'resolved' | 'closed'
  affected_systems: string[]
  commander: string
  regulatory_report_status: 'pending' | 'submitted' | 'not_required' | 'unconfigured'
  regulatory_deadline?: string
  started_at: string
  rca_summary: string
  action_items: ActionItemRecord[]
}

export const FALLBACK_INBOX_ITEMS: InboxItem[] = [
  {
    id: 'mock-cr-2026-042',
    category: 'approval',
    title: 'CR-2026-0042 核心账务 v3.2.0 生产变更待 CAB 会签',
    subtitle: '重大变更 · 核心 A 级 · 需双人复核令牌（契约示例）',
    priority: 'P1',
    app_code: 'CBS',
    env: 'prod',
    subsystem: 'release-audit',
    target_path: '/?tab=itsm&cr=CR-2026-0042',
    resource_id: 'CR-2026-0042',
    applicant: 'chenyu.cs',
    created_at: '2026-12-19T08:30:00Z',
    read: false,
    mock: true,
  },
  {
    id: 'mock-dc-9001',
    category: 'dual_control',
    title: '双人复核：生产数据库参数调优（prod-core-db-01）',
    subtitle: '待第二复核人验证密码/TOTP 后签发令牌（契约示例）',
    priority: 'P2',
    app_code: 'CBS',
    env: 'prod',
    subsystem: 'aam',
    target_path: '/?tab=audit',
    resource_id: 'prod-core-db-01',
    applicant: 'ops_li',
    created_at: '2026-12-19T09:00:00Z',
    read: false,
    mock: true,
  },
  {
    id: 'mock-inc-108',
    category: 'incident',
    title: 'INC-2026-0108 支付清算网关 P99 延迟突破阈值告警',
    subtitle: '待主值班认领并确认处置进展（契约示例）',
    priority: 'P1',
    app_code: 'PCC',
    env: 'prod',
    subsystem: 'obs',
    target_path: '/?tab=incident',
    resource_id: 'INC-2026-0108',
    created_at: '2026-12-19T09:15:00Z',
    read: false,
    mock: true,
  },
]

export const FALLBACK_CHANGES: ChangeRequestItem[] = [
  {
    id: 1,
    cr_number: 'CR-2026-0042',
    title: '核心账务日终批量调度参数优化',
    app_code: 'CBS',
    app_tier: 'A',
    env: 'prod',
    change_level: 'major',
    status: 'pending_cab',
    impact_summary: '影响夜间 01:00-01:20 批量作业吞吐，联机交易无中断。',
    rollback_plan: '恢复上一版本配置基线并重启批处理节点，预计回退耗时 5 分钟。',
    planned_window_start: '2026-12-20T01:00:00Z',
    planned_window_end: '2026-12-20T02:00:00Z',
    requester: 'chenyu.cs',
    cab_approvals: [
      {
        stage: 'QA 复核',
        approver: 'zhoumin',
        decision: 'approved',
        comment: '预演压测通过，回退脚本已验证',
        approval_token_ref: 'dc_demo_ref',
        decided_at: '2026-12-19T07:50:00Z',
      },
      {
        stage: 'CAB 终审',
        approver: '待指派',
        decision: 'pending',
        comment: '',
        decided_at: null,
      },
    ],
    pvt_result: 'pending',
    created_at: '2026-12-19T06:00:00Z',
  },
]

export const FALLBACK_MAJOR_INCIDENTS: MajorIncidentReportItem[] = [
  {
    id: 1,
    incident_code: 'INC-2026-0108',
    title: '支付清算前置网关短时超时抖动（契约示例）',
    severity: 'P1',
    status: 'investigating',
    affected_systems: ['PCC', 'OPENAPI'],
    commander: '王值班',
    regulatory_report_status: 'pending',
    regulatory_deadline: '2026-12-19T11:15:00Z',
    started_at: '2026-12-19T09:12:00Z',
    rca_summary: '待后端 ITSM 重大故障接口接入后展示真实根因分析记录。',
    action_items: [
      {
        id: 'AI-1',
        title: '核查上游连接池上限与限流阈值',
        owner: '支付运维组',
        due_date: '2026-12-21',
        status: 'in_progress',
      },
      {
        id: 'AI-2',
        title: '补充慢调用自动摘除回归用例',
        owner: '质量保障部',
        due_date: '2026-12-24',
        status: 'open',
      },
    ],
  },
]

export async function fetchUnifiedInbox(): Promise<InboxResponse> {
  try {
    const res = await api.get<InboxResponse>('/itsm/inbox', { timeoutMs: 6000 })
    const items = Array.isArray(res.items) ? res.items : []
    return {
      unread_count: typeof res.unread_count === 'number' ? res.unread_count : items.filter((i) => !i.read).length,
      items,
      source: 'live',
    }
  } catch {
    return {
      unread_count: FALLBACK_INBOX_ITEMS.filter((i) => !i.read).length,
      items: FALLBACK_INBOX_ITEMS.map((item) => ({ ...item })),
      source: 'mock_fallback',
      message: '未接入：/api/v1/itsm/inbox 暂不可用，当前展示契约示例数据（非真实待办）',
    }
  }
}

export async function listChangeRequests(): Promise<{
  items: ChangeRequestItem[]
  source: 'live' | 'mock_fallback'
  message?: string
}> {
  try {
    const res = await api.get<{ items?: ChangeRequestItem[] } | ChangeRequestItem[]>('/itsm/changes', {
      timeoutMs: 6000,
    })
    const items = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items, source: 'live' }
  } catch {
    return {
      items: FALLBACK_CHANGES.map((item) => ({ ...item, cab_approvals: [...item.cab_approvals] })),
      source: 'mock_fallback',
      message: '未接入：/api/v1/itsm/changes 暂不可用，当前为本地契约演示模式，提交仅做前端校验。',
    }
  }
}

export function createChangeRequest(payload: ChangeRequestCreatePayload) {
  return api.post<ChangeRequestItem>('/itsm/changes', payload)
}

export function approveChangeRequest(
  crId: number,
  payload: { decision: 'approved' | 'rejected'; comment: string; approval_token?: string },
) {
  return api.post<ChangeRequestItem>(`/itsm/changes/${crId}/approve`, payload)
}

export function closeChangeRequestPvt(crId: number, payload: { pvt_result: 'passed' | 'failed'; pvt_note: string }) {
  return api.post<ChangeRequestItem>(`/itsm/changes/${crId}/pvt-close`, payload)
}

export async function listMajorIncidents(): Promise<{
  items: MajorIncidentReportItem[]
  source: 'live' | 'mock_fallback'
  message?: string
}> {
  try {
    const res = await api.get<{ items?: MajorIncidentReportItem[] } | MajorIncidentReportItem[]>('/itsm/incidents', {
      timeoutMs: 6000,
    })
    const items = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items, source: 'live' }
  } catch {
    return {
      items: FALLBACK_MAJOR_INCIDENTS.map((item) => ({ ...item, action_items: [...item.action_items] })),
      source: 'mock_fallback',
      message: '未接入：/api/v1/itsm/incidents 暂不可用，当前展示重大故障契约示例。',
    }
  }
}
