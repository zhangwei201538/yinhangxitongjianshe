// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import ProblemWorkbench from '@/components/itsm/ProblemWorkbench.vue'
import WorkflowCenterPanel from '@/components/itsm/WorkflowCenterPanel.vue'
import NotificationCenterPanel from '@/components/itsm/NotificationCenterPanel.vue'
import { itsmPortalApi, type ProblemRecord } from '@/api/itsmPortal'
import * as itsmApi from '@/api/itsm'
import { workflowCenterApi, type WorkflowInstanceDetail } from '@/api/workflowCenter'
import { notificationCenterApi, type NotificationPreferenceRecord } from '@/api/notificationCenter'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import type { Role } from '@/api/types'

const NOW = '2026-12-26T04:00:00Z'
const wrappers: VueWrapper[] = []

async function mountWithAuth(component: unknown, query: Record<string, string> = {}, role: Role = 'operator') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username: role === 'viewer' ? 'viewer1' : role === 'admin' ? 'admin' : 'ops_a',
    full_name: '运维员',
    role,
    email: 'ops@bank.internal',
    is_active: true,
    last_login_at: null,
  }
  const ui = useUiStore()
  const confirmSpy = vi.spyOn(ui, 'confirmDialog').mockResolvedValue(true)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  })
  await router.push({ path: '/', query })
  await router.isReady()
  const wrapper = mount(component as never, { global: { plugins: [pinia, router] } })
  wrappers.push(wrapper)
  await flushPromises()
  return { wrapper, router, ui, confirmSpy }
}

function setBodyField(testid: string, value: string) {
  const el = document.body.querySelector(`[data-testid="${testid}"]`) as
    HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement | null
  expect(el, `missing ${testid}`).toBeTruthy()
  el!.value = value
  el!.dispatchEvent(new Event('input', { bubbles: true }))
  el!.dispatchEvent(new Event('change', { bubbles: true }))
}

function clickBody(testid: string) {
  const btn = document.body.querySelector(`[data-testid="${testid}"]`) as HTMLButtonElement | null
  expect(btn, `missing ${testid}`).toBeTruthy()
  btn!.click()
}

function bodyText(): string {
  return document.body.textContent || ''
}

function makeProblem(overrides: Partial<ProblemRecord> = {}): ProblemRecord {
  return {
    id: 5,
    problem_no: 'PRB-20261226-0005',
    title: '支付网关连接池耗尽',
    description: '高峰期间歇超时',
    severity: 'P2',
    status: 'new',
    application_id: null,
    service_id: null,
    owner: 'ops_a',
    assigned_to: '',
    root_cause: '',
    workaround: '',
    evidence: [],
    change_ref: null,
    execution_ref: null,
    execution_evidence_digest: null,
    resolution_summary: '',
    reopen_reason: null,
    reopen_count: 0,
    workflow_instance_id: null,
    correlation_id: 'corr-prb-5',
    created_by: 'ops_a',
    created_at: NOW,
    updated_at: NOW,
    resolved_at: null,
    closed_at: null,
    ...overrides,
  }
}

