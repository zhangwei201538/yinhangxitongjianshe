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
}

export interface TestGateRecord {
  id: number
  app_code: string
  version_ref: string
  image_digest: string
  test_plan_name: string
  pass_rate: number | null
  coverage_percent: number | null
  sast_status: GateCheckStatus
  sast_tool?: string
  sca_vulns: VulnerabilitySummary
  image_vulns: VulnerabilitySummary
  sbom_status: GateCheckStatus
  signature_status: GateCheckStatus
  uat_signoff: UatSignoffRecord
  release_allowed: boolean
  blockers: string[]
  unwaived_findings?: string[]
  waiver_ids?: string[]
  updated_at?: string | null
}

export interface TestEnvReservation {
  id: number
  env_name: 'SIT' | 'UAT' | 'PREPROD' | string
  application?: string
  purpose?: string
  baseline_version: string
  owner: string
  change_request_id: string
  locked: boolean
  locked_until: string | null
  status: 'occupied' | 'available' | 'maintenance' | 'unknown'
}

export interface SubmitUatSignoffPayload {
  application: string
  version: string
  image_digest?: string
  business_owner: string
  qa_owner: string
  status: 'approved' | 'rejected'
  opinion: string
}

interface BackendGateRecord {
  id: number
  application?: string
  version?: string
  image_digest?: string
  test_plan?: string
  automation_pass_rate?: number | null
  coverage?: number | null
  sast_status?: string
  sast_summary?: Record<string, unknown>
  sca_status?: string
  sca_summary?: Record<string, unknown>
  image_scan_status?: string
  image_scan_summary?: Record<string, unknown>
  sbom_attachment?: string
  sbom_digest?: string
  signature_status?: string
  updated_at?: string | null
}

interface BackendEvaluateCheck {
  status?: string
  detail?: string
  waiver_ids?: unknown[]
  unwaived_findings?: unknown[]
  unwaived_finding_ids?: unknown[]
  finding_ids?: unknown[]
  unwaived?: number
}

interface BackendEvaluateResult {
  allowed?: boolean
  status?: string
  checks?: Record<string, BackendEvaluateCheck>
  warnings?: string[]
  failed_checks?: string[]
  unconfigured_checks?: string[]
}

interface BackendUatSignoff {
  id?: number
  test_gate_id?: number | null
  application?: string
  version?: string
  image_digest?: string
  business_owner?: string
  qa_owner?: string
  conclusion?: string
  opinion?: string
  signed_at?: string | null
  valid?: boolean
}

interface BackendEnvReservation {
  id: number
  environment?: string
  application?: string
  baseline_version?: string
  purpose?: string
  owner?: string
  status?: string
  expires_at?: string | null
}

const CHECK_LABELS: Record<string, string> = {
  test_gate_record: '测试门禁记录',
  automation_pass_rate: '自动化测试通过率',
  coverage: '代码覆盖率',
  sast: 'SAST 扫描',
  sca: 'SCA 依赖扫描',
  image_scan: '镜像漏洞扫描',
  critical_vulnerabilities: 'Critical 漏洞',
  high_vulnerabilities: 'High 漏洞',
  sbom: 'SBOM 制品与摘要',
  signature: '镜像/SBOM 验签',
  uat: 'UAT 签字单',
}

function errorText(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return `${fallback}：${err.message}`
  return fallback
}

export function mapScanStatus(raw?: string | null): GateCheckStatus {
  const value = String(raw || 'unconfigured')
    .trim()
    .toLowerCase()
  if (['passed', 'pass', 'ok', 'success', 'completed'].includes(value)) return 'passed'
  if (['failed', 'fail', 'failure', 'blocked'].includes(value)) return 'failed'
  // Backend "warning" is non-blocking-by-status but requires attention rather than "passed".
  if (['warning', 'warn'].includes(value)) return 'pending'
  if (['unconfigured', 'not_configured', 'not-configured', 'skipped', ''].includes(value)) return 'unconfigured'
  return 'failed'
}

export function mapSignatureStatus(raw?: string | null): GateCheckStatus {
  const value = String(raw || 'unconfigured')
    .trim()
    .toLowerCase()
  if (['signed', 'passed', 'pass', 'verified', 'valid'].includes(value)) return 'passed'
  if (['invalid', 'failed', 'tampered', 'unsigned', 'unsigned_tampered'].includes(value)) return 'failed'
  return 'unconfigured'
}

