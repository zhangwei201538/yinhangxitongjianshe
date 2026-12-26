import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import DualControlModal from '@/components/DualControlModal.vue'
import ChangeRequestPanel from '@/components/itsm/ChangeRequestPanel.vue'
import MajorIncidentCard from '@/components/itsm/MajorIncidentCard.vue'
import * as aamApi from '@/api/aamPortal'
import { ApiError, api } from '@/api/client'
import * as itsmApi from '@/api/itsm'
import * as itsmPortalApi from '@/api/itsmPortal'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

function makeChangeFixture(overrides: Partial<itsmApi.ChangeRequestItem> = {}): itsmApi.ChangeRequestItem {
  return {
    id: 1,
    cr_number: 'CR-20261219-ABC123',
    title: '核心账务日终批量调度参数优化',
    description: '优化批量并发参数',
    app_code: 'CBS',
    app_tier: 'A',
    change_level: 'major',
    status: 'pending_cab',
    impact_summary: '影响夜间 01:00-01:20 批量作业吞吐，联机交易无中断。',
    rollback_plan: '恢复上一版本配置基线并重启批处理节点，预计回退耗时 5 分钟。',
    planned_window_start: '2026-12-20T01:00:00Z',
    planned_window_end: '2026-12-20T02:00:00Z',
    freeze_exemption_ref: '',
    requester: 'chenyu.cs',
    cab_approvers: ['zhoumin', 'lisi'],
    dual_approval_required: true,
    required_approvals: 2,
    cab_approvals: [
      {
        id: 11,
        stage: '第 1 级会签',
        level: 1,
        approver: 'zhoumin',
        decision: 'approved',
        comment: '预演压测通过，回退脚本已验证',
        aam_verified: true,
        approval_token_ref: '已核验',
        decided_at: '2026-12-19T07:50:00Z',
      },
      {
        id: 12,
        stage: '第 2 级会签',
        level: 2,
        approver: 'lisi',
        decision: 'pending',
        comment: '',
        aam_verified: false,
        approval_token_ref: '',
        decided_at: null,
      },
    ],
    pvt_result: undefined,
    pvt_note: '',
    created_at: '2026-12-19T06:00:00Z',
    ...overrides,
  }
}

function makeIncidentFixture(
  overrides: Partial<itsmApi.MajorIncidentReportItem> = {},
): itsmApi.MajorIncidentReportItem {
  return {
    id: 1,
    incident_code: 'MIR-20261219-XYZ789',
    title: '支付清算前置网关短时超时抖动',
    severity: 'P1',
    status: 'investigating',
    affected_systems: ['PCC'],
    impact_scope: '支付前置节点短暂延迟',
    commander: 'wang_sre',
    regulatory_report: '已向总行科技风险部提交快报编号 R-2026-09',
    regulatory_report_status: 'reported',
    regulatory_deadline: null,
    started_at: '2026-12-19T09:12:00Z',
    rca_summary: '连接池上限配置偏低引发排队。',
    action_items: [
      {
        id: '1',
        title: '核查上游连接池上限与限流阈值',
        owner: '支付运维组',
        due_date: '2026-12-21',
        status: 'in_progress',
      },
      {
        id: '2',
        title: '补充慢调用自动摘除回归用例',
        owner: '质量保障部',
        due_date: '2026-12-24',
        status: 'open',
      },
    ],
    ...overrides,
  }
}

function setOperatorUser(username = 'ops_user') {
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username,
    full_name: '运维员',
    role: 'operator',
    email: `${username}@bank.internal`,
    is_active: true,
    last_login_at: null,
  }
}