describe('ProblemWorkbench full workbench flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({ items: [], source: 'live' } as never)
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({ items: [], source: 'live' } as never)
    vi.spyOn(itsmPortalApi, 'listImprovementActions').mockResolvedValue({ items: [], total: 0 })
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('reports 403 forbidden, load errors and invalid deep links honestly', async () => {
    vi.spyOn(itsmPortalApi, 'listProblems').mockRejectedValueOnce(new ApiError('无权限', 403))
    const { wrapper } = await mountWithAuth(ProblemWorkbench)
    expect(wrapper.get('[data-testid="pb-forbidden"]').text()).toContain('403')

    vi.spyOn(itsmPortalApi, 'listProblems').mockRejectedValueOnce(new ApiError('问题服务不可用', 500))
    await wrapper.get('[data-testid="pb-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="pb-load-error"]').text()).toContain('500')

    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [], total: 0 })
    await wrapper.get('[data-testid="pb-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pb-empty"]').exists()).toBe(true)

    const bad = await mountWithAuth(ProblemWorkbench, { problem: 'abc' })
    expect(bad.wrapper.get('[data-testid="pb-detail-error"]').text()).toContain('深链参数 problem 非法')
  })

  it('creates a problem with incident digest link and handles server rejection', async () => {
    const created = makeProblem({ id: 7, problem_no: 'PRB-20261226-0007', status: 'new' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockResolvedValue(created)
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const createSpy = vi
      .spyOn(itsmPortalApi, 'createProblem')
      .mockRejectedValueOnce(new ApiError('标题重复', 409))
      .mockResolvedValueOnce(created)
    const linkSpy = vi.spyOn(itsmPortalApi, 'linkProblemIncident').mockResolvedValue({} as never)
    const { wrapper } = await mountWithAuth(ProblemWorkbench)

    await wrapper.get('[data-testid="pb-new-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-create-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写问题标题')
    setBodyField('pb-create-title', '支付连接池耗尽')
    setBodyField('pb-create-inc-ref', 'MIR-20261226-AAAA')
    clickBody('pb-create-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('pb-create-submit')
    await flushPromises()
    expect(createSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ title: '支付连接池耗尽', severity: 'P2', owner: 'ops_a' }),
    )
    expect(linkSpy).toHaveBeenCalledWith(
      7,
      expect.objectContaining({
        incident_source: 'major_incident_report',
        incident_ref: 'MIR-20261226-AAAA',
        evidence_digest: expect.stringMatching(/^sha256:[0-9a-f]{64}$/),
      }),
    )
    expect(wrapper.get('[data-testid="pb-action-msg"]').text()).toContain('PRB-20261226-0007')
    expect(wrapper.get('[data-testid="pb-detail-card"]').attributes('data-problem-id')).toBe('7')
  })

  it('opens create modal prefilled from incidentRef deep link for writers only', async () => {
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [makeProblem()], total: 1 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockResolvedValue(makeProblem())
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(ProblemWorkbench, {
      incidentRef: 'MIR-20261226-BBBB',
      fromIncident: '44',
    })
    await flushPromises()
    const refInput = document.body.querySelector('[data-testid="pb-create-inc-ref"]') as HTMLInputElement
    expect(refInput).toBeTruthy()
    expect(refInput.value).toBe('MIR-20261226-BBBB')
    expect(wrapper.find('[data-testid="pb-detail-card"]').exists()).toBe(true)
  })

  it('validates transition prerequisites and surfaces 409 conflicts with server resync', async () => {
    let current = makeProblem({ status: 'assessing' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockImplementation(async () => ({ items: [current], total: 1 }))
    vi.spyOn(itsmPortalApi, 'getProblem').mockImplementation(async () => current)
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const transSpy = vi
      .spyOn(itsmPortalApi, 'transitionProblem')
      .mockRejectedValueOnce(new ApiError('必须按相邻状态流转', 409))
      .mockImplementationOnce(async (_id, payload) => {
        current = makeProblem({ ...current, status: payload.status, root_cause: payload.root_cause || '' })
        return current
      })
    const { wrapper, confirmSpy } = await mountWithAuth(ProblemWorkbench)

    // assessing -> root_cause_known requires root cause
    await wrapper.get('[data-testid="pb-transition-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-trans-submit')
    await flushPromises()
    expect(bodyText()).toContain('必须填写根因')
    expect(transSpy).not.toHaveBeenCalled()

    setBodyField('pb-trans-rootcause', '连接池上限过低')
    confirmSpy.mockResolvedValueOnce(false)
    clickBody('pb-trans-submit')
    await flushPromises()
    expect(transSpy).not.toHaveBeenCalled()

    clickBody('pb-trans-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    expect(wrapper.find('[data-testid="pb-detail-card"]').exists()).toBe(true)

    clickBody('pb-trans-submit')
    await flushPromises()
    expect(transSpy).toHaveBeenLastCalledWith(5, expect.objectContaining({ status: 'root_cause_known' }))
    expect(wrapper.get('[data-testid="pb-action-msg"]').text()).toContain('root_cause_known')
  })

  it('validates resolved transition resolution summary and reopen failures', async () => {
    const current = makeProblem({ status: 'change_in_progress', root_cause: '已知根因' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockImplementation(async () => ({ items: [current], total: 1 }))
    vi.spyOn(itsmPortalApi, 'getProblem').mockImplementation(async () => current)
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const resolved = makeProblem({ status: 'resolved', resolution_summary: '扩容后稳定' })
    const transSpy = vi.spyOn(itsmPortalApi, 'transitionProblem').mockResolvedValue(resolved)
    const reopenSpy = vi
      .spyOn(itsmPortalApi, 'reopenProblem')
      .mockRejectedValueOnce(new ApiError('只有已解决/已关闭的问题可重开', 409))
    const { wrapper, confirmSpy } = await mountWithAuth(ProblemWorkbench)

    await wrapper.get('[data-testid="pb-transition-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-trans-submit')
    await flushPromises()
    expect(bodyText()).toContain('必须填写解决/复盘摘要')
    expect(transSpy).not.toHaveBeenCalled()

    setBodyField('pb-trans-resolution', '扩容后稳定')
    clickBody('pb-trans-submit')
    await flushPromises()
    expect(transSpy).toHaveBeenCalledWith(5, expect.objectContaining({ status: 'resolved' }))
    expect(wrapper.find('[data-testid="pb-detail-card"]').exists()).toBe(true)

    await wrapper.get('[data-testid="pb-reopen-btn"]').trigger('click')
    await flushPromises()
    setBodyField('pb-reopen-input', '再次发生')
    confirmSpy.mockResolvedValueOnce(false)
    clickBody('pb-reopen-submit')
    await flushPromises()
    expect(reopenSpy).not.toHaveBeenCalled()
    clickBody('pb-reopen-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
  })

  it('validates incident linking digest and change reference payloads', async () => {
    const base = makeProblem({ status: 'root_cause_known' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [base], total: 1 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockResolvedValue(base)
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const linkSpy = vi
      .spyOn(itsmPortalApi, 'linkProblemIncident')
      .mockRejectedValueOnce(new ApiError('evidence_digest 已存在', 409))
      .mockResolvedValueOnce({} as never)
    const refSpy = vi
      .spyOn(itsmPortalApi, 'setProblemChangeReference')
      .mockRejectedValueOnce(new ApiError('change_ref 无效', 422))
      .mockResolvedValueOnce(base)
    const { wrapper } = await mountWithAuth(ProblemWorkbench)

    await wrapper.get('[data-testid="pb-link-inc-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-link-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写或选择事件引用')
    setBodyField('pb-link-source', 'external')
    setBodyField('pb-link-ref', 'EXT-2026-01')
    setBodyField('pb-link-digest', 'not-a-digest')
    clickBody('pb-link-submit')
    await flushPromises()
    expect(bodyText()).toContain('64 位十六进制')
    setBodyField('pb-link-digest', `sha256:${'a'.repeat(64)}`)
    clickBody('pb-link-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('pb-link-submit')
    await flushPromises()
    expect(linkSpy).toHaveBeenLastCalledWith(5, {
      incident_source: 'external',
      incident_ref: 'EXT-2026-01',
      evidence_digest: `sha256:${'a'.repeat(64)}`,
    })

    // change reference: empty payload blocked, execution_ref auto digest, 422 surfaced
    await wrapper.get('[data-testid="pb-change-ref-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-changeref-submit')
    await flushPromises()
    expect(bodyText()).toContain('至少提供')
    setBodyField('pb-execref-input', 'RUN-2026-01')
    clickBody('pb-changeref-submit')
    await flushPromises()
    expect(refSpy).toHaveBeenCalledWith(5, {
      execution_ref: 'RUN-2026-01',
      evidence_digest: expect.stringMatching(/^sha256:[0-9a-f]{64}$/),
    })
    expect(bodyText()).toContain('422')
    clickBody('pb-changeref-submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="pb-action-msg"]').text()).toContain('变更/执行引用已由服务端保存')
  })

  it('creates and advances improvement actions and known error drafts', async () => {
    const base = makeProblem({ status: 'root_cause_known', root_cause: '配置缺陷', workaround: '重启网关' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [base], total: 1 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockResolvedValue(base)
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const impOpen = {
      id: 61,
      action_no: 'IMP-20261226-0061',
      title: '补强连接池监控',
      description: '',
      source_type: 'problem',
      source_ref: base.problem_no,
      problem_id: 5,
      owner: 'ops_a',
      priority: 'medium',
      status: 'open',
      created_by: 'ops_a',
      created_at: NOW,
      updated_at: NOW,
    }
    vi.spyOn(itsmPortalApi, 'listImprovementActions')
      .mockResolvedValueOnce({ items: [], total: 0 })
      .mockResolvedValue({ items: [impOpen], total: 1 } as never)
    const createImpSpy = vi
      .spyOn(itsmPortalApi, 'createImprovementAction')
      .mockRejectedValueOnce(new ApiError('来源引用无效', 422))
      .mockResolvedValueOnce(impOpen as never)
    const patchImpSpy = vi
      .spyOn(itsmPortalApi, 'patchImprovementAction')
      .mockRejectedValueOnce(new ApiError('状态不可回退', 409))
      .mockResolvedValueOnce({ ...impOpen, status: 'in_progress' } as never)
      .mockResolvedValueOnce({ ...impOpen, status: 'completed' } as never)
    const keSpy = vi
      .spyOn(itsmPortalApi, 'createKnownError')
      .mockRejectedValueOnce(new ApiError('标题重复', 409))
      .mockResolvedValueOnce({ known_error_no: 'KE-20261226-0010' } as never)
    const { wrapper, confirmSpy } = await mountWithAuth(ProblemWorkbench)

    await wrapper.get('[data-testid="pb-new-imp-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-imp-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写改进项标题')
    setBodyField('pb-imp-title', '补强连接池监控')
    clickBody('pb-imp-submit')
    await flushPromises()
    expect(bodyText()).toContain('422')
    clickBody('pb-imp-submit')
    await flushPromises()
    expect(createImpSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ title: '补强连接池监控', source_type: 'problem', problem_id: 5 }),
    )
    expect(wrapper.get('[data-testid="pb-improvement-table"]').text()).toContain('IMP-20261226-0061')

    // advance open -> in_progress: 409 surfaced then success
    await wrapper.get('[data-testid="pb-imp-advance-61"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="pb-action-error"]').text()).toContain('409')
    await wrapper.get('[data-testid="pb-imp-advance-61"]').trigger('click')
    await flushPromises()
    expect(patchImpSpy).toHaveBeenLastCalledWith(61, { status: 'in_progress' })

    // known error draft requires confirmation; 409 surfaced then success
    confirmSpy.mockResolvedValueOnce(false)
    await wrapper.get('[data-testid="pb-make-ke-btn"]').trigger('click')
    await flushPromises()
    expect(keSpy).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="pb-make-ke-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="pb-action-error"]').text()).toContain('409')
    await wrapper.get('[data-testid="pb-make-ke-btn"]').trigger('click')
    await flushPromises()
    expect(keSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ title: base.title, problem_id: 5, root_cause: '配置缺陷', workaround: '重启网关' }),
    )
    expect(wrapper.get('[data-testid="pb-action-msg"]').text()).toContain('KE-20261226-0010')

    await wrapper.get('[data-testid="pb-go-knowledge-btn"]').trigger('click')
    await flushPromises()
  })

  it('viewer role hides write actions and surfaces 403 detail errors', async () => {
    const base = makeProblem({ status: 'assessing' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [base], total: 1 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockResolvedValue(base)
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(ProblemWorkbench, {}, 'viewer')
    expect(wrapper.find('[data-testid="pb-new-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pb-transition-btn"]').exists()).toBe(false)

    vi.spyOn(itsmPortalApi, 'getProblem').mockRejectedValueOnce(new ApiError('无权查看', 403))
    await wrapper.get('[data-testid="pb-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="pb-detail-error"]').text()).toContain('403')
  })
})

function makeDetail(overrides: Partial<WorkflowInstanceDetail> = {}): WorkflowInstanceDetail {
  return {
    id: 11,
    instance_no: 'WF-20261226-001',
    definition_id: 1,
    definition_key: 'itsm_knowledge_review',
    definition_version: 1,
    business_type: 'knowledge_publish',
    business_id: '7',
    title: '生产事件复盘文章审核',
    status: 'running',
    outcome: 'pending',
    current_stage: 'review',
    context: {},
    correlation_id: 'corr-wf-11',
    idempotency_key: 'idem-11',
    created_by: 'alice',
    created_at: NOW,
    updated_at: NOW,
    completed_at: null,
    stages: [
      {
        id: 101,
        instance_id: 11,
        stage_key: 'review',
        name: '负责人审核',
        position: 1,
        approval_mode: 'all',
        required_roles: ['operator'],
        status: 'active',
        required_count: 1,
        decided_count: 0,
        due_at: '2026-12-26T05:00:00Z',
        escalated_at: '2026-12-26T04:30:00Z',
        escalation_target: 'ops_lead',
        completed_at: null,
        created_at: NOW,
        updated_at: NOW,
      },
      {
        id: 102,
        instance_id: 11,
        stage_key: 'cab',
        name: 'CAB 复核',
        position: 2,
        approval_mode: 'any',
        required_roles: [],
        status: 'pending',
        required_count: 1,
        decided_count: 0,
        due_at: null,
        escalated_at: null,
        escalation_target: null,
        completed_at: null,
        created_at: NOW,
        updated_at: NOW,
      },
    ],
    decisions: [
      {
        id: 900,
        instance_id: 11,
        stage_id: 101,
        reviewer: 'bob',
        acted_as: 'carol',
        decision: 'approve',
        comment: '',
        evidence: {},
        correlation_id: 'corr-dec',
        created_at: '2026-12-26T04:10:00Z',
      },
    ],
    events: [
      {
        id: 501,
        instance_id: 11,
        stage_id: null,
        event_type: 'workflow.instance.started',
        payload: { actor: 'alice', note: 'token=secretvalue123' },
        correlation_id: 'corr-wf-11',
        created_at: '2026-12-26T04:00:00Z',
      },
    ],
    ...overrides,
  }
}

describe('WorkflowCenterPanel workbench flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('renders 403 forbidden and load errors', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockRejectedValueOnce(new ApiError('无权限', 403))
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(WorkflowCenterPanel)
    expect(wrapper.get('[data-testid="wf-forbidden"]').text()).toContain('403')

    vi.spyOn(workflowCenterApi, 'listDefinitions').mockRejectedValueOnce(new ApiError('工作流引擎不可用', 500))
    await wrapper.get('[data-testid="wf-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="wf-load-error"]').text()).toContain('500')
  })

  it('filters instances, renders acted_as timeline and syncs route instance watch', async () => {
    const running = makeDetail()
    const approved = makeDetail({ id: 12, instance_no: 'WF-20261226-002', status: 'approved', outcome: 'approved' })
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [running, approved], total: 2 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    const getSpy = vi
      .spyOn(workflowCenterApi, 'getInstance')
      .mockImplementation(async (id) => (id === 12 ? approved : running))
    const { wrapper, router } = await mountWithAuth(WorkflowCenterPanel)
    expect(wrapper.get('[data-testid="wf-timeline"]').text()).toContain('代理 carol')
    expect(wrapper.get('[data-testid="wf-stage-review"]').text()).toContain('已升级至 ops_lead')
    expect(wrapper.get('[data-testid="wf-stage-cab"]').text()).toContain('或签 (any)')

    await wrapper.get('[data-testid="wf-status-filter"]').setValue('approved')
    expect(wrapper.get('[data-testid="wf-instance-table"]').text()).toContain('WF-20261226-002')
    expect(wrapper.get('[data-testid="wf-instance-table"]').text()).not.toContain('WF-20261226-001')

    await router.push('/?instance=12')
    await flushPromises()
    expect(getSpy).toHaveBeenCalledWith(12)
    expect(wrapper.get('[data-testid="wf-detail-status"]').text()).toContain('已通过')
  })

  it('renders fail-closed notices for cancelled, rejected and unknown outcomes', async () => {
    const cases: Array<[Partial<WorkflowInstanceDetail>, string]> = [
      [{ status: 'cancelled' }, '流程实例已取消'],
      [{ status: 'rejected' }, '流程已被驳回'],
      [{ status: 'running', outcome: 'unknown' }, 'outcome=unknown'],
    ]
    for (const [override, expected] of cases) {
      vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
      vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [makeDetail(override)], total: 1 })
      vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
      vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(makeDetail(override))
      const { wrapper } = await mountWithAuth(WorkflowCenterPanel)
      expect(wrapper.get('[data-testid="wf-timeout-notice"]').text()).toContain(expected)
      wrapper.unmount()
      wrappers.pop()
    }
  })

  it('validates decision stage and submits approve/reject with server errors', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [makeDetail()], total: 1 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(makeDetail())
    const decideSpy = vi
      .spyOn(workflowCenterApi, 'decide')
      .mockRejectedValueOnce(new ApiError('重复决策', 409))
      .mockResolvedValueOnce({
        item: { id: 901 },
        instance: makeDetail({ status: 'rejected', outcome: 'rejected', current_stage: null }),
      } as never)
    const { wrapper, confirmSpy } = await mountWithAuth(WorkflowCenterPanel)

    await wrapper.get('[data-testid="wf-stage-select"]').setValue('')
    await wrapper.get('[data-testid="wf-approve-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="wf-action-error"]').text()).toContain('请选择当前处于 active')

    await wrapper.get('[data-testid="wf-stage-select"]').setValue('review')
    await wrapper.get('[data-testid="wf-comment-input"]').setValue('同意发布')
    confirmSpy.mockResolvedValueOnce(false)
    await wrapper.get('[data-testid="wf-approve-btn"]').trigger('click')
    await flushPromises()
    expect(decideSpy).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="wf-approve-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="wf-action-error"]').text()).toContain('409')
    expect(wrapper.get('[data-testid="wf-detail-status"]').text()).toContain('运行中')

    await wrapper.get('[data-testid="wf-reject-btn"]').trigger('click')
    await flushPromises()
    expect(decideSpy).toHaveBeenLastCalledWith(11, 'review', {
      decision: 'reject',
      comment: '同意发布',
      evidence: {},
    })
    expect(wrapper.get('[data-testid="wf-action-msg"]').text()).toContain('驳回决策')
    expect(wrapper.get('[data-testid="wf-detail-status"]').text()).toContain('已驳回')
  })

  it('starts instances with client validation and surfaces server errors', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({
      items: [
        {
          id: 1,
          key: 'itsm_knowledge_review',
          version: 1,
          name: '知识审核',
          description: '',
          stages: [],
          status: 'active',
          created_by: 'admin',
          created_at: NOW,
        },
      ],
      total: 1,
    })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    const created = makeDetail({ id: 21, instance_no: 'WF-20261226-021' })
    const startSpy = vi
      .spyOn(workflowCenterApi, 'startInstance')
      .mockRejectedValueOnce(new ApiError('定义不存在', 409))
      .mockResolvedValueOnce(created)
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(created)
    const { wrapper } = await mountWithAuth(WorkflowCenterPanel)

    await wrapper.get('[data-testid="wf-open-start-btn"]').trigger('click')
    await flushPromises()
    clickBody('wf-start-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写流程定义、业务类型与业务 ID')

    setBodyField('wf-start-biz-id', '7')
    setBodyField('wf-start-context', '{bad json')
    clickBody('wf-start-submit')
    await flushPromises()
    expect(bodyText()).toContain('context 不是合法 JSON')
    setBodyField('wf-start-context', '[1,2]')
    clickBody('wf-start-submit')
    await flushPromises()
    expect(bodyText()).toContain('context 必须是 JSON 对象')
    setBodyField('wf-start-context', '{"note":"ok"}')
    setBodyField('wf-start-title', '手动发起审核')
    clickBody('wf-start-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('wf-start-submit')
    await flushPromises()
    expect(startSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({
        definition_key: 'itsm_knowledge_review',
        business_type: 'manual_request',
        business_id: '7',
        title: '手动发起审核',
        context: { note: 'ok' },
      }),
    )
    expect(wrapper.get('[data-testid="wf-action-msg"]').text()).toContain('WF-20261226-021')
  })

  it('registers delegations for global and instance scopes with validation', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [makeDetail()], total: 1 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(makeDetail())
    const createDelSpy = vi
      .spyOn(workflowCenterApi, 'createDelegation')
      .mockRejectedValueOnce(new ApiError('时间窗口无效', 422))
      .mockResolvedValueOnce({ id: 5, delegate: 'carol' } as never)
    const instanceDelSpy = vi.spyOn(workflowCenterApi, 'delegate').mockResolvedValue({ id: 6 } as never)
    const { wrapper } = await mountWithAuth(WorkflowCenterPanel)

    await wrapper.get('[data-testid="wf-open-delegate-btn"]').trigger('click')
    await flushPromises()
    clickBody('wf-delegate-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写受托人与完整的起止时间')
    setBodyField('wf-delegate-user', 'carol')
    setBodyField('wf-delegate-start', '2026-12-27T09:00')
    setBodyField('wf-delegate-end', '2026-12-26T09:00')
    clickBody('wf-delegate-submit')
    await flushPromises()
    expect(bodyText()).toContain('结束时间必须晚于开始时间')
    setBodyField('wf-delegate-end', '2026-12-28T09:00')
    setBodyField('wf-delegate-reason', '休假')
    clickBody('wf-delegate-submit')
    await flushPromises()
    expect(bodyText()).toContain('422')
    clickBody('wf-delegate-submit')
    await flushPromises()
    expect(createDelSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ delegate: 'carol', reason: '休假', starts_at: expect.any(String) }),
    )
    expect(wrapper.get('[data-testid="wf-action-msg"]').text()).toContain('委托已由服务器登记')

    // instance-scoped delegate
    await wrapper.get('[data-testid="wf-instance-delegate-btn"]').trigger('click')
    await flushPromises()
    setBodyField('wf-delegate-user', 'dave')
    setBodyField('wf-delegate-start', '2026-12-27T09:00')
    setBodyField('wf-delegate-end', '2026-12-28T09:00')
    clickBody('wf-delegate-submit')
    await flushPromises()
    expect(instanceDelSpy).toHaveBeenCalledWith(11, expect.objectContaining({ delegate: 'dave' }))
  })

  it('registers workflow definition versions with stage validation', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    const regSpy = vi
      .spyOn(workflowCenterApi, 'registerDefinition')
      .mockRejectedValueOnce(new ApiError('版本已存在', 409))
      .mockResolvedValueOnce({ id: 9, key: 'itsm_knowledge_review', version: 2 } as never)
    const { wrapper } = await mountWithAuth(WorkflowCenterPanel, {}, 'admin')

    await wrapper.get('[data-testid="wf-open-register-btn"]').trigger('click')
    await flushPromises()
    clickBody('wf-reg-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写合法的 key、名称与正整数版本号')

    setBodyField('wf-reg-key', 'itsm_knowledge_review')
    setBodyField('wf-reg-version', '2')
    setBodyField('wf-reg-name', '知识审核 v2')
    const stageInputs = () => Array.from(document.body.querySelectorAll('.wf-reg-stage input')) as HTMLInputElement[]
    expect(stageInputs().length).toBe(4)
    stageInputs()[0].value = ''
    stageInputs()[0].dispatchEvent(new Event('input', { bubbles: true }))
    clickBody('wf-reg-submit')
    await flushPromises()
    expect(bodyText()).toContain('每个节点必须填写 stage_key、名称与 required_roles')

    stageInputs()[0].value = 'review'
    stageInputs()[0].dispatchEvent(new Event('input', { bubbles: true }))
    stageInputs()[2].value = 'viewer'
    stageInputs()[2].dispatchEvent(new Event('input', { bubbles: true }))
    clickBody('wf-reg-submit')
    await flushPromises()
    expect(bodyText()).toContain('节点角色仅限 operator / admin / sys_admin')

    stageInputs()[2].value = 'operator, admin'
    stageInputs()[2].dispatchEvent(new Event('input', { bubbles: true }))
    stageInputs()[3].value = '0'
    stageInputs()[3].dispatchEvent(new Event('input', { bubbles: true }))
    clickBody('wf-reg-submit')
    await flushPromises()
    expect(bodyText()).toContain('due_minutes 必须是正整数分钟')

    // add a second stage, then remove it, then submit valid definition
    const addBtn = Array.from(document.body.querySelectorAll('button')).find((b) => b.textContent?.includes('增加节点'))
    expect(addBtn).toBeTruthy()
    addBtn!.click()
    await flushPromises()
    expect(stageInputs().length).toBe(8)
    const removeBtns = Array.from(document.body.querySelectorAll('button')).filter((b) =>
      b.textContent?.includes('移除节点'),
    )
    removeBtns[1].click()
    await flushPromises()
    expect(stageInputs().length).toBe(4)

    stageInputs()[3].value = '30'
    stageInputs()[3].dispatchEvent(new Event('input', { bubbles: true }))
    clickBody('wf-reg-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('wf-reg-submit')
    await flushPromises()
    expect(regSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({
        key: 'itsm_knowledge_review',
        version: 2,
        name: '知识审核 v2',
        stages: [
          {
            stage_key: 'review',
            name: '初审',
            approval_mode: 'all',
            required_roles: ['operator', 'admin'],
            due_minutes: 30,
          },
        ],
      }),
    )
    expect(wrapper.get('[data-testid="wf-action-msg"]').text()).toContain('已注册')
  })
})