function mapSbomStatus(attachment?: string, digest?: string): GateCheckStatus {
  const att = (attachment || '').trim()
  const dig = (digest || '').trim().toLowerCase()
  if (att && dig.startsWith('sha256:') && dig.length >= 71) return 'passed'
  if (!att && !dig) return 'unconfigured'
  return 'failed'
}

function optionalCount(summary: Record<string, unknown> | undefined, key: string): number | null {
  const val = summary?.[key]
  return typeof val === 'number' && Number.isFinite(val) ? val : null
}

function mapVulnSummary(rawStatus?: string, summary?: Record<string, unknown>): VulnerabilitySummary {
  const status = mapScanStatus(rawStatus)
  const toolRaw = summary?.tool ?? summary?.scanner
  const reportRaw = summary?.report_ref
  return {
    critical: optionalCount(summary, 'critical'),
    high: optionalCount(summary, 'high'),
    medium: optionalCount(summary, 'medium'),
    status,
    scanner: typeof toolRaw === 'string' && toolRaw.trim() ? toolRaw.trim() : undefined,
    report_ref: typeof reportRaw === 'string' && reportRaw.trim() ? reportRaw.trim() : undefined,
  }
}

export function mapBackendUatSignoff(raw?: BackendUatSignoff | null): UatSignoffRecord {
  if (!raw) return { status: 'pending', signer: '', signed_at: null, conclusion: '' }
  const c = String(raw.conclusion || '')
    .trim()
    .toLowerCase()
  const status: UatSignoffRecord['status'] = ['passed', 'pass', 'approved', 'accepted'].includes(c)
    ? 'approved'
    : ['rejected', 'failed', 'fail', 'declined'].includes(c)
      ? 'rejected'
      : 'pending'
  const signer = [raw.business_owner, raw.qa_owner]
    .map((s) => String(s || '').trim())
    .filter(Boolean)
    .join(' / ')
  return {
    id: raw.id,
    status,
    signer,
    signed_at: raw.signed_at ?? null,
    conclusion: (raw.opinion || '').trim() || (raw.conclusion || '').trim(),
  }
}

function extractStringList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((entry) => {
      if (typeof entry === 'string') return entry.trim()
      if (entry && typeof entry === 'object') {
        const obj = entry as Record<string, unknown>
        const id = obj.id ?? obj.vulnerability_id ?? obj.finding_id ?? obj.cve
        return typeof id === 'string' ? id.trim() : ''
      }
      return ''
    })
    .filter(Boolean)
}

function collectCriticalFindings(
  raw: BackendGateRecord,
  evalResult?: BackendEvaluateResult | null,
): {
  unwaivedFindings: string[]
  waiverIds: string[]
} {
  const critCheck = evalResult?.checks?.critical_vulnerabilities
  const waiverIds = extractStringList(critCheck?.waiver_ids)
  const fromEval = [
    ...extractStringList(critCheck?.unwaived_findings),
    ...extractStringList(critCheck?.unwaived_finding_ids),
  ]
  if (fromEval.length > 0) {
    return { unwaivedFindings: Array.from(new Set(fromEval)), waiverIds }
  }
  const waiverSet = new Set(waiverIds)
  const fromSummaries: string[] = []
  for (const summary of [raw.sast_summary, raw.sca_summary, raw.image_scan_summary]) {
    if (!summary || typeof summary !== 'object') continue
    const findings = summary.findings
    if (!Array.isArray(findings)) continue
    for (const item of findings) {
      if (typeof item === 'string' && item.trim() && !waiverSet.has(item.trim())) {
        fromSummaries.push(item.trim())
      } else if (item && typeof item === 'object') {
        const obj = item as Record<string, unknown>
        const sev = String(obj.severity || '')
          .trim()
          .toUpperCase()
        const id = String(obj.id ?? obj.vulnerability_id ?? obj.finding_id ?? '').trim()
        if (id && (!sev || sev === 'CRITICAL') && !waiverSet.has(id)) {
          fromSummaries.push(id)
        }
      }
    }
  }
  return { unwaivedFindings: Array.from(new Set(fromSummaries)), waiverIds }
}