describe('A-14 DualControlModal backend token flow', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('creates a challenge, verifies second-person credentials, and emits approvalToken', async () => {
    const chSpy = vi.spyOn(aamApi, 'createDualControlChallenge').mockResolvedValue({
      challenge_id: 'dc_test_1234',
      action: 'ticket:ops_approve',
      resource_id: 'CR-2026-0042',
      requester: 'dev_user',
      change_request_id: 'CR-2026-0042',
      reason: '',
      status: 'pending',
      approver: null,
      comment: '',
      mfa_verified: false,
      approved_at: null,
      token_expires_at: null,
      consumed_at: null,
      consumed_by: null,
      expires_at: '2026-12-19T10:00:00Z',
      created_at: '2026-12-19T09:55:00Z',
    })
    const appSpy = vi.spyOn(aamApi, 'approveDualControlChallenge').mockResolvedValue({
      challenge_id: 'dc_test_1234',
      approval_token: 'aam_dc_secret_once',
      action: 'ticket:ops_approve',
      resource_id: 'CR-2026-0042',
      requester: 'dev_user',
      approver: 'qa_reviewer',
      change_request_id: 'CR-2026-0042',
      mfa_verified: true,
      ttl_seconds: 300,
      expires_at: '2026-12-19T10:05:00Z',
    })

    const wrapper = mount(DualControlModal, {
      props: {
        open: true,
        applicant: 'dev_user',
        useBackendToken: true,
        action: 'ticket:ops_approve',
        resourceId: 'CR-2026-0042',
        defaultChangeRequestId: 'CR-2026-0042',
      },
    })

    expect(wrapper.find('[data-testid="dual-control-token-banner"]').exists()).toBe(true)
    await wrapper.get('input[aria-label="复核人账号"]').setValue('qa_reviewer')
    await wrapper.get('input[aria-label="复核人登录密码"]').setValue('StrongPass!2026')
    await wrapper.get('input[aria-label="TOTP 动态口令"]').setValue('123456')
    await wrapper.get('textarea[aria-label="审批意见"]').setValue('核验变更影响面与回退方案通过')

    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(chSpy).toHaveBeenCalledTimes(1)
    expect(appSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        challenge_id: 'dc_test_1234',
        approver_username: 'qa_reviewer',
        approver_password: 'StrongPass!2026',
        otp: '123456',
      }),
    )
    expect(wrapper.emitted('confirm')?.[0]).toEqual([
      expect.objectContaining({
        changeRequestId: 'CR-2026-0042',
        reviewer: 'qa_reviewer',
        challengeId: 'dc_test_1234',
        approvalToken: 'aam_dc_secret_once',
        mfaVerified: true,
      }),
    ])
  })
})

