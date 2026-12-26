import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export interface DrBcmSystemItem {
  id: number
  code: string
  application: string
  application_name: string
  system_tier: string
  system_tier_label: string
  rto_seconds: number | null
  rpo_seconds: number | null
  owner: string
  last_drill_status: string | null
  last_drill_passed: boolean | null
  last_drill_at: string | null
  last_drill_id: number | null
}

export interface DrBcmRunbookStep {
  step_no: number
  name: string
  action: string
  executor_role: string
  auto_check_hook?: string
  estimated_seconds?: number
  status: 'pending' | 'passed' | 'failed' | string
  executed_by?: string
  duration_seconds?: number | null
  note?: string
}

export interface DrBcmRunbookItem {
  id: number
  code: string
  name: string
  target_id: number | null
  mode: string
  version: string
  steps: DrBcmRunbookStep[]
}

export interface DrBcmExecutionItem {
  id: number
  code: string
  name: string
  target_id: number | null
  runbook_id: number | null
  mode: string
  status: 'planned' | 'running' | 'switched' | 'verifying' | 'rolled_back' | 'completed' | 'aborted' | string
  is_terminal: boolean
  target_code: string
  application: string
  application_name: string
  system_tier: string
  target_rto_seconds: number | null
  target_rpo_seconds: number | null
  actual_rto_seconds: number | null
  actual_rpo_seconds: number | null
  rto_met: boolean | null
  rpo_met: boolean | null
  overall_passed: boolean | null
  steps: DrBcmRunbookStep[]
  started_at?: string | null
  finished_at?: string | null
}

interface BackendDrTarget {
  id: number
  code?: string
  application?: string
  application_name?: string
  system_tier?: string
  system_tier_label?: string
  rto_seconds?: number | null
  rpo_seconds?: number | null
  owner?: string
  last_drill_status?: string | null
  last_drill_passed?: boolean | null
  last_drill_at?: string | null
  last_drill_id?: number | null
}

interface BackendDrStep {
  step_no?: number
  name?: string
  action?: string
  executor_role?: string
  auto_check_hook?: string
  estimated_seconds?: number
  status?: string
  executed_by?: string
  duration_seconds?: number | null
  note?: string
}

interface BackendDrRunbook {
  id: number
  code?: string
  name?: string
  target_id?: number | null
  mode?: string
  version?: string
  steps?: BackendDrStep[]
}

interface BackendDrExecution {
  id: number
  code?: string
  name?: string
  target_id?: number | null
  runbook_id?: number | null
  mode?: string
  status?: string
  is_terminal?: boolean
  target_code?: string
  application?: string
  application_name?: string
  system_tier?: string
  target_rto_seconds?: number | null
  target_rpo_seconds?: number | null
  actual_rto_seconds?: number | null
  actual_rpo_seconds?: number | null
  rto_met?: boolean | null
  rpo_met?: boolean | null
  overall_passed?: boolean | null
  steps?: BackendDrStep[]
  step_logs?: BackendDrStep[]
  started_at?: string | null
  finished_at?: string | null
}

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
}

function mapDrSteps(rawSteps?: BackendDrStep[]): DrBcmRunbookStep[] {
  if (!Array.isArray(rawSteps)) return []
  return rawSteps.map((st, idx) => ({
    step_no: typeof st.step_no === 'number' && st.step_no >= 1 ? st.step_no : idx + 1,
    name: String(st.name || `步骤 ${idx + 1}`),
    action: String(st.action || ''),
    executor_role: String(st.executor_role || ''),
    auto_check_hook: st.auto_check_hook || '',
    estimated_seconds: typeof st.estimated_seconds === 'number' ? st.estimated_seconds : undefined,
    status: String(st.status || 'pending'),
    executed_by: st.executed_by || '',
    duration_seconds: typeof st.duration_seconds === 'number' ? st.duration_seconds : null,
    note: st.note || '',
  }))
}

function mapDrExecution(raw: BackendDrExecution): DrBcmExecutionItem {
  const stepSource = Array.isArray(raw.steps) ? raw.steps : raw.step_logs
  return {
    id: Number(raw.id),
    code: String(raw.code || `DRE-${raw.id}`),
    name: String(raw.name || ''),
    target_id: typeof raw.target_id === 'number' ? raw.target_id : null,
    runbook_id: typeof raw.runbook_id === 'number' ? raw.runbook_id : null,
    mode: String(raw.mode || 'drill'),
    status: String(raw.status || 'planned'),
    is_terminal: Boolean(raw.is_terminal),
    target_code: String(raw.target_code || ''),
    application: String(raw.application || ''),
    application_name: String(raw.application_name || ''),
    system_tier: String(raw.system_tier || ''),
    target_rto_seconds: typeof raw.target_rto_seconds === 'number' ? raw.target_rto_seconds : null,
    target_rpo_seconds: typeof raw.target_rpo_seconds === 'number' ? raw.target_rpo_seconds : null,
    actual_rto_seconds: typeof raw.actual_rto_seconds === 'number' ? raw.actual_rto_seconds : null,
    actual_rpo_seconds: typeof raw.actual_rpo_seconds === 'number' ? raw.actual_rpo_seconds : null,
    rto_met: typeof raw.rto_met === 'boolean' ? raw.rto_met : null,
    rpo_met: typeof raw.rpo_met === 'boolean' ? raw.rpo_met : null,
    overall_passed: typeof raw.overall_passed === 'boolean' ? raw.overall_passed : null,
    steps: mapDrSteps(stepSource),
    started_at: raw.started_at ?? null,
    finished_at: raw.finished_at ?? null,
  }
}

