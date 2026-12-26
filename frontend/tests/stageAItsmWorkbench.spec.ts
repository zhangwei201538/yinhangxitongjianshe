// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import ProblemWorkbench from '@/components/itsm/ProblemWorkbench.vue'
import KnowledgeWorkspace from '@/components/itsm/KnowledgeWorkspace.vue'
import SlaPanel from '@/components/itsm/SlaPanel.vue'
import MasterDataPanel from '@/components/itsm/MasterDataPanel.vue'
import IncidentPanel from '@/components/itsm/IncidentPanel.vue'
import ReleaseAuditSubsystemView from '@/views/subsystems/ReleaseAuditSubsystemView.vue'
import { itsmPortalApi, type KnowledgeArticleRecord, type ProblemRecord } from '@/api/itsmPortal'
import type { Role } from '@/api/types'
import { api, ApiError } from '@/api/client'
import * as bankApi from '@/api/bankPlatform'
import * as itsmApi from '@/api/itsm'
import { useAuthStore } from '@/stores/auth'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'

const NOW = '2026-12-26T04:00:00Z'
const wrappers: VueWrapper[] = []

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

async function mountWithAuth(component: unknown, query: Record<string, string> = {}, role: Role = 'operator') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username: role === 'viewer' ? 'viewer1' : 'ops_a',
    full_name: '运维员',
    role,
    email: 'ops@bank.internal',
    is_active: true,
    last_login_at: null,
  }
  const ui = useUiStore()
  vi.spyOn(ui, 'confirmDialog').mockResolvedValue(true)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  })
  await router.push({ path: '/', query })
  await router.isReady()
  const wrapper = mount(component as never, { global: { plugins: [pinia, router] } })
  wrappers.push(wrapper)
  await flushPromises()
  return { wrapper, router }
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

describe('A-79 ProblemWorkbench', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({
      items: [
        {
          id: 12,
          cr_number: 'CR-2026-012',
          title: '调整连接池上限',
          app_code: 'CBS',
          app_tier: 'A',
          change_level: 'standard',
          status: 'approved',
          impact_summary: '低',
          rollback_plan: '回滚参数',
          planned_window_start: '',
          planned_window_end: '',
          requester: 'ops_b',
          cab_approvers: [],
          dual_approval_required: false,
          required_approvals: 1,
          cab_approvals: [],
          created_at: NOW,
        },
      ],
      source: 'live',
    })
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({ items: [], source: 'live' })
    vi.spyOn(itsmPortalApi, 'listImprovementActions').mockResolvedValue({ items: [], total: 0 })
  })

  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('does not silently select first problem when deep-link ID does not exist', async () => {
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [makeProblem()], total: 1 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockRejectedValue(new ApiError('问题单不存在', 404))
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(ProblemWorkbench, { problem: '99999' })
    expect(wrapper.get('[data-testid="pb-detail-error"]').text()).toContain('404')
    expect(wrapper.find('[data-testid="pb-detail-card"]').exists()).toBe(false)
  })

  it('transitions adjacent state via server and reopens with mandatory reason + audit display', async () => {
    let current = makeProblem({ status: 'resolved', root_cause: '连接池上限过低' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockImplementation(async () => ({ items: [current], total: 1 }))
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const transSpy = vi.spyOn(itsmPortalApi, 'transitionProblem').mockImplementation(async (_id, payload) => {
      current = makeProblem({
        ...current,
        status: payload.status,
        root_cause: payload.root_cause || current.root_cause,
        resolution_summary: payload.resolution_summary || current.resolution_summary,
      })
      return current
    })
    const reopenSpy = vi.spyOn(itsmPortalApi, 'reopenProblem').mockImplementation(async (_id, reason) => {
      current = makeProblem({
        ...current,
        status: 'assessing',
        reopen_count: current.reopen_count + 1,
        reopen_reason: reason,
      })
      return current
    })
    vi.spyOn(itsmPortalApi, 'getProblem').mockImplementation(async () => current)

    const { wrapper } = await mountWithAuth(ProblemWorkbench)
    // resolved -> closed
    await wrapper.get('[data-testid="pb-transition-btn"]').trigger('click')
    await flushPromises()
    setBodyField('pb-trans-resolution', '调大上限后验证稳定')
    clickBody('pb-trans-submit')
    await flushPromises()
    expect(transSpy).toHaveBeenCalledWith(5, expect.objectContaining({ status: 'closed' }))

    // reopen flow: empty reason blocked locally
    await wrapper.get('[data-testid="pb-reopen-btn"]').trigger('click')
    await flushPromises()
    clickBody('pb-reopen-submit')
    await flushPromises()
    expect(reopenSpy).not.toHaveBeenCalled()

    setBodyField('pb-reopen-input', '高峰再次出现相同超时')
    clickBody('pb-reopen-submit')
    await flushPromises()
    expect(reopenSpy).toHaveBeenCalledWith(5, '高峰再次出现相同超时')
    expect(wrapper.get('[data-testid="pb-reopen-count"]').text()).toBe('1')
    expect(wrapper.get('[data-testid="pb-reopen-reason"]').text()).toContain('高峰再次出现相同超时')
  })

  it('links existing change reference and validates 409 conflicts without fake state', async () => {
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [makeProblem()], total: 1 })
    vi.spyOn(itsmPortalApi, 'getProblem').mockResolvedValue(makeProblem())
    vi.spyOn(itsmPortalApi, 'listProblemIncidents').mockResolvedValue({ items: [], total: 0 })
    const refSpy = vi
      .spyOn(itsmPortalApi, 'setProblemChangeReference')
      .mockRejectedValueOnce(new ApiError('change_ref 不对应已有 itsm_change_requests 记录', 422))
      .mockResolvedValueOnce(makeProblem({ change_ref: 'CR-2026-012' }))

    const { wrapper } = await mountWithAuth(ProblemWorkbench)
    await wrapper.get('[data-testid="pb-change-ref-btn"]').trigger('click')
    await flushPromises()
    setBodyField('pb-changeref-input', 'CR-NOT-EXIST')
    clickBody('pb-changeref-submit')
    await flushPromises()
    expect(document.body.textContent).toContain('422')
    expect(refSpy).toHaveBeenCalledTimes(1)

    setBodyField('pb-changeref-input', 'CR-2026-012')
    clickBody('pb-changeref-submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="pb-change-ref-value"]').text()).toBe('CR-2026-012')
  })
})