function buildBlockers(evalResult: BackendEvaluateResult, unwaivedFindings: string[]): string[] {
  const checks = evalResult.checks || {}
  const failed = Array.isArray(evalResult.failed_checks)
    ? evalResult.failed_checks
    : Object.entries(checks)
        .filter(([, c]) => c?.status === 'failed')
        .map(([k]) => k)
  const unconfigured = Array.isArray(evalResult.unconfigured_checks)
    ? evalResult.unconfigured_checks
    : Object.entries(checks)
        .filter(([, c]) => c?.status === 'unconfigured')
        .map(([k]) => k)
  const ordered = Array.from(new Set([...failed, ...unconfigured]))
  return ordered.map((key) => {
    const label = CHECK_LABELS[key] || key
    const detail = (checks[key]?.detail || '').trim()
    if (key === 'critical_vulnerabilities' && unwaivedFindings.length > 0 && !detail.includes(unwaivedFindings[0])) {
      const suffix = `未豁免 finding：${unwaivedFindings.join(', ')}`
      return detail ? `${label}：${detail}（${suffix}）` : `${label}：${suffix}`
    }
    return detail ? `${label}：${detail}` : `${label}未通过或未配置`
  })
}

export function mapBackendGate(
  raw: BackendGateRecord,
  evalResult?: BackendEvaluateResult | null,
  uatRow?: BackendUatSignoff | null,
  evalFailedMessage?: string,
): TestGateRecord {
  const sastSummary = raw.sast_summary && typeof raw.sast_summary === 'object' ? raw.sast_summary : {}
  const sastTool = typeof sastSummary.tool === 'string' && sastSummary.tool.trim() ? sastSummary.tool.trim() : undefined
  const allowed = evalResult ? Boolean(evalResult.allowed) : false
  const { unwaivedFindings, waiverIds } = collectCriticalFindings(raw, evalResult)
  const blockers = evalResult
    ? buildBlockers(evalResult, unwaivedFindings)
    : [evalFailedMessage || '未获取后端门禁评估结果，禁止放行生产']
  return {
    id: Number(raw.id),
    app_code: raw.application || '',
    version_ref: raw.version || '',
    image_digest: raw.image_digest || '',
    test_plan_name: raw.test_plan || '',
    pass_rate: typeof raw.automation_pass_rate === 'number' ? raw.automation_pass_rate : null,
    coverage_percent: typeof raw.coverage === 'number' ? raw.coverage : null,
    sast_status: mapScanStatus(raw.sast_status),
    sast_tool: sastTool,
    sca_vulns: mapVulnSummary(raw.sca_status, raw.sca_summary),
    image_vulns: mapVulnSummary(raw.image_scan_status, raw.image_scan_summary),
    sbom_status: mapSbomStatus(raw.sbom_attachment, raw.sbom_digest),
    signature_status: mapSignatureStatus(raw.signature_status),
    uat_signoff: mapBackendUatSignoff(uatRow),
    release_allowed: allowed,
    blockers,
    unwaived_findings: unwaivedFindings,
    waiver_ids: waiverIds,
    updated_at: raw.updated_at ?? null,
  }
}

export function mapBackendEnvReservation(raw: BackendEnvReservation): TestEnvReservation {
  const status: TestEnvReservation['status'] =
    raw.status === 'active'
      ? 'occupied'
      : raw.status === 'released' || raw.status === 'expired'
        ? 'available'
        : 'unknown'
  return {
    id: Number(raw.id),
    env_name: raw.environment || '',
    application: raw.application || '',
    purpose: raw.purpose || '',
    baseline_version: raw.baseline_version || '',
    owner: raw.owner || '',
    change_request_id: '—',
    locked: raw.status === 'active',
    locked_until: raw.expires_at ?? null,
    status,
  }
}

function matchesExactGateUat(raw: BackendGateRecord, item: BackendUatSignoff): boolean {
  if (item.valid === false) return false
  const app = (raw.application || '').trim()
  const ver = (raw.version || '').trim()
  const digest = (raw.image_digest || '').trim()
  if ((item.application || '').trim() !== app) return false
  if (ver && (item.version || '').trim() !== ver) return false
  if (item.test_gate_id !== undefined && item.test_gate_id !== null && Number(item.test_gate_id) !== Number(raw.id)) {
    return false
  }
  // C2: never treat an empty or different image_digest UAT signoff as a wildcard match.
  if (digest && (item.image_digest || '').trim() !== digest) return false
  return true
}

