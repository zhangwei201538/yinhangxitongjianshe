import { api } from '@/api/client'

export type GateCheckStatus = 'passed' | 'failed' | 'unconfigured' | 'skipped' | 'pending'

export interface VulnerabilitySummary {
  critical: number | null
  high: number | null
  medium: number | null
  status: GateCheckStatus
  scanner?: string
  report_ref?: string
}

export interface UatSignoffRecord {
  id?: number
  status: 'approved' | 'rejected' | 'pending' | 'unconfigured'
  signer: string
  signed_at: string | null
  conclusion: string
  attachment_url?: string
}

export interface TestGateRecord {
  id: number
  app_code: string
  version_ref: string
  image_digest: string
  test_plan_name: string
  pass_rate: number | null
  coverage_percent: number | null
  unit_test_status: GateCheckStatus
  sast_status: GateCheckStatus
  sast_tool?: string
  sca_vulns: VulnerabilitySummary
  image_vulns: VulnerabilitySummary
  sbom_status: GateCheckStatus
  signature_status: GateCheckStatus
  uat_signoff: UatSignoffRecord
  release_allowed: boolean
  blockers: string[]
  updated_at?: string | null
}

export interface TestEnvReservation {
  id: number
  env_name: 'SIT' | 'UAT' | 'PREPROD' | string
  baseline_version: string
  owner: string
  change_request_id: string
  locked: boolean
  locked_until: string | null
  status: 'occupied' | 'available' | 'maintenance' | 'unknown'
}

export async function fetchQualityGates(appCode?: string): Promise<{
  items: TestGateRecord[]
  source: 'live' | 'unconfigured'
  message?: string
}> {
  const qs = appCode ? `?app_code=${encodeURIComponent(appCode)}` : ''
  try {
    const res = await api.get<{ items?: TestGateRecord[] } | TestGateRecord[]>(`/qa/gates${qs}`, {
      timeoutMs: 6000,
    })
    const items = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items, source: 'live' }
  } catch {
    return {
      items: [],
      source: 'unconfigured',
      message: '未配置 / 未采集：后端 QA 质量门禁接口（/api/v1/qa/gates）暂未接入，严禁视为准入通过。',
    }
  }
}

export async function fetchTestEnvReservations(): Promise<{
  items: TestEnvReservation[]
  source: 'live' | 'unconfigured'
  message?: string
}> {
  try {
    const res = await api.get<{ items?: TestEnvReservation[] } | TestEnvReservation[]>('/qa/envs', {
      timeoutMs: 6000,
    })
    const items = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items, source: 'live' }
  } catch {
    return {
      items: [],
      source: 'unconfigured',
      message: '未配置 / 未采集：环境占用接口（/api/v1/qa/envs）暂未接入。',
    }
  }
}

export function submitUatSignoff(
  gateId: number,
  payload: { status: 'approved' | 'rejected'; conclusion: string; attachment_url?: string },
) {
  return api.post<TestGateRecord>(`/qa/gates/${gateId}/uat-signoff`, payload)
}