describe('A-79 KnowledgeWorkspace', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('submits review to real workflow adapter and fails closed when engine rejects; shows published read-only snapshot', async () => {
    const draftKb: KnowledgeArticleRecord = {
      id: 9,
      article_no: 'KB-20261226-0009',
      title: '支付超时应急手册',
      summary: '应急',
      content: '1. 检查连接池',
      category: 'ops',
      status: 'draft',
      workflow_instance_id: null,
      author: 'ops_a',
      reviewer: '',
      published_at: null,
      retired_at: null,
      retire_reason: null,
      created_at: NOW,
      updated_at: NOW,
    }
    vi.spyOn(itsmPortalApi, 'listKnownErrors').mockResolvedValue({ items: [], total: 0 })
    let kbStatus: 'draft' | 'in_review' | 'published' = 'draft'
    let attempts = 0
    const listSpy = vi.spyOn(itsmPortalApi, 'listKnowledge').mockImplementation(async () => ({
      items: [
        {
          ...draftKb,
          status: kbStatus,
          workflow_instance_id: kbStatus === 'draft' ? null : 33,
          reviewer: kbStatus === 'published' ? 'admin' : '',
          published_at: kbStatus === 'published' ? NOW : null,
        },
      ],
      total: 1,
    }))
    vi.spyOn(itsmPortalApi, 'submitKnowledgeReview').mockImplementation(async () => {
      attempts += 1
      if (attempts === 1) throw new ApiError('工作流定义 itsm_knowledge_review 不存在，已拒绝提交', 409)
      kbStatus = 'in_review'
      return { ...draftKb, status: 'in_review' }
    })

    const { wrapper } = await mountWithAuth(KnowledgeWorkspace)
    await wrapper.get('[data-testid="kw-tab-kb"]').trigger('click')
    await wrapper.get('[data-testid="kw-kb-submit-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="kw-action-error"]').text()).toContain('409')
    expect(wrapper.text()).toContain('草稿 (draft)')

    // retry succeeds -> in_review from server
    await wrapper.get('[data-testid="kw-kb-submit-9"]').trigger('click')
    await flushPromises()
    expect(listSpy).toHaveBeenCalled()
    expect(wrapper.text()).toContain('审核中 (in_review)')

    kbStatus = 'published'
    await wrapper.get('[data-testid="kw-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已发布 (published)')
    await wrapper.get('[data-testid="kw-kb-read-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="kw-published-readonly"]').text()).toContain('已发布只读快照')
  })
})