async function hydrateGate(raw: BackendGateRecord): Promise<TestGateRecord> {
  const app = (raw.application || '').trim()
  const ver = (raw.version || '').trim()
  const digest = (raw.image_digest || '').trim()
  if (!app) {
    return mapBackendGate(raw, null, null, '缺少应用标识，无法评估质量门禁')
  }
  const params = new URLSearchParams({ application: app })
  if (ver) params.set('version', ver)
  if (digest) params.set('image_digest', digest)
  const [evalRes, uatRes] = await Promise.allSettled([
    api.get<{ result?: BackendEvaluateResult }>(`/qa/gates/evaluate?${params.toString()}`, { timeoutMs: 6000 }),
    api.get<{ items?: BackendUatSignoff[] }>(`/qa/uat-signoffs?${params.toString()}`, { timeoutMs: 6000 }),
  ])

  const evaluation = evalRes.status === 'fulfilled' ? (evalRes.value?.result ?? null) : null
  const evalError =
    evalRes.status === 'rejected'
      ? errorText(evalRes.reason, '门禁评估接口暂不可用，禁止放行生产')
      : evaluation === null
        ? '门禁评估接口返回为空，禁止放行生产'
        : undefined
  const uatItems = uatRes.status === 'fulfilled' && Array.isArray(uatRes.value?.items) ? uatRes.value.items : []
  const validUat = uatItems.find((item) => matchesExactGateUat(raw, item)) ?? null
  return mapBackendGate(raw, evaluation, validUat, evalError)
}

export async function fetchQualityGates(appCode?: string): Promise<{
  items: TestGateRecord[]
  source: 'live' | 'unconfigured'
  message?: string
}> {
  const qs = appCode ? `?application=${encodeURIComponent(appCode)}` : ''
  try {
    const res = await api.get<{ items?: BackendGateRecord[] } | BackendGateRecord[]>(`/qa/gates${qs}`, {
      timeoutMs: 6000,
    })
    const rawItems = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    const items = await Promise.all(rawItems.map(hydrateGate))
    return { items, source: 'live' }
  } catch (err) {
    return {
      items: [],
      source: 'unconfigured',
      message: errorText(err, '未配置 / 未采集：后端 QA 质量门禁接口（/api/v1/qa/gates）暂未接入，严禁视为准入通过'),
    }
  }
}

export async function fetchTestEnvReservations(): Promise<{
  items: TestEnvReservation[]
  source: 'live' | 'unconfigured'
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendEnvReservation[] } | BackendEnvReservation[]>(
      '/qa/environments?status=active',
      { timeoutMs: 6000 },
    )
    const rawItems = Array.isArray(res) ? res : Array.isArray(res.items) ? res.items : []
    return { items: rawItems.map(mapBackendEnvReservation), source: 'live' }
  } catch (err) {
    return {
      items: [],
      source: 'unconfigured',
      message: errorText(err, '未配置 / 未采集：环境占用接口（/api/v1/qa/environments）暂未接入'),
    }
  }
}

export async function submitUatSignoff(gateId: number, payload: SubmitUatSignoffPayload): Promise<UatSignoffRecord> {
  const body: Record<string, unknown> = {
    test_gate_id: gateId,
    application: payload.application.trim(),
    version: payload.version.trim(),
    business_owner: payload.business_owner.trim(),
    qa_owner: payload.qa_owner.trim(),
    conclusion: payload.status === 'approved' ? 'passed' : 'rejected',
    opinion: payload.opinion.trim(),
  }
  if (payload.image_digest?.trim()) body.image_digest = payload.image_digest.trim()
  const res = await api.post<{ item?: BackendUatSignoff } | BackendUatSignoff>('/qa/uat-signoffs', body)
  const item =
    res && typeof res === 'object' && 'item' in res && (res as { item?: BackendUatSignoff }).item
      ? (res as { item: BackendUatSignoff }).item
      : (res as BackendUatSignoff)
  return mapBackendUatSignoff(item)
}
