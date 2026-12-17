import type { PipelineRunItem } from '@/api/bankPlatform'

export interface StepDraft {
  step_type: string
  step_name: string
  config: Record<string, unknown>
}

export interface StageDraft {
  name: string
  steps: StepDraft[]
}

export interface PipelineTemplateItem {
  template_key: string
  name: string
  description: string
  recommended_tier?: string
  stages: StageDraft[]
}

export interface StepCatalogItem {
  step_type: string
  label: string
  category: string
  role_hint: string
  is_gate?: boolean
  gate_type?: string
  description: string
  default_config: Record<string, unknown>
  allowed_config_keys?: string[]
}

export interface StepRunDetail {
  id: number
  stage_index: number
  step_index: number
  step_type: string
  step_name: string
  status: string
  logs: string
  simulated?: boolean
  actor_username?: string
  started_at?: string | null
  finished_at?: string | null
}

export type RunDetailLike = PipelineRunItem & {
  submitted_by_username?: string
  qa_signed_by_username?: string
  ops_approved_by_username?: string
  steps?: StepRunDetail[]
}

export function runStatusMeta(status: string): {
  label: string
  tone: 'success' | 'warning' | 'danger' | 'info' | 'neutral'
} {
  if (status === 'succeeded') return { label: '发布成功', tone: 'success' }
  if (status === 'waiting_qa') return { label: '待测试签核冻结', tone: 'warning' }
  if (status === 'waiting_approval') return { label: '待运维审批发布', tone: 'warning' }
  if (status === 'running') return { label: '执行中', tone: 'info' }
  if (status === 'waiting') return { label: '待门禁处理', tone: 'warning' }
  if (status === 'failed') return { label: '执行失败', tone: 'danger' }
  if (status === 'cancelled') return { label: '已取消', tone: 'neutral' }
  if (status === 'rolled_back') return { label: '已回滚', tone: 'danger' }
  if (status === 'skipped') return { label: '已跳过', tone: 'neutral' }
  return { label: status, tone: 'neutral' }
}