describe('A-79 SlaPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('renders honest unconfigured banner when no policy exists and uses server remaining seconds', async () => {
    vi.spyOn(itsmPortalApi, 'listSlaTrackers').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(SlaPanel)
    expect(wrapper.get('[data-testid="sla-unconfigured-banner"]').text()).toContain('未配置 SLA 策略')
    expect(wrapper.get('[data-testid="sla-start-btn"]').attributes('disabled')).toBeDefined()
  })

  it('pauses and evaluates tracker via server and renders returned remaining time', async () => {
    const trk = {
      id: 21,
      tracker_id: 21,
      policy_id: 3,
      policy_code: 'SLA-P2',
      calendar_id: 1,
      subject_type: 'problem',
      subject_id: 5,
      started_at: NOW,
      paused_at: null,
      pause_reason: null,
      paused: false,
      state: 'running',
      last_state: 'running',
      elapsed_seconds: 600,
      remaining_seconds: 7200,
      resolution_remaining_seconds: 7200,
      response_remaining_seconds: 1800,
      breached: false,
      resolution_breached: false,
      response_breached: false,
      escalation_level: 0,
      consumed_percent: 8,
      projected_due_at: NOW,
      evaluated_at: NOW,
      updated_at: NOW,
    }
    vi.spyOn(itsmPortalApi, 'listSlaTrackers').mockResolvedValue({ items: [trk], total: 1 })
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({
      items: [
        {
          id: 3,
          code: 'SLA-P2',
          name: 'P2 策略',
          description: '',
          service_id: null,
          severity: 'P2',
          response_minutes: 60,
          resolution_minutes: 120,
          calendar_id: 1,
          pause_statuses: ['paused'],
          escalation_rules: [],
          enabled: true,
          created_by: 'admin',
          created_at: NOW,
          updated_at: NOW,
        },
      ],
      total: 1,
    })
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [], total: 0 })
    const pauseSpy = vi.spyOn(itsmPortalApi, 'pauseSlaTracker').mockResolvedValue({
      ...trk,
      paused: true,
      pause_reason: '等待供应商反馈',
    })
    vi.spyOn(itsmPortalApi, 'evaluateSlaTracker').mockResolvedValue({ ...trk, remaining_seconds: 5400 })

    const { wrapper } = await mountWithAuth(SlaPanel)
    expect(wrapper.get('[data-testid="sla-remaining-21"]').text()).toBe('2h 0m')
    await wrapper.get('[data-testid="sla-pause-21"]').trigger('click')
    await flushPromises()
    clickBody('sla-pause-submit')
    await flushPromises()
    expect(pauseSpy).not.toHaveBeenCalled()
    setBodyField('sla-pause-input', '等待供应商反馈')
    clickBody('sla-pause-submit')
    await flushPromises()
    expect(pauseSpy).toHaveBeenCalledWith(21, '等待供应商反馈')
    expect(wrapper.text()).toContain('等待供应商反馈')

    await wrapper.get('[data-testid="sla-eval-21"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="sla-remaining-21"]').text()).toBe('1h 30m')
  })
})

