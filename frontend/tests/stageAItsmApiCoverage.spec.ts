import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/api/client'
import { aamIgaApi } from '@/api/aamIga'
import {
  itsmPortalApi,
  createChangeRequest,
  decideChangeApprovalStage,
  recordChangeExecution,
  submitChangePostReview,
  createEmergencyExemption,
} from '@/api/itsmPortal'
import { workflowCenterApi } from '@/api/workflowCenter'
import { notificationCenterApi, redactSensitiveText } from '@/api/notificationCenter'
import { formatServerSeconds, itsmErrorText, sha256Hex } from '@/utils/itsmWorkbench'

describe('itsmWorkbench helpers', () => {
  it('maps HTTP statuses to fail-closed messages and preserves server detail', () => {
    expect(itsmErrorText(new ApiError('未登录', 401))).toContain('401')
    expect(itsmErrorText(new ApiError('无权限', 403))).toContain('403')
    expect(itsmErrorText(new ApiError('不存在', 404))).toContain('404')
    expect(itsmErrorText(new ApiError('重复决策', 409))).toContain('409')
    expect(itsmErrorText(new ApiError('参数错误', 422))).toContain('422')
    expect(itsmErrorText(new ApiError('网关超时', 504))).toContain('fail-closed')
    expect(itsmErrorText(new ApiError('网络不可达', 0))).toContain('HTTP 0')
    expect(itsmErrorText(new ApiError('请求超时', 408))).toContain('HTTP 408')
    expect(itsmErrorText({ status: 418 } as unknown)).toBe('操作失败')
    expect(itsmErrorText(new Error('普通错误'))).toBe('普通错误')
    expect(itsmErrorText('字符串错误')).toBe('操作失败')
    expect(itsmErrorText(null, '自定义兜底')).toBe('自定义兜底')
  })

  it('formats server-computed seconds without client wall-clock math', () => {
    expect(formatServerSeconds(null)).toBe('—')
    expect(formatServerSeconds(undefined)).toBe('—')
    expect(formatServerSeconds(Number.NaN)).toBe('—')
    expect(formatServerSeconds(45)).toBe('0m 45s')
    expect(formatServerSeconds(-75)).toBe('-1m 15s')
    expect(formatServerSeconds(7200)).toBe('2h 0m')
    expect(formatServerSeconds(3661.4)).toBe('1h 1m')
  })

  it('computes pure-TS SHA-256 hex digests', () => {
    expect(sha256Hex('abc')).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
    expect(sha256Hex('')).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
    expect(sha256Hex('major_incident_report:MIR-1')).toMatch(/^[0-9a-f]{64}$/)
  })
})

describe('aamIgaApi adapters', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('calls exact AAM IGA endpoints with encoded ids and payloads', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ items: [] } as never)
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: {} } as never)
    const putSpy = vi.spyOn(api, 'put').mockResolvedValue({} as never)

    await aamIgaApi.getOverview()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/overview')
    await aamIgaApi.listServiceAccounts()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/service-accounts')
    await aamIgaApi.createServiceAccount({
      service_account_id: 'svc-1',
      name: 'Bot',
      owner: 'sec_admin',
      audiences: ['itsm_hub'],
      scopes: ['itsm:read'],
      token_ttl_minutes: 30,
    })
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/service-accounts', expect.objectContaining({ name: 'Bot' }))
    await aamIgaApi.startRotation('svc/1')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/service-accounts/svc%2F1/rotate/start')
    await aamIgaApi.confirmRotation('svc-1')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/service-accounts/svc-1/rotate/confirm')
    await aamIgaApi.cancelRotation('svc-1')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/service-accounts/svc-1/rotate/cancel')
    await aamIgaApi.revokeServiceAccount('svc-1')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/service-accounts/svc-1/revoke')
    await aamIgaApi.listClients()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/clients')
    await aamIgaApi.updateClientAudiences('itsm_hub', ['itsm_hub'])
    expect(putSpy).toHaveBeenCalledWith('/aam/iga/clients/itsm_hub/audiences', { audiences: ['itsm_hub'] })
    await aamIgaApi.listJml()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/jml')
    await aamIgaApi.createJml({ request_type: 'joiner', target_username: 'alice' })
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/jml', { request_type: 'joiner', target_username: 'alice' })
    await aamIgaApi.decideJml('req/1', true, '同意')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/jml/req%2F1/decide', { approve: true, comment: '同意' })
    await aamIgaApi.applyJml('req/1')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/jml/req%2F1/apply')
    await aamIgaApi.listRecertifications()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/recertifications')
    await aamIgaApi.createRecertification({
      name: 'Q4',
      reviewer: 'sec_admin',
      due_at: '2026-12-31T00:00:00Z',
      overdue_action: 'flag_only',
      scope: { department: 'ops' },
    })
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/recertifications', expect.objectContaining({ name: 'Q4' }))
    await aamIgaApi.decideRecertItem('cmp/1', 9, 'downgrade', 'viewer', '降级')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/recertifications/cmp%2F1/items/9/decide', {
      decision: 'downgrade',
      target_role: 'viewer',
      comment: '降级',
    })
    await aamIgaApi.applyRecertification('cmp/1')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/recertifications/cmp%2F1/apply')
    await aamIgaApi.listThirdPartyOrgs()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/third-party/orgs')
    await aamIgaApi.createThirdPartyOrg({ org_code: 'V-1', name: '供应商', org_type: 'vendor', sponsor: 'sec_admin' })
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/third-party/orgs', expect.objectContaining({ org_code: 'V-1' }))
    await aamIgaApi.listThirdPartyAccess()
    expect(getSpy).toHaveBeenCalledWith('/aam/iga/third-party/access')
    await aamIgaApi.createThirdPartyAccess({
      org_code: 'V-1',
      username: 'ext1',
      sponsor: 'sec_admin',
      owner: 'ops_a',
      allowed_scopes: ['itsm:read'],
      contract_expires_at: '2027-01-01T00:00:00Z',
    })
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/third-party/access', expect.objectContaining({ username: 'ext1' }))
    await aamIgaApi.revokeThirdPartyAccess('acc/1', '到期')
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/third-party/access/acc%2F1/revoke', { reason: '到期' })
    await aamIgaApi.sweepExpiredThirdParty()
    expect(postSpy).toHaveBeenCalledWith('/aam/iga/third-party/sweep-expired')
  })
})