const PREF: NotificationPreferenceRecord = {
  id: 3,
  username: 'admin',
  timezone: 'UTC',
  dnd_enabled: false,
  dnd_start: null,
  dnd_end: null,
  digest_enabled: false,
  digest_frequency: 'daily',
  digest_hour: 9,
  digest_minute: 0,
  created_at: NOW,
  updated_at: NOW,
}
const subRow = {
  id: 9,
  username: 'admin',
  event_type: 'incident.*',
  min_severity: 'warning',
  channels: ['inbox', 'email'],
  delivery_mode: 'digest',
  enabled: true,
  created_by: 'admin',
  created_at: NOW,
  updated_at: NOW,
}
const oncallRow = {
  id: 4,
  principal_username: 'ops_a',
  agent_username: 'ops_b',
  starts_at: NOW,
  ends_at: '2026-12-27T04:00:00Z',
  enabled: true,
  created_by: 'admin',
  created_at: NOW,
  updated_at: NOW,
}
const deliveryRow = {
  id: 77,
  alert_event_id: null,
  source_outbox_id: null,
  event_type: 'incident.p1',
  severity: 'critical',
  recipient: 'ops_b',
  principal_username: 'ops_a',
  on_call_routed: true,
  channel: 'inbox',
  title: '故障告警',
  message: '数据库口令 password=supersecret99 失败',
  status: 'delivered',
  delivery_mode: 'immediate',
  dedupe_key: 'k1',
  correlation_id: 'c1',
  attempts: 1,
  max_attempts: 3,
  next_attempt_at: null,
  last_error: 'Authorization: Bearer abcdef123456',
  digest_id: null,
  created_at: NOW,
  updated_at: NOW,
  delivered_at: NOW,
}
const digestRow = {
  id: 5,
  username: 'admin',
  window_start: NOW,
  window_end: '2026-12-26T05:00:00Z',
  scheduled_for: NOW,
  status: 'sent',
  item_count: 3,
  attempts: 1,
  max_attempts: 3,
  last_error: 'token=digestsecret',
  correlation_id: 'c2',
  dedupe_key: 'dk',
  created_at: NOW,
  updated_at: NOW,
  sent_at: NOW,
}