describe('A-20 ITSM API DTO adapter and state machine endpoints', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('does not export fake fallback fixtures', () => {
    expect('FALLBACK_CHANGES' in itsmApi).toBe(false)
    expect('FALLBACK_MAJOR_INCIDENTS' in itsmApi).toBe(false)
    expect('FALLBACK_INBOX_ITEMS' in itsmApi).toBe(false)
  })

  it('maps backend change DTO envelope and returns empty unavailable state on error', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValueOnce({
      total: 1,
      items: [
        {
          id: 42,
          change_no: 'CR-20261219-0042',
          title: '核心账务升级',
          description: '升级交易组件',
          change_type: 'major',
          application: 'CBS',
          system_tier: 'A',
          impact_scope: '夜间批处理短暂停顿',
          rollback_plan: '回切旧版本镜像',
          planned_start: '2026-12-20T01:00:00Z',
          planned_end: '2026-12-20T02:00:00Z',
          status: 'pending_cab',
          applicant: 'alice',
          cab_approvers: ['bob', 'carol'],
          dual_approval_required: true,
          required_approvals: 2,
          emergency_exemption_no: 'EX-2026-01',
          pvt_result: 'passed',
          pvt_summary: '交易成功率 99.99%',
          pvt_verified_by: 'bob',
          created_at: '2026-12-19T06:00:00Z',
          updated_at: '2026-12-19T07:00:00Z',
          approvals: [
            {
              id: 7,
              change_id: 42,
              approver: 'bob',
              level: 1,
              decision: 'approved',
              comment: '方案完整',
              aam_verified: true,
              decided_at: '2026-12-19T07:05:00Z',
            },
          ],
        },
      ],
    })

    const ok = await itsmApi.listChangeRequests()
    expect(getSpy).toHaveBeenCalledWith('/itsm/changes', { timeoutMs: 6000 })
    expect(ok.source).toBe('live')
    expect(ok.items).toHaveLength(1)
    expect(ok.items[0]).toMatchObject({
      id: 42,
      cr_number: 'CR-20261219-0042',
      app_code: 'CBS',
      app_tier: 'A',
      change_level: 'major',
      impact_summary: '夜间批处理短暂停顿',
      planned_window_start: '2026-12-20T01:00:00Z',
      planned_window_end: '2026-12-20T02:00:00Z',
      freeze_exemption_ref: 'EX-2026-01',
      requester: 'alice',
      pvt_note: '交易成功率 99.99%',
      cab_approvals: [
        {
          id: 7,
          stage: '第 1 级会签',
          approver: 'bob',
          decision: 'approved',
          comment: '方案完整',
          approval_token_ref: '已核验',
          decided_at: '2026-12-19T07:05:00Z',
        },
      ],
    })
    expect(ok.items[0].env).toBeUndefined()

    getSpy.mockRejectedValueOnce(new ApiError('服务暂不可用', 503))
    const errRes = await itsmApi.listChangeRequests()
    expect(errRes.source).toBe('unavailable')
    expect(errRes.items).toEqual([])
    expect(errRes.message).toContain('服务暂不可用')
  })

  it('sends strictly backend field names on create and unwraps { item }', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      item: {
        id: 88,
        change_no: 'CR-20261219-0088',
        title: '核心参数调整',
        change_type: 'major',
        application: 'CBS',
        system_tier: 'A',
        impact_scope: '影响夜间批量作业吞吐',
        rollback_plan: '恢复上一版本配置基线',
        planned_start: '2026-12-20T01:00:00Z',
        planned_end: '2026-12-20T02:00:00Z',
        status: 'draft',
        applicant: 'ops_user',
        cab_approvers: ['bob', 'carol'],
        approvals: [],
      },
    })

    const created = await itsmPortalApi.createChangeRequest({
      title: '核心参数调整',
      description: '调整日终批量线程数',
      app_code: 'CBS',
      app_tier: 'A',
      change_level: 'major',
      impact_summary: '影响夜间批量作业吞吐',
      rollback_plan: '恢复上一版本配置基线',
      planned_window_start: '2026-12-20T01:00',
      planned_window_end: '2026-12-20T02:00',
      freeze_exemption_ref: 'EX-001',
      cab_approvers: ['bob', 'carol'],
    })

    expect(postSpy).toHaveBeenCalledTimes(1)
    const [path, body] = postSpy.mock.calls[0]
    expect(path).toBe('/itsm/changes')
    const sent = body as Record<string, unknown>
    expect(sent).toMatchObject({
      title: '核心参数调整',
      description: '调整日终批量线程数',
      application: 'CBS',
      system_tier: 'A',
      change_type: 'major',
      impact_scope: '影响夜间批量作业吞吐',
      rollback_plan: '恢复上一版本配置基线',
      emergency_exemption_no: 'EX-001',
      cab_approvers: ['bob', 'carol'],
    })
    expect(typeof sent.planned_start).toBe('string')
    expect(String(sent.planned_start)).toMatch(/Z$/)
    expect(String(sent.planned_end)).toMatch(/Z$/)
    expect(sent).not.toHaveProperty('env')
    expect(sent).not.toHaveProperty('app_code')
    expect(sent).not.toHaveProperty('app_tier')
    expect(sent).not.toHaveProperty('change_level')
    expect(sent).not.toHaveProperty('impact_summary')
    expect(sent).not.toHaveProperty('planned_window_start')
    expect(sent).not.toHaveProperty('planned_window_end')
    expect(sent).not.toHaveProperty('freeze_exemption_ref')
    expect(created.cr_number).toBe('CR-20261219-0088')
  })

  it('calls exact backend endpoints for submit, approve, reject, execute, start-pvt, pvt, and rollback', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      item: {
        id: 10,
        change_no: 'CR-10',
        title: 't',
        change_type: 'standard',
        status: 'draft',
        approvals: [],
      },
    })

    await itsmPortalApi.submitChangeRequest(10)
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/submit', {})

    await itsmPortalApi.approveChangeRequest(10, { comment: '同意通过', approval_token: 'tok-123' })
    const [, approveBody] = postSpy.mock.calls[postSpy.mock.calls.length - 1]
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/approve', {
      comment: '同意通过',
      approval_token: 'tok-123',
    })
    expect(approveBody).not.toHaveProperty('decision')

    await itsmPortalApi.rejectChangeRequest(10, { comment: '回退方案不足' })
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/reject', { comment: '回退方案不足' })

    await itsmPortalApi.executeChangeRequest(10)
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/execute', {})

    await itsmPortalApi.startPvtChangeRequest(10)
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/start-pvt', {})

    await itsmPortalApi.closeChangeRequestPvt(10, { result: 'passed', summary: '生产拨测正常' })
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/pvt', {
      result: 'passed',
      summary: '生产拨测正常',
    })

    await itsmPortalApi.rollbackChangeRequest(10, { reason: '错误率上升触发回滚' })
    expect(postSpy).toHaveBeenLastCalledWith('/itsm/changes/10/rollback', {
      reason: '错误率上升触发回滚',
    })
  })

  it('maps backend major incident DTO honestly without fabricating regulatory status or deadline', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValueOnce({
      total: 2,
      items: [
        {
          id: 5,
          incident_no: 'MIR-20261219-005',
          title: '支付中断',
          severity: 'P1',
          application: 'PCC',
          impact_scope: '华东机房支付链路',
          regulatory_report: '已登记银保监快报 2026-12',
          root_cause: '数据库主从切换异常',
          rca: '',
          created_by: 'sre_lead',
          detected_at: '2026-12-19T08:00:00Z',
          status: 'correcting',
          action_items: [
            { id: 1, title: '加固切换探活', owner: 'DBA', due_date: '2026-12-21', status: 'closed' },
            { id: 2, title: '补充演练', owner: 'SRE', due_date: '2026-12-25', status: 'in_progress' },
          ],
        },
        {
          id: 6,
          incident_no: 'MIR-20261219-006',
          title: '报表延迟',
          severity: 'P2',
          application: '',
          impact_scope: '批量报表延迟 20 分钟',
          regulatory_report: '',
          root_cause: '',
          rca: '上游队列积压',
          created_by: 'ops_user',
          detected_at: '2026-12-19T09:00:00Z',
          status: 'open',
          action_items: [{ id: 1, title: '扩容消费者', owner: 'OPS', due_date: '2026-12-22', status: 'open' }],
        },
      ],
    })

    const res = await itsmApi.listMajorIncidents()
    expect(res.source).toBe('live')
    expect(res.items[0]).toMatchObject({
      incident_code: 'MIR-20261219-005',
      affected_systems: ['PCC'],
      commander: 'sre_lead',
      regulatory_report_status: 'reported',
      regulatory_deadline: null,
      started_at: '2026-12-19T08:00:00Z',
      rca_summary: '数据库主从切换异常',
      action_items: [
        { id: '1', status: 'done' },
        { id: '2', status: 'in_progress' },
      ],
    })
    expect(res.items[1]).toMatchObject({
      affected_systems: [],
      impact_scope: '批量报表延迟 20 分钟',
      regulatory_report_status: 'not_recorded',
      rca_summary: '上游队列积压',
    })

    getSpy.mockRejectedValueOnce(new Error('network down'))
    const errRes = await itsmApi.listMajorIncidents()
    expect(errRes.source).toBe('unavailable')
    expect(errRes.items).toEqual([])
  })
})