describe('itsmPortalApi adapters', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('writes problems, known errors, knowledge and improvement actions through exact endpoints', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ item: { id: 5 }, items: [], total: 0 } as never)
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: { id: 5 } } as never)
    const patchSpy = vi.spyOn(api, 'patch').mockResolvedValue({ item: { id: 5 } } as never)

    expect((await itsmPortalApi.getProblem(5)).id).toBe(5)
    expect(getSpy).toHaveBeenCalledWith('/itsm/problems/5')
    await itsmPortalApi.createProblem({ title: '连接池耗尽' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/problems', { title: '连接池耗尽' })
    await itsmPortalApi.transitionProblem(5, { status: 'assessing' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/problems/5/transition', { status: 'assessing' })
    await itsmPortalApi.reopenProblem(5, '复发')
    expect(postSpy).toHaveBeenCalledWith('/itsm/problems/5/reopen', { reason: '复发' })
    await itsmPortalApi.listProblemIncidents(5)
    expect(getSpy).toHaveBeenCalledWith('/itsm/problems/5/incidents')
    await itsmPortalApi.linkProblemIncident(5, {
      incident_source: 'external',
      incident_ref: 'EXT-1',
      evidence_digest: 'sha256:abc',
    })
    expect(postSpy).toHaveBeenCalledWith(
      '/itsm/problems/5/incidents',
      expect.objectContaining({ incident_ref: 'EXT-1' }),
    )
    await itsmPortalApi.setProblemChangeReference(5, { change_ref: 'CR-1' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/problems/5/change-reference', { change_ref: 'CR-1' })

    await itsmPortalApi.listKnownErrors()
    expect(getSpy).toHaveBeenCalledWith('/itsm/known-errors')
    await itsmPortalApi.createKnownError({ title: '已知错误' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/known-errors', { title: '已知错误' })
    await itsmPortalApi.submitKnownErrorReview(8)
    expect(postSpy).toHaveBeenCalledWith('/itsm/known-errors/8/submit-review', {})
    await itsmPortalApi.retireKnownError(8, '过时')
    expect(postSpy).toHaveBeenCalledWith('/itsm/known-errors/8/retire', { reason: '过时' })

    await itsmPortalApi.listKnowledge()
    expect(getSpy).toHaveBeenCalledWith('/itsm/knowledge')
    await itsmPortalApi.createKnowledge({ title: '手册', content: '正文' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/knowledge', { title: '手册', content: '正文' })
    await itsmPortalApi.submitKnowledgeReview(9)
    expect(postSpy).toHaveBeenCalledWith('/itsm/knowledge/9/submit-review', {})
    await itsmPortalApi.retireKnowledge(9, '下架')
    expect(postSpy).toHaveBeenCalledWith('/itsm/knowledge/9/retire', { reason: '下架' })

    await itsmPortalApi.listImprovementActions()
    expect(getSpy).toHaveBeenCalledWith('/itsm/improvement-actions')
    await itsmPortalApi.createImprovementAction({ title: '改进', source_type: 'problem', source_ref: 'PRB-1' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/improvement-actions', expect.objectContaining({ source_ref: 'PRB-1' }))
    await itsmPortalApi.patchImprovementAction(3, { status: 'completed' })
    expect(patchSpy).toHaveBeenCalledWith('/itsm/improvement-actions/3', { status: 'completed' })
  })

  it('writes SLA, incidents and master data through exact endpoints', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ items: [], total: 0 } as never)
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: { id: 2 } } as never)
    const putSpy = vi.spyOn(api, 'put').mockResolvedValue({} as never)
    const patchSpy = vi.spyOn(api, 'patch').mockResolvedValue({ id: 2 } as never)

    await itsmPortalApi.listSlaCalendars()
    expect(getSpy).toHaveBeenCalledWith('/itsm/sla/calendars')
    await itsmPortalApi.createSlaCalendar({
      code: 'WORKDAY-CN',
      name: '工作日',
      timezone: 'Asia/Shanghai',
      weekly_schedule: { mon: [['09:00', '17:00']] },
    })
    expect(postSpy).toHaveBeenCalledWith('/itsm/sla/calendars', expect.objectContaining({ code: 'WORKDAY-CN' }))
    await itsmPortalApi.listSlaPolicies()
    expect(getSpy).toHaveBeenCalledWith('/itsm/sla/policies')
    await itsmPortalApi.createSlaPolicy({
      code: 'SLA-P2',
      name: 'P2',
      response_minutes: 60,
      resolution_minutes: 480,
      calendar_id: 1,
    })
    expect(postSpy).toHaveBeenCalledWith('/itsm/sla/policies', expect.objectContaining({ code: 'SLA-P2' }))
    await itsmPortalApi.listSlaTrackers()
    expect(getSpy).toHaveBeenCalledWith('/itsm/sla/trackers')
    await itsmPortalApi.startSlaTracker({ policy_id: 1, subject_type: 'problem', subject_id: 5 })
    expect(postSpy).toHaveBeenCalledWith('/itsm/sla/trackers', {
      policy_id: 1,
      subject_type: 'problem',
      subject_id: 5,
    })
    await itsmPortalApi.pauseSlaTracker(21, '等供应商')
    expect(postSpy).toHaveBeenCalledWith('/itsm/sla/trackers/21/pause', { reason: '等供应商' })
    await itsmPortalApi.resumeSlaTracker(21)
    expect(postSpy).toHaveBeenCalledWith('/itsm/sla/trackers/21/resume', {})
    await itsmPortalApi.evaluateSlaTracker(21)
    expect(postSpy).toHaveBeenCalledWith('/itsm/sla/trackers/21/evaluate', {})

    await itsmPortalApi.createIncident({ title: '支付中断' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/incidents', { title: '支付中断' })
    await itsmPortalApi.updateIncident(44, { root_cause: '网关故障' })
    expect(putSpy).toHaveBeenCalledWith('/itsm/incidents/44', { root_cause: '网关故障' })
    await itsmPortalApi.closeIncident(44)
    expect(postSpy).toHaveBeenCalledWith('/itsm/incidents/44/close', {})
    await itsmPortalApi.closeIncidentAction(44, 0, '已完成')
    expect(postSpy).toHaveBeenCalledWith('/itsm/incidents/44/actions/0/close', { completion_note: '已完成' })

    await itsmPortalApi.listOrganizations()
    expect(getSpy).toHaveBeenCalledWith('/master-data/organizations')
    await itsmPortalApi.createOrganization({ code: 'ORG-CORE', name: '核心银行部' })
    expect(postSpy).toHaveBeenCalledWith('/master-data/organizations', { code: 'ORG-CORE', name: '核心银行部' })
    await itsmPortalApi.patchOrganization(1, { status: 'inactive' })
    expect(patchSpy).toHaveBeenCalledWith('/master-data/organizations/1', { status: 'inactive' })
    await itsmPortalApi.listVendors()
    expect(getSpy).toHaveBeenCalledWith('/master-data/vendors')
    await itsmPortalApi.createVendor({ code: 'V-1', name: '供应商' })
    expect(postSpy).toHaveBeenCalledWith('/master-data/vendors', { code: 'V-1', name: '供应商' })
    await itsmPortalApi.patchVendor(2, { risk_level: 'high' })
    expect(patchSpy).toHaveBeenCalledWith('/master-data/vendors/2', { risk_level: 'high' })
    await itsmPortalApi.listServiceCatalog()
    expect(getSpy).toHaveBeenCalledWith('/master-data/service-catalog')
    await itsmPortalApi.createServiceCatalog({ code: 'SVC-1', name: '支付', owning_org_id: 1, vendor_id: 2 })
    expect(postSpy).toHaveBeenCalledWith('/master-data/service-catalog', expect.objectContaining({ code: 'SVC-1' }))
    await itsmPortalApi.patchServiceCatalog(3, { criticality: 'high' })
    expect(patchSpy).toHaveBeenCalledWith('/master-data/service-catalog/3', { criticality: 'high' })
  })

  it('normalizes change payloads, executes, reviews and validates emergency exemptions', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      item: {
        id: 12,
        change_no: 'CR-2026-012',
        title: '调整连接池',
        application: 'CBS',
        system_tier: 'A',
        change_type: 'standard',
        status: 'draft',
        impact_scope: '低',
        rollback_plan: '回滚',
        cab_approvers: ['ops_a'],
        created_at: '2026-12-26T04:00:00Z',
      },
    } as never)
    const created = await createChangeRequest({
      title: ' 调整连接池 ',
      app_code: 'CBS',
      app_tier: 'A',
      change_level: 'standard',
      impact_summary: ' 低 ',
      rollback_plan: ' 回滚 ',
      cab_approvers: [' ops_a ', 'ops_a', ''],
      description: ' 补充说明 ',
      planned_window_start: '2026-12-26T10:00',
      planned_window_end: '2026-12-26T10:00:00Z',
      freeze_exemption_ref: 'EX-1',
    } as never)
    expect(created.id).toBe(12)
    expect(postSpy).toHaveBeenCalledWith(
      '/itsm/changes',
      expect.objectContaining({
        title: '调整连接池',
        cab_approvers: ['ops_a'],
        description: '补充说明',
        emergency_exemption_no: 'EX-1',
        planned_end: '2026-12-26T10:00:00Z',
      }),
    )

    await decideChangeApprovalStage(12, 'cab/review', { decision: 'approved', comment: ' 同意 ' })
    expect(postSpy).toHaveBeenCalledWith('/itsm/changes/12/approvals/cab%2Freview/decide', {
      decision: 'approved',
      comment: '同意',
    })
    await recordChangeExecution(12, {
      center: 'pam',
      external_run_ref: ' RUN-1 ',
      result: 'passed',
      evidence_digest: ' sha256:abc ',
    } as never)
    expect(postSpy).toHaveBeenCalledWith('/itsm/changes/12/executions', {
      center: 'pam',
      external_run_ref: 'RUN-1',
      result: 'passed',
      evidence_digest: 'sha256:abc',
    })
    await submitChangePostReview(12, {
      outcome: ' success ',
      incident_ref: ' INC-1 ',
      lesson: ' 经验 ',
      action_items: [' 改进项 ', ''],
    } as never)
    expect(postSpy).toHaveBeenCalledWith('/itsm/changes/12/post-review', {
      outcome: 'success',
      incident_ref: 'INC-1',
      lesson: '经验',
      action_items: ['改进项'],
    })

    await expect(
      createEmergencyExemption({ ticket_id: '0', reason: 'r', expires_at: '', reviewer: 'x' } as never),
    ).rejects.toThrow('工单 ID 必须为正整数')
    await createEmergencyExemption({
      ticket_id: '7',
      reason: ' 紧急变更 ',
      expires_at: '2026-12-27T00:00',
      reviewer: ' cab ',
    } as never)
    expect(postSpy).toHaveBeenCalledWith(
      '/itsm/emergency-exemptions',
      expect.objectContaining({ ticket_id: 7, reason: '紧急变更', reviewer: 'cab' }),
    )
  })
})

describe('workflowCenterApi & notificationCenterApi adapters', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('unwraps workflow envelopes and falls back to raw items', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ items: [], total: 0 } as never)
    await workflowCenterApi.listDefinitions()
    expect(getSpy).toHaveBeenCalledWith('/workflow/definitions')
    await workflowCenterApi.listInstances()
    expect(getSpy).toHaveBeenCalledWith('/workflow/instances')
    await workflowCenterApi.listDelegations()
    expect(getSpy).toHaveBeenCalledWith('/workflow/delegations')

    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: { id: 3 } } as never)
    expect((await workflowCenterApi.registerDefinition({ key: 'k', version: 1, name: 'n', stages: [] })).id).toBe(3)
    expect(postSpy).toHaveBeenCalledWith('/workflow/definitions', { key: 'k', version: 1, name: 'n', stages: [] })
    await workflowCenterApi.startInstance({ definition_key: 'k', business_type: 'b', business_id: 1 })
    expect(postSpy).toHaveBeenCalledWith('/workflow/instances', {
      definition_key: 'k',
      business_type: 'b',
      business_id: 1,
    })
    await workflowCenterApi.delegate(11, { delegate: 'bob', starts_at: 'a', ends_at: 'b' })
    expect(postSpy).toHaveBeenCalledWith('/workflow/instances/11/delegate', {
      delegate: 'bob',
      starts_at: 'a',
      ends_at: 'b',
    })
    await workflowCenterApi.createDelegation({ delegate: 'bob', starts_at: 'a', ends_at: 'b', workflow_key: 'k' })
    expect(postSpy).toHaveBeenCalledWith('/workflow/delegations', {
      delegate: 'bob',
      starts_at: 'a',
      ends_at: 'b',
      workflow_key: 'k',
    })

    // raw (non-enveloped) responses pass through unwrapItem unchanged
    vi.spyOn(api, 'post').mockResolvedValueOnce({ id: 9 } as never)
    expect((await workflowCenterApi.registerDefinition({ key: 'raw', version: 1, name: 'n', stages: [] })).id).toBe(9)
    vi.spyOn(api, 'get').mockResolvedValueOnce({ id: 10 } as never)
    expect((await workflowCenterApi.getInstance(10)).id).toBe(10)
  })

  it('calls every notification center endpoint', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ items: [], total: 0 } as never)
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({} as never)
    const putSpy = vi.spyOn(api, 'put').mockResolvedValue({} as never)
    const delSpy = vi.spyOn(api, 'del').mockResolvedValue({} as never)

    await notificationCenterApi.listSubscriptions()
    expect(getSpy).toHaveBeenCalledWith('/notifications/subscriptions')
    await notificationCenterApi.createSubscription({
      event_type: 'incident.*',
      min_severity: 'info',
      channels: ['inbox'],
      delivery_mode: 'immediate',
      enabled: true,
    })
    expect(postSpy).toHaveBeenCalledWith(
      '/notifications/subscriptions',
      expect.objectContaining({ event_type: 'incident.*' }),
    )
    await notificationCenterApi.updateSubscription(9, { enabled: false })
    expect(putSpy).toHaveBeenCalledWith('/notifications/subscriptions/9', { enabled: false })
    await notificationCenterApi.deleteSubscription(9)
    expect(delSpy).toHaveBeenCalledWith('/notifications/subscriptions/9')
    await notificationCenterApi.getPreferences()
    expect(getSpy).toHaveBeenCalledWith('/notifications/preferences')
    await notificationCenterApi.updatePreferences({ digest_enabled: true })
    expect(putSpy).toHaveBeenCalledWith('/notifications/preferences', { digest_enabled: true })
    await notificationCenterApi.listOncall()
    expect(getSpy).toHaveBeenCalledWith('/notifications/on-call')
    await notificationCenterApi.createOncall({
      principal_username: 'a',
      agent_username: 'b',
      starts_at: 's',
      ends_at: 'e',
    })
    expect(postSpy).toHaveBeenCalledWith('/notifications/on-call', expect.objectContaining({ principal_username: 'a' }))
    await notificationCenterApi.updateOncall(4, { enabled: false })
    expect(putSpy).toHaveBeenCalledWith('/notifications/on-call/4', { enabled: false })
    await notificationCenterApi.deleteOncall(4)
    expect(delSpy).toHaveBeenCalledWith('/notifications/on-call/4')
    await notificationCenterApi.listDeliveries()
    expect(getSpy).toHaveBeenCalledWith('/notifications/deliveries')
    await notificationCenterApi.listDeliveryAttempts(77)
    expect(getSpy).toHaveBeenCalledWith('/notifications/deliveries/77/attempts')
    await notificationCenterApi.listDigests()
    expect(getSpy).toHaveBeenCalledWith('/notifications/digests')
    await notificationCenterApi.runDigests()
    expect(postSpy).toHaveBeenCalledWith('/notifications/digests/run', {})
  })

  it('redacts private keys, truncates long text and handles empty input', () => {
    expect(redactSensitiveText(null)).toBe('')
    expect(redactSensitiveText('   ')).toBe('')
    const key = 'BEGIN RSA PRIVATE KEY MIIEow END RSA PRIVATE KEY'
    const redacted = redactSensitiveText(key)
    expect(redacted).toContain('[REDACTED PRIVATE KEY]')
    expect(redacted).not.toContain('BEGIN')
    const long = redactSensitiveText('a'.repeat(30), 10)
    expect(long).toBe(`${'a'.repeat(10)}…`)
  })
})
