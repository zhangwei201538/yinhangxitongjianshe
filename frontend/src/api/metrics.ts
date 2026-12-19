import { api } from '@/api/client'

export interface DoraMetricPoint {
  period: string
  deploy_frequency: number | null
  lead_time_hours: number | null
  change_failure_rate: number | null
  mttr_minutes: number | null
}

export interface DoraSummary {
  deploy_frequency_per_week: number | null
  lead_time_hours: number | null
  change_failure_rate_pct: number | null
  mttr_minutes: number | null
  trend: DoraMetricPoint[]
  status: 'live' | 'unconfigured'
}

export interface TierSlaItem {
  tier: 'A' | 'B' | 'C' | string
  label: string
  target_sla_pct: number
  actual_sla_pct: number | null
  error_budget_used_pct: number | null
  status: 'healthy' | 'warning' | 'breached' | 'unconfigured'
}

export interface ComplianceHealthMetrics {
  unconfirmed_ssh_hosts: number | null
  overdue_password_users: number | null
  freeze_window_active: boolean | null
  freeze_window_name: string
  aam_audit_chain_ok: boolean | null
  business_audit_chain_ok: boolean | null
  updated_at?: string | null
}

export interface ExecutiveMetricsResponse {
  dora: DoraSummary
  tier_sla: TierSlaItem[]
  compliance: ComplianceHealthMetrics
  source: 'live' | 'partial' | 'unconfigured'
  message?: string
}

export type JourneyStageStatus = 'passed' | 'in_progress' | 'blocked' | 'pending' | 'unconfigured'

export interface ReleaseJourneyStage {
  key: 'cr' | 'build' | 'qa_uat' | 'audit' | 'canary' | 'prod_verify'
  label: string
  status: JourneyStageStatus
  owner: string
  ref: string
  timestamp: string | null
  summary: string
}

export interface ReleaseJourneyItem {
  version_ref: string
  app_code: string
  overall_status: JourneyStageStatus
  stages: ReleaseJourneyStage[]
}

export function buildEmptyJourneyStages(): ReleaseJourneyStage[] {
  return [
    {
      key: 'cr',
      label: '变更单 CR',
      status: 'unconfigured',
      owner: '未接入',
      ref: '—',
      timestamp: null,
      summary: '待接入 /api/v1/itsm/changes',
    },
    {
      key: 'build',
      label: '镜像构建',
      status: 'unconfigured',
      owner: '未接入',
      ref: '—',
      timestamp: null,
      summary: '待接入镜像构建摘要',
    },
    {
      key: 'qa_uat',
      label: 'QA / UAT 门禁',
      status: 'unconfigured',
      owner: '未接入',
      ref: '—',
      timestamp: null,
      summary: '待接入 /api/v1/qa/gates',
    },
    {
      key: 'audit',
      label: '合规审核',
      status: 'unconfigured',
      owner: '未接入',
      ref: '—',
      timestamp: null,
      summary: '待接入三权分立签核状态',
    },
    {
      key: 'canary',
      label: '灰度发布',
      status: 'unconfigured',
      owner: '未接入',
      ref: '—',
      timestamp: null,
      summary: '待接入灰度放量记录',
    },
    {
      key: 'prod_verify',
      label: '生产指标验证',
      status: 'unconfigured',
      owner: '未接入',
      ref: '—',
      timestamp: null,
      summary: '待接入 PVT 与黄金指标校验',
    },
  ]
}

export async function fetchExecutiveMetrics(): Promise<ExecutiveMetricsResponse> {
  // Prefer dedicated executive endpoint when backend exposes it.
  try {
    const res = await api.get<ExecutiveMetricsResponse>('/metrics/executive', { timeoutMs: 6000 })
    return { ...res, source: res.source ?? 'live' }
  } catch {
    // Gracefully compose any genuinely live compliance signals without inventing missing metrics.
    const [infraOv, aamAudit, bizAudit, freeze] = await Promise.allSettled([
      api.get<{ key_alerts?: number }>('/infra/overview', { timeoutMs: 4000 }),
      api.get<{ ok?: boolean }>('/aam/audit/verify', { timeoutMs: 4000 }),
      api.get<{ ok?: boolean }>('/audit/verify', { timeoutMs: 4000 }),
      api.get<{ active?: boolean; name?: string }>('/release/freeze/status', { timeoutMs: 4000 }),
    ])

    const compliance: ComplianceHealthMetrics = {
      unconfirmed_ssh_hosts:
        infraOv.status === 'fulfilled' && typeof infraOv.value.key_alerts === 'number'
          ? infraOv.value.key_alerts
          : null,
      overdue_password_users: null,
      freeze_window_active:
        freeze.status === 'fulfilled' && typeof freeze.value.active === 'boolean' ? freeze.value.active : null,
      freeze_window_name: freeze.status === 'fulfilled' && freeze.value.name ? freeze.value.name : '',
      aam_audit_chain_ok:
        aamAudit.status === 'fulfilled' && typeof aamAudit.value.ok === 'boolean' ? aamAudit.value.ok : null,
      business_audit_chain_ok:
        bizAudit.status === 'fulfilled' && typeof bizAudit.value.ok === 'boolean' ? bizAudit.value.ok : null,
    }

    const hasAnyCompliance =
      compliance.unconfirmed_ssh_hosts !== null ||
      compliance.freeze_window_active !== null ||
      compliance.aam_audit_chain_ok !== null ||
      compliance.business_audit_chain_ok !== null

    return {
      dora: {
        deploy_frequency_per_week: null,
        lead_time_hours: null,
        change_failure_rate_pct: null,
        mttr_minutes: null,
        trend: [],
        status: 'unconfigured',
      },
      tier_sla: [
        {
          tier: 'A',
          label: '核心系统（A 类）',
          target_sla_pct: 99.99,
          actual_sla_pct: null,
          error_budget_used_pct: null,
          status: 'unconfigured',
        },
        {
          tier: 'B',
          label: '重要系统（B 类）',
          target_sla_pct: 99.9,
          actual_sla_pct: null,
          error_budget_used_pct: null,
          status: 'unconfigured',
        },
        {
          tier: 'C',
          label: '一般系统（C 类）',
          target_sla_pct: 99.5,
          actual_sla_pct: null,
          error_budget_used_pct: null,
          status: 'unconfigured',
        },
      ],
      compliance,
      source: hasAnyCompliance ? 'partial' : 'unconfigured',
      message: 'DORA 指标与 SLA 汇总接口（/api/v1/metrics/executive）暂未接入；未采集项明确展示“未采集 / 待校验”。',
    }
  }
}

export async function fetchReleaseJourneys(appCode?: string): Promise<{
  items: ReleaseJourneyItem[]
  source: 'live' | 'unconfigured'
  message?: string
}> {
  const qs = appCode ? `?app_code=${encodeURIComponent(appCode)}` : ''
  try {
    const res = await api.get<{ items?: ReleaseJourneyItem[] } | ReleaseJourneyItem[]>(
      `/metrics/release-journey${qs}`,
      {
        timeoutMs: 6000,
      },
    )
    const items = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items, source: 'live' }
  } catch {
    return {
      items: [],
      source: 'unconfigured',
      message: '未接入：/api/v1/metrics/release-journey 暂不可用，以下展示标准 6 阶段发布全景占位（待接入）。',
    }
  }
}