describe('A-20 ChangeRequestPanel & MajorIncidentCard UI', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    vi.spyOn(itsmApi, 'fetchChangeMetrics').mockResolvedValue({
      active_freeze_windows: 0,
      avg_approval_hours: 1.5,
      change_success_rate: 99.5,
      rollback_rate: 0.5,
      unreviewed_count: 0,
      source: 'live',
    })
  })

  it('validates mandatory fields and CAB approvers count (excluding applicant) in ChangeRequestPanel', async () => {
    setOperatorUser('ops_user')
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({
      items: [],
      source: 'unavailable',
      message: '未接入：/api/v1/itsm/changes 暂不可用',
    })

    const wrapper = mount(ChangeRequestPanel)
    await flushPromises()
    expect(wrapper.get('[data-testid="cr-fallback-banner"]').text()).toContain('未接入')

    await wrapper.get('[data-testid="cr-create-toggle"]').trigger('click')
    await wrapper.get('[data-testid="cr-create-form"]').trigger('submit')
    expect(wrapper.get('[data-testid="cr-form-error"]').text()).toContain('变更标题')

    await wrapper.get('input[placeholder*="核心账务"]').setValue('核心升级测试单')
    await wrapper.get('textarea[aria-label="影响面说明"]').setValue('影响夜间批量调度任务短时暂停')
    await wrapper.get('textarea[aria-label="回退方案"]').setValue('恢复旧版本配置并重启相关节点')
    await wrapper.get('input[aria-label="CAB 会签人"]').setValue('ops_user, bob')
    await wrapper.get('[data-testid="cr-create-form"]').trigger('submit')
    expect(wrapper.get('[data-testid="cr-form-error"]').text()).toContain('2 名')
  })

  it('surfaces backend 422 / 403 error details when creating or transitioning changes', async () => {
    setOperatorUser('ops_user')
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({
      items: [makeChangeFixture({ id: 7, status: 'draft' })],
      source: 'live',
    })
    vi.spyOn(itsmPortalApi, 'createChangeRequest').mockRejectedValue(new ApiError('change_type: 非法字段', 422))

    const wrapper = mount(ChangeRequestPanel)
    await flushPromises()
    await wrapper.get('[data-testid="cr-create-toggle"]').trigger('click')
    await wrapper.get('input[placeholder*="核心账务"]').setValue('核心升级测试单')
    await wrapper.get('textarea[aria-label="影响面说明"]').setValue('影响夜间批量调度任务短时暂停')
    await wrapper.get('textarea[aria-label="回退方案"]').setValue('恢复旧版本配置并重启相关节点')
    await wrapper.get('input[aria-label="CAB 会签人"]').setValue('bob, carol')
    await wrapper.get('[data-testid="cr-create-form"]').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="cr-form-error"]').text()).toContain('change_type: 非法字段')
  })

  it('drives state machine buttons across draft, pending_cab, approved, executing, and pvt_pending', async () => {
    setOperatorUser('ops_user')
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')
    const listSpy = vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({
      items: [makeChangeFixture({ id: 1, status: 'draft', env: undefined })],
      source: 'live',
    })
    const submitSpy = vi
      .spyOn(itsmPortalApi, 'submitChangeRequest')
      .mockResolvedValue(makeChangeFixture({ id: 1, status: 'pending_cab' }))
    const rejectSpy = vi
      .spyOn(itsmPortalApi, 'rejectChangeRequest')
      .mockResolvedValue(makeChangeFixture({ id: 1, status: 'rejected' }))
    const execSpy = vi
      .spyOn(itsmPortalApi, 'executeChangeRequest')
      .mockResolvedValue(makeChangeFixture({ id: 1, status: 'executing' }))
    const startPvtSpy = vi
      .spyOn(itsmPortalApi, 'startPvtChangeRequest')
      .mockResolvedValue(makeChangeFixture({ id: 1, status: 'pvt_pending' }))
    const pvtSpy = vi
      .spyOn(itsmPortalApi, 'closeChangeRequestPvt')
      .mockResolvedValue(makeChangeFixture({ id: 1, status: 'closed' }))
    const rollbackSpy = vi
      .spyOn(itsmPortalApi, 'rollbackChangeRequest')
      .mockResolvedValue(makeChangeFixture({ id: 1, status: 'rolled_back' }))

    const wrapper = mount(ChangeRequestPanel)
    await flushPromises()
    expect(wrapper.text()).toContain('未记录')

    // draft -> submit
    await wrapper.get('[data-testid="cr-submit-cab-btn"]').trigger('click')
    await flushPromises()
    expect(submitSpy).toHaveBeenCalledWith(1)

    // pending_cab -> reject
    listSpy.mockResolvedValue({ items: [makeChangeFixture({ id: 1, status: 'pending_cab' })], source: 'live' })
    await wrapper.get('[data-testid="cr-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="cr-cab-approve-btn"]').exists()).toBe(true)
    await wrapper.get('[data-testid="cr-reject-comment-input"]').setValue('回退窗口不足')
    await wrapper.get('[data-testid="cr-cab-reject-btn"]').trigger('click')
    await flushPromises()
    expect(rejectSpy).toHaveBeenCalledWith(1, { comment: '回退窗口不足' })

    // approved -> execute
    listSpy.mockResolvedValue({ items: [makeChangeFixture({ id: 1, status: 'approved' })], source: 'live' })
    await wrapper.get('[data-testid="cr-refresh-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="cr-execute-btn"]').trigger('click')
    await flushPromises()
    expect(execSpy).toHaveBeenCalledWith(1)

    // executing -> start-pvt
    listSpy.mockResolvedValue({ items: [makeChangeFixture({ id: 1, status: 'executing' })], source: 'live' })
    await wrapper.get('[data-testid="cr-refresh-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="cr-start-pvt-btn"]').trigger('click')
    await flushPromises()
    expect(startPvtSpy).toHaveBeenCalledWith(1)

    // pvt_pending -> pvt passed & rollback
    listSpy.mockResolvedValue({ items: [makeChangeFixture({ id: 1, status: 'pvt_pending' })], source: 'live' })
    await wrapper.get('[data-testid="cr-refresh-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="cr-pvt-note-input"]').setValue('核心交易成功率正常')
    await wrapper.get('[data-testid="cr-pvt-pass-btn"]').trigger('click')
    await flushPromises()
    expect(pvtSpy).toHaveBeenCalledWith(1, { result: 'passed', summary: '核心交易成功率正常' })

    await wrapper.get('[data-testid="cr-rollback-reason-input"]').setValue('下游延迟异常回滚')
    await wrapper.get('[data-testid="cr-rollback-btn"]').trigger('click')
    await flushPromises()
    expect(rollbackSpy).toHaveBeenCalledWith(1, { reason: '下游延迟异常回滚' })

    // 403 error surfaced cleanly
    submitSpy.mockRejectedValueOnce(new ApiError('职责分离：审批人必须不同于申请人', 403))
    listSpy.mockResolvedValue({ items: [makeChangeFixture({ id: 1, status: 'draft' })], source: 'live' })
    await wrapper.get('[data-testid="cr-refresh-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="cr-submit-cab-btn"]').trigger('click')
    await flushPromises()
    expect(notifySpy).toHaveBeenCalledWith('职责分离：审批人必须不同于申请人', 'error')
  })

  it('renders MajorIncidentCard with honest regulatory badge, empty deadline, and action item progress', async () => {
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({
      items: [makeIncidentFixture()],
      source: 'live',
    })

    const wrapper = mount(MajorIncidentCard)
    await flushPromises()
    expect(wrapper.find('[data-testid="mi-fallback-banner"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('MIR-20261219-XYZ789')
    expect(wrapper.text()).toContain('已填报（待校验）')
    expect(wrapper.text()).toContain('未设定')
    expect(wrapper.text()).toContain('已闭环 0 / 2')

    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValueOnce({
      items: [],
      source: 'unavailable',
      message: '未接入：/api/v1/itsm/incidents 暂不可用',
    })
    const unavailableWrapper = mount(MajorIncidentCard)
    await flushPromises()
    expect(unavailableWrapper.get('[data-testid="mi-fallback-banner"]').text()).toContain('未接入')
    expect(unavailableWrapper.text()).toContain('暂无重大故障报告')
  })
})