function assertPositiveInt(value: number, label: string): number {
  if (!Number.isInteger(value) || value < 1) {
    throw new Error(`${label}必须为正整数`)
  }
  return value
}

export async function fetchDrBcmSystems(): Promise<{
  systems: DrBcmSystemItem[]
  runbooks: DrBcmRunbookItem[]
  executions: DrBcmExecutionItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const [targetsRes, runbooksRes, executionsRes] = await Promise.all([
      api.get<{ items?: BackendDrTarget[] } | BackendDrTarget[]>('/dr-bcm/targets', {
        timeoutMs: 6000,
      }),
      api
        .get<{ items?: BackendDrRunbook[] } | BackendDrRunbook[]>('/dr-bcm/runbooks', {
          timeoutMs: 6000,
        })
        .catch(() => ({ items: [] as BackendDrRunbook[] })),
      api
        .get<{ items?: BackendDrExecution[] } | BackendDrExecution[]>('/dr-bcm/executions', {
          timeoutMs: 6000,
        })
        .catch(() => ({ items: [] as BackendDrExecution[] })),
    ])
    const targetRows = Array.isArray(targetsRes) ? targetsRes : (targetsRes.items ?? [])
    const runbookRows = Array.isArray(runbooksRes) ? runbooksRes : (runbooksRes.items ?? [])
    const execRows = Array.isArray(executionsRes) ? executionsRes : (executionsRes.items ?? [])
    const systems: DrBcmSystemItem[] = targetRows.map((row) => ({
      id: Number(row.id),
      code: String(row.code || ''),
      application: String(row.application || ''),
      application_name: String(row.application_name || row.application || ''),
      system_tier: String(row.system_tier || ''),
      system_tier_label: String(row.system_tier_label || row.system_tier || ''),
      rto_seconds: typeof row.rto_seconds === 'number' ? row.rto_seconds : null,
      rpo_seconds: typeof row.rpo_seconds === 'number' ? row.rpo_seconds : null,
      owner: String(row.owner || ''),
      last_drill_status: row.last_drill_status ?? null,
      last_drill_passed: typeof row.last_drill_passed === 'boolean' ? row.last_drill_passed : null,
      last_drill_at: row.last_drill_at ?? null,
      last_drill_id: typeof row.last_drill_id === 'number' ? row.last_drill_id : null,
    }))
    const runbooks: DrBcmRunbookItem[] = runbookRows.map((row) => ({
      id: Number(row.id),
      code: String(row.code || ''),
      name: String(row.name || ''),
      target_id: typeof row.target_id === 'number' ? row.target_id : null,
      mode: String(row.mode || ''),
      version: String(row.version || ''),
      steps: mapDrSteps(row.steps),
    }))
    const executions = execRows.map(mapDrExecution)
    return { systems, runbooks, executions, source: 'live' }
  } catch (err) {
    return {
      systems: [],
      runbooks: [],
      executions: [],
      source: 'unavailable',
      message: unavailableMsg(err, '/api/v1/dr-bcm/targets'),
    }
  }
}

export async function executeDrBcmStep(executionId: number, stepIndex: number): Promise<{ item?: DrBcmExecutionItem }> {
  const execId = assertPositiveInt(executionId, '演练执行 ID')
  const idx = assertPositiveInt(stepIndex, '步骤序号')
  return api.post<{ item?: DrBcmExecutionItem }>(`/dr-bcm/executions/${execId}/steps/${idx}/advance`, {})
}

export async function triggerDrBcmFailback(
  executionId: number,
  reason: string,
): Promise<{ item?: DrBcmExecutionItem }> {
  const execId = assertPositiveInt(executionId, '演练执行 ID')
  return api.post<{ item?: DrBcmExecutionItem }>(`/dr-bcm/executions/${execId}/rollback`, { reason })
}

export async function downloadDrBcmReport(executionId: number): Promise<void> {
  const execId = assertPositiveInt(executionId, '演练执行 ID')
  await api.download(`/dr-bcm/executions/${execId}/report`, `dr-bcm-report-${execId}.json`)
}