describe('A-79 MasterDataPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('creates organization and surfaces server validation errors without closing modal', async () => {
    vi.spyOn(itsmPortalApi, 'listOrganizations').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 })
    vi.spyOn(itsmPortalApi, 'listVendors').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 })
    vi.spyOn(itsmPortalApi, 'listServiceCatalog').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 })
    const createSpy = vi
      .spyOn(itsmPortalApi, 'createOrganization')
      .mockRejectedValueOnce(new ApiError('code 已存在', 409))
      .mockResolvedValueOnce({
        id: 1,
        code: 'ORG-CORE',
        name: '核心银行部',
        parent_id: null,
        status: 'active',
        owner: 'ops_a',
        description: '',
        created_by: 'ops_a',
        created_at: NOW,
        updated_at: NOW,
      })
    vi.spyOn(itsmPortalApi, 'listOrganizations').mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 20 })

    const { wrapper } = await mountWithAuth(MasterDataPanel)
    // service create disabled when no org/vendor
    await wrapper.get('[data-testid="md-tab-service"]').trigger('click')
    expect(wrapper.get('[data-testid="md-new-btn"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="md-tab-org"]').trigger('click')
    await wrapper.get('[data-testid="md-new-btn"]').trigger('click')
    await flushPromises()

    setBodyField('md-form-code', 'ORG-CORE')
    setBodyField('md-form-name', '核心银行部')
    clickBody('md-form-submit')
    await flushPromises()
    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(document.body.querySelector('[data-testid="md-form-error"]')?.textContent).toContain('409')

    vi.spyOn(itsmPortalApi, 'listOrganizations').mockResolvedValue({
      items: [
        {
          id: 1,
          code: 'ORG-CORE',
          name: '核心银行部',
          parent_id: null,
          status: 'active',
          owner: 'ops_a',
          description: '',
          created_by: 'ops_a',
          created_at: NOW,
          updated_at: NOW,
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
    })
    clickBody('md-form-submit')
    await flushPromises()
    expect(createSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="md-org-table"]').text()).toContain('ORG-CORE')
  })
})

describe('A-79 IncidentPanel & ReleaseAudit migration', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('IncidentPanel surfaces 409 close gate and navigates incident -> problem deep link', async () => {
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({
      items: [
        {
          id: 44,
          incident_code: 'MIR-20261226-AAAA',
          title: '支付渠道中断',
          severity: 'P1',
          status: 'open',
          affected_systems: ['CBS'],
          commander: 'ops_b',
          regulatory_report_status: 'not_recorded',
          started_at: NOW,
          rca_summary: '',
          action_items: [{ id: '1', title: '核查网关', owner: 'ops_a', due_date: '', status: 'open' }],
        },
      ],
      source: 'live',
    })
    vi.spyOn(itsmPortalApi, 'closeIncident').mockRejectedValue(
      new ApiError('仍有 1 个整改行动项未闭环，不能关闭报告', 409),
    )

    const { wrapper, router } = await mountWithAuth(IncidentPanel)
    await wrapper.get('[data-testid="inc-expand-44"]').trigger('click')
    await wrapper.get('[data-testid="inc-close-btn-44"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="inc-action-error"]').text()).toContain('409')
    expect(wrapper.get('[data-testid="inc-row-44"]').text()).toContain('open')

    await wrapper.get('[data-testid="inc-to-problem-44"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.tab).toBe('problems')
    expect(router.currentRoute.value.query.incidentRef).toBe('MIR-20261226-AAAA')
  })

  it('ReleaseAuditSubsystemView removes ITSM write tab and shows migration link for legacy query', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: '管理员',
      role: 'admin',
      email: 'admin@bank.internal',
      is_active: true,
      last_login_at: null,
    }
    const appCtx = useAppContextStore()
    vi.spyOn(appCtx, 'refreshApps').mockResolvedValue()
    vi.spyOn(api, 'get').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ReleaseAuditSubsystemView }],
    })
    await router.push('/?tab=itsm')
    await router.isReady()
    const wrapper = mount(ReleaseAuditSubsystemView, {
      global: {
        plugins: [pinia, router],
        stubs: {
          ChangeRequestPanel: true,
          MajorIncidentCard: true,
          AuditView: true,
          ReleaseAuditCoreTabs: true,
        },
      },
    })
    wrappers.push(wrapper)
    await flushPromises()

    expect(wrapper.findAll('.bank-topnav-tab').every((b) => b.text() !== 'ITSM 变更与故障')).toBe(true)
    expect(wrapper.get('[data-testid="release-audit-itsm-moved"]').text()).toContain('ITSM 权威写面已迁移')
    expect(wrapper.get('[data-testid="release-audit-itsm-link"]').attributes('href')).toBe(
      'http://itsm.localhost:8186/?tab=changes',
    )
    expect(wrapper.find('[data-testid="change-request-panel"]').exists()).toBe(false)
  })
})