describe('NotificationCenterPanel admin flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(notificationCenterApi, 'getPreferences').mockResolvedValue(PREF)
    vi.spyOn(notificationCenterApi, 'listSubscriptions').mockResolvedValue({ items: [subRow], total: 1 } as never)
    vi.spyOn(notificationCenterApi, 'listOncall').mockResolvedValue({ items: [oncallRow], total: 1 } as never)
    vi.spyOn(notificationCenterApi, 'listDeliveries').mockResolvedValue({ items: [deliveryRow], total: 1 } as never)
    vi.spyOn(notificationCenterApi, 'listDigests').mockResolvedValue({ items: [digestRow], total: 1 } as never)
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('reports load and preference save failures', async () => {
    vi.spyOn(notificationCenterApi, 'getPreferences').mockRejectedValueOnce(new ApiError('通知服务不可用', 503))
    const { wrapper } = await mountWithAuth(NotificationCenterPanel, {}, 'admin')
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('503')

    vi.spyOn(notificationCenterApi, 'updatePreferences').mockRejectedValueOnce(new ApiError('时区非法', 422))
    await wrapper.get('[data-testid="nc-refresh-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="nc-save-prefs-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('422')
  })

  it('validates subscriptions, toggles and deletes with confirmation', async () => {
    const { wrapper, confirmSpy } = await mountWithAuth(NotificationCenterPanel, {}, 'admin')
    await wrapper.get('[data-testid="nc-tab-subs"]').trigger('click')
    expect(wrapper.get('[data-testid="nc-sub-table"]').text()).toContain('摘要合并')

    await wrapper.get('[data-testid="nc-new-sub-btn"]').trigger('click')
    await flushPromises()
    setBodyField('nc-sub-event', '')
    clickBody('nc-sub-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写事件类型')

    setBodyField('nc-sub-event', 'problem.created')
    const inbox = document.body.querySelector('[data-testid="nc-sub-channel-inbox"]') as HTMLInputElement
    inbox.checked = false
    inbox.dispatchEvent(new Event('change', { bubbles: true }))
    clickBody('nc-sub-submit')
    await flushPromises()
    expect(bodyText()).toContain('至少选择一个通知渠道')

    const createSubSpy = vi
      .spyOn(notificationCenterApi, 'createSubscription')
      .mockRejectedValueOnce(new ApiError('订阅已存在', 409))
      .mockResolvedValueOnce(subRow as never)
    const email = document.body.querySelector('[data-testid="nc-sub-channel-email"]') as HTMLInputElement
    email.checked = true
    email.dispatchEvent(new Event('change', { bubbles: true }))
    clickBody('nc-sub-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('nc-sub-submit')
    await flushPromises()
    expect(createSubSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ event_type: 'problem.created', channels: ['email'] }),
    )
    expect(wrapper.get('[data-testid="nc-action-msg"]').text()).toContain('订阅已创建')

    const toggleSpy = vi
      .spyOn(notificationCenterApi, 'updateSubscription')
      .mockRejectedValueOnce(new ApiError('订阅不可停用', 409))
      .mockResolvedValueOnce({ ...subRow, enabled: false } as never)
    await wrapper.get('[data-testid="nc-toggle-sub-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('409')
    await wrapper.get('[data-testid="nc-toggle-sub-9"]').trigger('click')
    await flushPromises()
    expect(toggleSpy).toHaveBeenLastCalledWith(9, { enabled: false })

    const delSpy = vi
      .spyOn(notificationCenterApi, 'deleteSubscription')
      .mockRejectedValueOnce(new ApiError('订阅被策略锁定', 409))
      .mockResolvedValueOnce({ deleted: true, id: 9 } as never)
    confirmSpy.mockResolvedValueOnce(false)
    await wrapper.get('[data-testid="nc-del-sub-9"]').trigger('click')
    await flushPromises()
    expect(delSpy).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="nc-del-sub-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('409')
    await wrapper.get('[data-testid="nc-del-sub-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-action-msg"]').text()).toContain('已删除')
  })

  it('validates oncall windows and toggles/removes oncall rows', async () => {
    const { wrapper, confirmSpy } = await mountWithAuth(NotificationCenterPanel, {}, 'admin')
    await wrapper.get('[data-testid="nc-tab-oncall"]').trigger('click')
    expect(wrapper.get('[data-testid="nc-oncall-table"]').text()).toContain('ops_b')

    await wrapper.get('[data-testid="nc-new-oncall-btn"]').trigger('click')
    await flushPromises()
    clickBody('nc-oncall-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写被代理人')
    setBodyField('nc-oncall-principal', 'ops_a')
    setBodyField('nc-oncall-agent', 'ops_c')
    setBodyField('nc-oncall-start', '2026-12-27T09:00')
    setBodyField('nc-oncall-end', '2026-12-26T09:00')
    clickBody('nc-oncall-submit')
    await flushPromises()
    expect(bodyText()).toContain('结束时间必须晚于开始时间')

    const createOncallSpy = vi
      .spyOn(notificationCenterApi, 'createOncall')
      .mockRejectedValueOnce(new ApiError('代理已存在', 409))
      .mockResolvedValueOnce(oncallRow as never)
    setBodyField('nc-oncall-end', '2026-12-28T09:00')
    clickBody('nc-oncall-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('nc-oncall-submit')
    await flushPromises()
    expect(createOncallSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ principal_username: 'ops_a', agent_username: 'ops_c', enabled: true }),
    )
    expect(wrapper.get('[data-testid="nc-action-msg"]').text()).toContain('值班代理已登记')

    const toggleOncallSpy = vi
      .spyOn(notificationCenterApi, 'updateOncall')
      .mockRejectedValueOnce(new ApiError('更新失败', 500))
      .mockResolvedValueOnce(oncallRow as never)
    const oncallButtons = wrapper.findAll('[data-testid="nc-oncall-table"] button')
    const toggleBtn = oncallButtons.find((b) => b.text() === '停用')
    expect(toggleBtn).toBeTruthy()
    await toggleBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('500')
    await toggleBtn!.trigger('click')
    await flushPromises()
    expect(toggleOncallSpy).toHaveBeenLastCalledWith(4, { enabled: false })

    const delOncallSpy = vi
      .spyOn(notificationCenterApi, 'deleteOncall')
      .mockRejectedValueOnce(new ApiError('删除失败', 500))
      .mockResolvedValueOnce({ deleted: true, id: 4 } as never)
    const removeBtn = wrapper.findAll('[data-testid="nc-oncall-table"] button').find((b) => b.text() === '移除')
    expect(removeBtn).toBeTruthy()
    confirmSpy.mockResolvedValueOnce(false)
    await removeBtn!.trigger('click')
    await flushPromises()
    expect(delOncallSpy).not.toHaveBeenCalled()
    await removeBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('500')
    await removeBtn!.trigger('click')
    await flushPromises()
    expect(delOncallSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="nc-oncall-table"]').text()).toContain('暂无值班代理')
  })

  it('shows delivery attempts, digests and runs digest cycle with error handling', async () => {
    const { wrapper } = await mountWithAuth(NotificationCenterPanel, {}, 'admin')
    await wrapper.get('[data-testid="nc-tab-deliveries"]').trigger('click')
    expect(wrapper.get('[data-testid="nc-delivery-row-77"]').text()).toContain('值班代理自 ops_a')
    expect(wrapper.get('[data-testid="nc-digest-table"]').text()).toContain('sent')
    expect(wrapper.get('[data-testid="nc-digest-table"]').text()).not.toContain('digestsecret')

    const attemptsSpy = vi
      .spyOn(notificationCenterApi, 'listDeliveryAttempts')
      .mockRejectedValueOnce(new ApiError('尝试记录不可用', 503))
      .mockResolvedValueOnce({
        items: [
          {
            id: 1,
            delivery_id: 77,
            attempt_no: 1,
            channel: 'email',
            status: 'failed',
            error: 'password=leakme',
            correlation_id: 'c1',
            attempted_at: NOW,
          },
        ],
        total: 1,
      } as never)
    await wrapper.get('[data-testid="nc-attempts-btn-77"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-attempts-panel"]').text()).toContain('503')
    await wrapper.get('[data-testid="nc-attempts-btn-77"]').trigger('click')
    await flushPromises()
    expect(attemptsSpy).toHaveBeenLastCalledWith(77)
    expect(wrapper.get('[data-testid="nc-attempts-panel"]').text()).toContain('email')
    expect(wrapper.get('[data-testid="nc-attempts-panel"]').text()).not.toContain('leakme')

    const runSpy = vi
      .spyOn(notificationCenterApi, 'runDigests')
      .mockRejectedValueOnce(new ApiError('运行时不可用', 503))
      .mockResolvedValueOnce({
        digests_generated: 2,
        digests_sent: 1,
        deliveries_attempted: 4,
        deliveries_failed: 1,
      } as never)
    await wrapper.get('[data-testid="nc-run-digests-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="nc-error"]').text()).toContain('503')
    await wrapper.get('[data-testid="nc-run-digests-btn"]').trigger('click')
    await flushPromises()
    expect(runSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="nc-action-msg"]').text()).toContain('生成摘要 2')
    expect(wrapper.get('[data-testid="nc-action-msg"]').text()).toContain('投递失败 1')
  })
})
