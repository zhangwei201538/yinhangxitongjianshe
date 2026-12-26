// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import IncidentPanel from '@/components/itsm/IncidentPanel.vue'
import MasterDataPanel from '@/components/itsm/MasterDataPanel.vue'
import SlaPanel from '@/components/itsm/SlaPanel.vue'
import KnowledgeWorkspace from '@/components/itsm/KnowledgeWorkspace.vue'
import ItsmServiceHubView from '@/views/subsystems/ItsmServiceHubView.vue'
import { itsmPortalApi } from '@/api/itsmPortal'
import * as itsmApi from '@/api/itsm'
import { workflowCenterApi } from '@/api/workflowCenter'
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
    username: role === 'viewer' ? 'viewer1' : 'ops_a',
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

const incidentRow = {
  id: 44,
  incident_code: 'MIR-20261226-AAAA',
  title: '支付渠道中断',
  severity: 'P1',
  status: 'open',
  affected_systems: ['CBS'],
  commander: 'ops_b',
  regulatory_report_status: 'reported',
  started_at: NOW,
  rca_summary: '旧根因',
  regulatory_report: '旧快报',
  action_items: [
    { id: '1', title: '核查网关', owner: 'ops_a', due_date: '', status: 'open' },
    { id: '2', title: '补齐监控', owner: '', due_date: '', status: 'done' },
  ],
}

describe('IncidentPanel write flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('surfaces unavailable source message and load rejection', async () => {
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValueOnce({
      items: [],
      source: 'unavailable',
      message: '事件接口暂不可用（演示）',
    } as never)
    const { wrapper } = await mountWithAuth(IncidentPanel)
    expect(wrapper.get('[data-testid="inc-load-error"]').text()).toContain('事件接口暂不可用')

    vi.spyOn(itsmApi, 'listMajorIncidents').mockRejectedValueOnce(new ApiError('后端 503', 503))
    await wrapper.get('[data-testid="inc-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="inc-load-error"]').text()).toContain('503')
  })

  it('validates and submits incident report with 409 retry, then RCA and action close', async () => {
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({ items: [incidentRow], source: 'live' } as never)
    const createSpy = vi
      .spyOn(itsmPortalApi, 'createIncident')
      .mockRejectedValueOnce(new ApiError('重复事件编号', 409))
      .mockResolvedValueOnce({ id: 45 } as never)
    const { wrapper } = await mountWithAuth(IncidentPanel)

    await wrapper.get('[data-testid="inc-new-btn"]').trigger('click')
    await flushPromises()
    clickBody('inc-create-submit')
    await flushPromises()
    expect(bodyText()).toContain('标题必填')

    setBodyField('inc-create-title', '核心网关中断')
    setBodyField('inc-create-actions', '核查链路\n补齐告警\n')
    clickBody('inc-create-submit')
    await flushPromises()
    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(bodyText()).toContain('409')

    clickBody('inc-create-submit')
    await flushPromises()
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        title: '核心网关中断',
        severity: 'P1',
        action_items: [{ title: '核查链路' }, { title: '补齐告警' }],
      }),
    )
    expect(wrapper.get('[data-testid="inc-action-msg"]').text()).toContain('已登记')

    // expand + RCA validation, 422 error and success
    await wrapper.get('[data-testid="inc-expand-44"]').trigger('click')
    expect(wrapper.text()).toContain('旧根因')
    await wrapper.get('[data-testid="inc-rca-btn-44"]').trigger('click')
    await flushPromises()
    const updateSpy = vi
      .spyOn(itsmPortalApi, 'updateIncident')
      .mockRejectedValueOnce(new ApiError('监管快报格式错误', 422))
      .mockResolvedValueOnce({} as never)
    setBodyField('inc-rca-input', '')
    setBodyField('inc-reg-input', '')
    clickBody('inc-rca-submit')
    await flushPromises()
    expect(bodyText()).toContain('请至少填写根因 RCA 或监管快报中的一项')
    expect(updateSpy).not.toHaveBeenCalled()

    setBodyField('inc-rca-input', '连接池配置缺陷')
    setBodyField('inc-reg-input', '已上报监管')
    clickBody('inc-rca-submit')
    await flushPromises()
    expect(updateSpy).toHaveBeenCalledTimes(1)
    expect(bodyText()).toContain('422')

    clickBody('inc-rca-submit')
    await flushPromises()
    expect(updateSpy).toHaveBeenLastCalledWith(44, {
      root_cause: '连接池配置缺陷',
      regulatory_report: '已上报监管',
    })
    expect(wrapper.get('[data-testid="inc-action-msg"]').text()).toContain('RCA / 监管快报已保存')

    // close action item: empty note blocked, 409 surfaced, then success
    await wrapper.get('[data-testid="inc-close-act-44-0"]').trigger('click')
    await flushPromises()
    clickBody('inc-act-submit')
    await flushPromises()
    expect(bodyText()).toContain('必须填写完成说明')
    const closeActSpy = vi
      .spyOn(itsmPortalApi, 'closeIncidentAction')
      .mockRejectedValueOnce(new ApiError('行动项已被关闭', 409))
      .mockResolvedValueOnce({} as never)
    setBodyField('inc-act-note', '已完成链路核查')
    clickBody('inc-act-submit')
    await flushPromises()
    expect(closeActSpy).toHaveBeenCalledWith(44, 0, '已完成链路核查')
    expect(bodyText()).toContain('409')
    clickBody('inc-act-submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="inc-action-msg"]').text()).toContain('#1 已关闭')

    // collapse toggles expanded row
    await wrapper.get('[data-testid="inc-expand-44"]').trigger('click')
    expect(wrapper.text()).not.toContain('旧根因')
  })

  it('requires confirmation and surfaces server close gate errors', async () => {
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({ items: [incidentRow], source: 'live' } as never)
    const closeSpy = vi
      .spyOn(itsmPortalApi, 'closeIncident')
      .mockRejectedValueOnce(new ApiError('P1 报告必须填写监管快报', 409))
      .mockResolvedValueOnce({} as never)
    const { wrapper, confirmSpy } = await mountWithAuth(IncidentPanel)
    await wrapper.get('[data-testid="inc-expand-44"]').trigger('click')

    confirmSpy.mockResolvedValueOnce(false)
    await wrapper.get('[data-testid="inc-close-btn-44"]').trigger('click')
    await flushPromises()
    expect(closeSpy).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="inc-close-btn-44"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="inc-action-error"]').text()).toContain('409')

    await wrapper.get('[data-testid="inc-close-btn-44"]').trigger('click')
    await flushPromises()
    expect(closeSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="inc-action-msg"]').text()).toContain('已闭环关闭')
  })
})

const orgRecord = {
  id: 1,
  code: 'ORG-CORE',
  name: '核心银行部',
  parent_id: null,
  status: 'active',
  owner: 'ops_a',
  description: '核心系统',
  created_by: 'ops_a',
  created_at: NOW,
  updated_at: NOW,
}
const vendorRecord = {
  id: 2,
  code: 'V-ACME',
  name: 'ACME 科技',
  risk_level: 'high',
  contact_ref: 'contact-1',
  description: '外包供应商',
  status: 'active',
  created_by: 'ops_a',
  created_at: NOW,
  updated_at: NOW,
}
const serviceRecord = {
  id: 3,
  code: 'SVC-PAY',
  name: '支付网关',
  owning_org_id: 1,
  vendor_id: 2,
  criticality: 'high',
  owner_username: 'ops_a',
  description: '支付链路',
  status: 'active',
  created_by: 'ops_a',
  created_at: NOW,
  updated_at: NOW,
}

describe('MasterDataPanel CRUD branches', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(itsmPortalApi, 'listOrganizations').mockResolvedValue({
      items: [orgRecord],
      total: 1,
      page: 1,
      page_size: 20,
    } as never)
    vi.spyOn(itsmPortalApi, 'listVendors').mockResolvedValue({
      items: [vendorRecord],
      total: 1,
      page: 1,
      page_size: 20,
    } as never)
    vi.spyOn(itsmPortalApi, 'listServiceCatalog').mockResolvedValue({
      items: [serviceRecord],
      total: 1,
      page: 1,
      page_size: 20,
    } as never)
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('reports load failures verbatim', async () => {
    vi.spyOn(itsmPortalApi, 'listOrganizations').mockRejectedValueOnce(new ApiError('主数据服务不可用', 503))
    const { wrapper } = await mountWithAuth(MasterDataPanel)
    expect(wrapper.get('[data-testid="md-load-error"]').text()).toContain('503')
  })

  it('creates vendor and service with client validation and server errors', async () => {
    const { wrapper } = await mountWithAuth(MasterDataPanel)
    await wrapper.get('[data-testid="md-tab-vendor"]').trigger('click')
    expect(wrapper.get('[data-testid="md-vendor-table"]').text()).toContain('ACME 科技')

    await wrapper.get('[data-testid="md-new-btn"]').trigger('click')
    await flushPromises()
    setBodyField('md-form-code', 'bad code')
    setBodyField('md-form-name', '新供应商')
    clickBody('md-form-submit')
    await flushPromises()
    expect(bodyText()).toContain('编码 code 须以字母开头')

    const createVendorSpy = vi
      .spyOn(itsmPortalApi, 'createVendor')
      .mockRejectedValueOnce(new ApiError('code 重复', 409))
      .mockResolvedValueOnce(vendorRecord as never)
    setBodyField('md-form-code', 'V-NEW')
    clickBody('md-form-submit')
    await flushPromises()
    expect(createVendorSpy).toHaveBeenCalledTimes(1)
    expect(bodyText()).toContain('409')
    clickBody('md-form-submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="md-action-msg"]').text()).toContain('供应商主数据已创建')

    // service tab: create with validation
    await wrapper.get('[data-testid="md-tab-service"]').trigger('click')
    expect(wrapper.get('[data-testid="md-service-table"]').text()).toContain('SVC-PAY')
    await wrapper.get('[data-testid="md-new-btn"]').trigger('click')
    await flushPromises()
    setBodyField('md-form-code', 'SVC-NEW')
    setBodyField('md-form-name', '新服务')
    setBodyField('md-form-org', '')
    setBodyField('md-form-vendor', '')
    clickBody('md-form-submit')
    await flushPromises()
    expect(bodyText()).toContain('必须选择真实存在的所属组织')

    const createServiceSpy = vi.spyOn(itsmPortalApi, 'createServiceCatalog').mockResolvedValue(serviceRecord as never)
    setBodyField('md-form-org', '1')
    setBodyField('md-form-vendor', '2')
    clickBody('md-form-submit')
    await flushPromises()
    expect(createServiceSpy).toHaveBeenCalledWith(
      expect.objectContaining({ code: 'SVC-NEW', owning_org_id: 1, vendor_id: 2 }),
    )
    expect(wrapper.get('[data-testid="md-action-msg"]').text()).toContain('服务目录已创建')
  })

  it('edits and soft-disables organization, vendor and service via PATCH', async () => {
    const { wrapper } = await mountWithAuth(MasterDataPanel)
    const patchOrg = vi.spyOn(itsmPortalApi, 'patchOrganization').mockResolvedValue(orgRecord as never)
    await wrapper.get('[data-testid="md-edit-org-1"]').trigger('click')
    await flushPromises()
    setBodyField('md-form-name', '核心银行部（更名）')
    setBodyField('md-form-status', 'inactive')
    clickBody('md-form-submit')
    await flushPromises()
    expect(patchOrg).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ name: '核心银行部（更名）', status: 'inactive' }),
    )
    expect(wrapper.get('[data-testid="md-action-msg"]').text()).toContain('组织主数据已更新')

    const patchVendor = vi.spyOn(itsmPortalApi, 'patchVendor').mockResolvedValue(vendorRecord as never)
    await wrapper.get('[data-testid="md-tab-vendor"]').trigger('click')
    await wrapper.get('[data-testid="md-edit-vendor-2"]').trigger('click')
    await flushPromises()
    setBodyField('md-form-status', 'inactive')
    clickBody('md-form-submit')
    await flushPromises()
    expect(patchVendor).toHaveBeenCalledWith(2, expect.objectContaining({ status: 'inactive', risk_level: 'high' }))
    expect(wrapper.get('[data-testid="md-action-msg"]').text()).toContain('供应商主数据已更新')

    const patchService = vi.spyOn(itsmPortalApi, 'patchServiceCatalog').mockResolvedValue(serviceRecord as never)
    await wrapper.get('[data-testid="md-tab-service"]').trigger('click')
    await wrapper.get('[data-testid="md-edit-service-3"]').trigger('click')
    await flushPromises()
    setBodyField('md-form-name', '支付网关 v2')
    setBodyField('md-form-status', 'inactive')
    clickBody('md-form-submit')
    await flushPromises()
    expect(patchService).toHaveBeenCalledWith(3, expect.objectContaining({ name: '支付网关 v2', status: 'inactive' }))
    expect(wrapper.get('[data-testid="md-action-msg"]').text()).toContain('服务目录已更新')
  })

  it('keeps modal open and surfaces PATCH failures', async () => {
    const { wrapper } = await mountWithAuth(MasterDataPanel)
    vi.spyOn(itsmPortalApi, 'patchOrganization').mockRejectedValueOnce(new ApiError('状态不可回退', 422))
    await wrapper.get('[data-testid="md-edit-org-1"]').trigger('click')
    await flushPromises()
    clickBody('md-form-submit')
    await flushPromises()
    expect(bodyText()).toContain('422')
    expect(document.body.querySelector('[data-testid="md-form-error"]') !== null).toBe(true)
  })
})

const calendarRecord = {
  id: 1,
  code: 'WORKDAY-CN',
  name: '标准工作日',
  timezone: 'Asia/Shanghai',
  weekly_schedule: { mon: [['09:00', '17:00']], tue: [], wed: [['09:00', '12:00']] },
  holidays: ['2026-10-01'],
  enabled: true,
  created_by: 'admin',
  created_at: NOW,
  updated_at: NOW,
}
const policyRecord = {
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
}
function makeTracker(overrides: Record<string, unknown> = {}) {
  return {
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
    ...overrides,
  }
}

describe('SlaPanel business-calendar flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('reports load failure and renders calendar summaries', async () => {
    vi.spyOn(itsmPortalApi, 'listSlaTrackers').mockRejectedValueOnce(new ApiError('SLA 引擎不可用', 500))
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(SlaPanel)
    expect(wrapper.get('[data-testid="sla-load-error"]').text()).toContain('500')

    vi.spyOn(itsmPortalApi, 'listSlaTrackers').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({ items: [policyRecord], total: 1 } as never)
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [calendarRecord], total: 1 } as never)
    await wrapper.get('[data-testid="sla-refresh-btn"]').trigger('click')
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('WORKDAY-CN')
    expect(text).toContain('周一 09:00-17:00')
    expect(text).toContain('周三 09:00-12:00')
    expect(text).toContain('1 天')
  })

  it('evaluates trackers, renders server escalations and handles resume confirmation', async () => {
    const paused = makeTracker({ paused: true, pause_reason: '', breached: true, escalation_level: 1 })
    vi.spyOn(itsmPortalApi, 'listSlaTrackers').mockResolvedValue({ items: [paused], total: 1 } as never)
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({ items: [policyRecord], total: 1 } as never)
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [calendarRecord], total: 1 } as never)
    const { wrapper, confirmSpy } = await mountWithAuth(SlaPanel)
    expect(wrapper.text()).toContain('已暂停（未注明原因）')
    expect(wrapper.text()).toContain('已逾期')

    // resume requires confirmation and surfaces server errors
    const resumeSpy = vi
      .spyOn(itsmPortalApi, 'resumeSlaTracker')
      .mockRejectedValueOnce(new ApiError('tracker 状态冲突', 409))
      .mockResolvedValueOnce(makeTracker({ paused: false, state: 'running' }) as never)
    confirmSpy.mockResolvedValueOnce(false)
    await wrapper.get('[data-testid="sla-resume-21"]').trigger('click')
    await flushPromises()
    expect(resumeSpy).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="sla-resume-21"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="sla-action-error"]').text()).toContain('409')

    await wrapper.get('[data-testid="sla-resume-21"]').trigger('click')
    await flushPromises()
    expect(resumeSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="sla-action-msg"]').text()).toContain('已恢复计时')

    vi.spyOn(itsmPortalApi, 'evaluateSlaTracker')
      .mockResolvedValueOnce(
        makeTracker({
          paused: false,
          remaining_seconds: 3600,
          new_escalations: [{ level: 2, target: 'ops_lead' }],
        }) as never,
      )
      .mockRejectedValueOnce(new ApiError('评估失败', 500))
    await wrapper.get('[data-testid="sla-eval-21"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="sla-remaining-21"]').text()).toBe('1h 0m')
    expect(wrapper.get('[data-testid="sla-escalation-box"]').text()).toContain('ops_lead')
    expect(wrapper.get('[data-testid="sla-action-msg"]').text()).toContain('1h 0m')

    await wrapper.get('[data-testid="sla-eval-21"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="sla-action-error"]').text()).toContain('500')
  })

  it('starts trackers, creates calendars and policies with client validation', async () => {
    vi.spyOn(itsmPortalApi, 'listSlaTrackers').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({ items: [policyRecord], total: 1 } as never)
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [calendarRecord], total: 1 } as never)
    const { wrapper } = await mountWithAuth(SlaPanel)

    // start tracker
    await wrapper.get('[data-testid="sla-start-btn"]').trigger('click')
    await flushPromises()
    clickBody('sla-start-submit')
    await flushPromises()
    expect(bodyText()).toContain('请选择 SLA 策略')
    const startSpy = vi
      .spyOn(itsmPortalApi, 'startSlaTracker')
      .mockRejectedValueOnce(new ApiError('策略已停用', 409))
      .mockResolvedValueOnce(makeTracker({ id: 31, subject_type: 'knowledge', subject_id: 8 }) as never)
    setBodyField('sla-start-policy', '3')
    setBodyField('sla-start-subject-type', 'knowledge')
    setBodyField('sla-start-subject-id', '8')
    clickBody('sla-start-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('sla-start-submit')
    await flushPromises()
    expect(startSpy).toHaveBeenCalledWith({ policy_id: 3, subject_type: 'knowledge', subject_id: 8 })
    expect(wrapper.get('[data-testid="sla-tracker-row-31"]').text()).toContain('knowledge #8')

    // calendar creation
    await wrapper.get('[data-testid="sla-new-calendar-btn"]').trigger('click')
    await flushPromises()
    clickBody('sla-cal-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写日历编码、名称并至少选择一个工作日')
    const calSpy = vi
      .spyOn(itsmPortalApi, 'createSlaCalendar')
      .mockRejectedValueOnce(new ApiError('日历编码重复', 409))
      .mockResolvedValueOnce(calendarRecord as never)
    vi.spyOn(itsmPortalApi, 'listSlaCalendars').mockResolvedValue({ items: [calendarRecord], total: 1 } as never)
    setBodyField('sla-cal-code', 'WORKDAY-2')
    setBodyField('sla-cal-name', '第二工作日历')
    setBodyField('sla-cal-tz', '')
    clickBody('sla-cal-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('sla-cal-submit')
    await flushPromises()
    expect(calSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({
        code: 'WORKDAY-2',
        name: '第二工作日历',
        timezone: 'Asia/Shanghai',
        weekly_schedule: expect.objectContaining({ mon: [['09:00', '17:00']] }),
      }),
    )
    expect(wrapper.get('[data-testid="sla-action-msg"]').text()).toContain('业务日历已创建')

    // policy creation
    await wrapper.get('[data-testid="sla-new-policy-btn"]').trigger('click')
    await flushPromises()
    clickBody('sla-pol-submit')
    await flushPromises()
    expect(bodyText()).toContain('请填写策略编码、名称并选择业务日历')
    setBodyField('sla-pol-code', 'SLA-P1')
    setBodyField('sla-pol-name', 'P1 策略')
    setBodyField('sla-pol-calendar', '1')
    const numberInputs = Array.from(document.body.querySelectorAll('input[type="number"]')) as HTMLInputElement[]
    expect(numberInputs.length).toBe(2)
    numberInputs[0].value = '120'
    numberInputs[0].dispatchEvent(new Event('input', { bubbles: true }))
    numberInputs[1].value = '60'
    numberInputs[1].dispatchEvent(new Event('input', { bubbles: true }))
    clickBody('sla-pol-submit')
    await flushPromises()
    expect(bodyText()).toContain('resolution_minutes 不能小于响应时长')

    const polSpy = vi
      .spyOn(itsmPortalApi, 'createSlaPolicy')
      .mockRejectedValueOnce(new ApiError('策略编码重复', 409))
      .mockResolvedValueOnce(policyRecord as never)
    vi.spyOn(itsmPortalApi, 'listSlaPolicies').mockResolvedValue({ items: [policyRecord], total: 1 } as never)
    numberInputs[0].value = '30'
    numberInputs[0].dispatchEvent(new Event('input', { bubbles: true }))
    numberInputs[1].value = '240'
    numberInputs[1].dispatchEvent(new Event('input', { bubbles: true }))
    clickBody('sla-pol-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('sla-pol-submit')
    await flushPromises()
    expect(polSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ code: 'SLA-P1', response_minutes: 30, resolution_minutes: 240, calendar_id: 1 }),
    )
    expect(wrapper.get('[data-testid="sla-action-msg"]').text()).toContain('SLA 策略已创建')
  })
})

const keRecord = {
  id: 8,
  known_error_no: 'KE-20261226-0008',
  title: '支付超时已知错误',
  symptom: '高峰超时',
  root_cause: '连接池耗尽',
  workaround: '重启网关',
  status: 'draft',
  problem_id: 5,
  workflow_instance_id: null,
  reviewed_by: '',
  published_at: null,
  retired_at: null,
  retire_reason: null,
  created_by: 'ops_a',
  created_at: NOW,
  updated_at: NOW,
}
const kbRecord = {
  id: 9,
  article_no: 'KB-20261226-0009',
  title: '支付超时应急手册',
  summary: '应急',
  content: '1. 检查连接池',
  category: 'ops',
  status: 'published',
  workflow_instance_id: 33,
  author: 'ops_a',
  reviewer: 'admin',
  published_at: NOW,
  retired_at: null,
  retire_reason: null,
  created_at: NOW,
  updated_at: NOW,
}

describe('KnowledgeWorkspace review, retire and create flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('loads with sub=kb query, filters by status and opens workflow instance deep link', async () => {
    vi.spyOn(itsmPortalApi, 'listKnownErrors').mockResolvedValue({ items: [keRecord], total: 1 } as never)
    vi.spyOn(itsmPortalApi, 'listKnowledge').mockResolvedValue({ items: [kbRecord], total: 1 } as never)
    const { wrapper, router } = await mountWithAuth(KnowledgeWorkspace, { sub: 'kb' })
    expect(wrapper.find('[data-testid="kw-kb-table"]').exists()).toBe(true)

    await wrapper.get('[data-testid="kw-kb-read-9"]').trigger('click')
    expect(wrapper.get('[data-testid="kw-published-readonly"]').text()).toContain('已发布只读快照')
    await wrapper.get('[data-testid="kw-kb-read-9"]').trigger('click')
    expect(wrapper.find('[data-testid="kw-kb-detail"]').exists()).toBe(false)

    // open workflow instance deep link from published row
    const wfButton = wrapper.findAll('button').find((b) => b.text().includes('实例 #33'))
    expect(wfButton).toBeTruthy()
    await wfButton!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toMatchObject({ tab: 'workflow', instance: '33' })

    // status filter excludes published rows
    await wrapper.get('select.kw-filter').setValue('draft')
    expect(wrapper.text()).toContain('暂无知识文章')
    await wrapper.get('[data-testid="kw-tab-ke"]').trigger('click')
    expect(wrapper.get('[data-testid="kw-ke-table"]').text()).toContain('KE-20261226-0008')
  })

  it('submits known error review with confirm and fail-closed error handling', async () => {
    vi.spyOn(itsmPortalApi, 'listKnownErrors').mockResolvedValue({ items: [keRecord], total: 1 } as never)
    vi.spyOn(itsmPortalApi, 'listKnowledge').mockResolvedValue({ items: [], total: 0 })
    const { wrapper, confirmSpy } = await mountWithAuth(KnowledgeWorkspace)
    const submitSpy = vi
      .spyOn(itsmPortalApi, 'submitKnownErrorReview')
      .mockRejectedValueOnce(new ApiError('工作流定义缺失', 409))
      .mockResolvedValueOnce({ ...keRecord, status: 'in_review', workflow_instance_id: 55 } as never)

    confirmSpy.mockResolvedValueOnce(false)
    await wrapper.get('[data-testid="kw-ke-submit-8"]').trigger('click')
    await flushPromises()
    expect(submitSpy).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="kw-ke-submit-8"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="kw-action-error"]').text()).toContain('409')

    await wrapper.get('[data-testid="kw-ke-submit-8"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="kw-action-msg"]').text()).toContain('已提交工作流审核')
    expect(wrapper.get('[data-testid="kw-action-msg"]').text()).toContain('审核中')
  })

  it('retires known error and knowledge after reason + confirmation', async () => {
    vi.spyOn(itsmPortalApi, 'listKnownErrors').mockResolvedValue({
      items: [{ ...keRecord, status: 'published' }],
      total: 1,
    } as never)
    vi.spyOn(itsmPortalApi, 'listKnowledge').mockResolvedValue({ items: [kbRecord], total: 1 } as never)
    const { wrapper, confirmSpy } = await mountWithAuth(KnowledgeWorkspace)
    const retireKeSpy = vi
      .spyOn(itsmPortalApi, 'retireKnownError')
      .mockRejectedValueOnce(new ApiError('已有退役流程进行中', 409))
      .mockResolvedValueOnce({ ...keRecord, status: 'in_review' } as never)
    const retireKbSpy = vi.spyOn(itsmPortalApi, 'retireKnowledge').mockResolvedValue({
      ...kbRecord,
      status: 'in_review',
    } as never)

    await wrapper.get('[data-testid="kw-ke-retire-8"]').trigger('click')
    await flushPromises()
    clickBody('kw-retire-submit')
    await flushPromises()
    expect(bodyText()).toContain('必须填写原因')
    setBodyField('kw-retire-input', '方案已过时')
    confirmSpy.mockResolvedValueOnce(false)
    clickBody('kw-retire-submit')
    await flushPromises()
    expect(retireKeSpy).not.toHaveBeenCalled()

    clickBody('kw-retire-submit')
    await flushPromises()
    expect(retireKeSpy).toHaveBeenCalledTimes(1)
    expect(bodyText()).toContain('409')

    clickBody('kw-retire-submit')
    await flushPromises()
    expect(retireKeSpy).toHaveBeenCalledWith(8, '方案已过时')
    expect(wrapper.get('[data-testid="kw-action-msg"]').text()).toContain('服务器已受理退役申请')

    await wrapper.get('[data-testid="kw-tab-kb"]').trigger('click')
    await wrapper.get('[data-testid="kw-kb-retire-9"]').trigger('click')
    await flushPromises()
    setBodyField('kw-retire-input', '内容合并')
    clickBody('kw-retire-submit')
    await flushPromises()
    expect(retireKbSpy).toHaveBeenCalledWith(9, '内容合并')
  })

  it('creates known error and knowledge drafts with required field validation', async () => {
    vi.spyOn(itsmPortalApi, 'listKnownErrors').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(itsmPortalApi, 'listKnowledge').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(KnowledgeWorkspace)
    const createKeSpy = vi
      .spyOn(itsmPortalApi, 'createKnownError')
      .mockRejectedValueOnce(new ApiError('标题重复', 409))
      .mockResolvedValueOnce(keRecord as never)
    await wrapper.get('[data-testid="kw-new-ke-btn"]').trigger('click')
    await flushPromises()
    clickBody('kw-create-submit')
    await flushPromises()
    expect(bodyText()).toContain('标题不能为空')
    setBodyField('kw-create-title', '新已知错误')
    clickBody('kw-create-submit')
    await flushPromises()
    expect(bodyText()).toContain('409')
    clickBody('kw-create-submit')
    await flushPromises()
    expect(createKeSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ title: '新已知错误', symptom: '', root_cause: '', workaround: '' }),
    )
    expect(wrapper.get('[data-testid="kw-action-msg"]').text()).toContain('已知错误草稿已创建')

    const createKbSpy = vi.spyOn(itsmPortalApi, 'createKnowledge').mockResolvedValue(kbRecord as never)
    await wrapper.get('[data-testid="kw-new-kb-btn"]').trigger('click')
    await flushPromises()
    setBodyField('kw-create-title', '新知识文章')
    setBodyField('kw-create-content', '')
    clickBody('kw-create-submit')
    await flushPromises()
    expect(bodyText()).toContain('知识正文 content 不能为空')
    setBodyField('kw-create-content', '正文内容')
    clickBody('kw-create-submit')
    await flushPromises()
    expect(createKbSpy).toHaveBeenCalledWith(
      expect.objectContaining({ title: '新知识文章', content: '正文内容', author: 'ops_a' }),
    )
    expect(wrapper.get('[data-testid="kw-action-msg"]').text()).toContain('知识文章草稿已创建')
  })

  it('surfaces load failures', async () => {
    vi.spyOn(itsmPortalApi, 'listKnownErrors').mockRejectedValueOnce(new ApiError('知识库不可用', 503))
    vi.spyOn(itsmPortalApi, 'listKnowledge').mockResolvedValue({ items: [], total: 0 })
    const { wrapper } = await mountWithAuth(KnowledgeWorkspace)
    expect(wrapper.get('[data-testid="kw-load-error"]').text()).toContain('503')
  })
})

describe('ItsmServiceHubView navigation and probe states', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setActivePinia(createPinia())
    vi.spyOn(itsmApi, 'fetchInboxUnreadCount').mockResolvedValue({
      unread_count: 0,
      p1_unclaimed_count: 0,
      source: 'live',
    } as never)
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({
      items: [{ id: 1 }, { id: 2 }],
      source: 'live',
    } as never)
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [], total: 3 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [], total: 4 })
  })
  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount()
    document.body.innerHTML = ''
  })

  const shellStub = {
    emits: ['update:active-tab', 'select-sidebar'],
    template:
      '<div data-testid="shell-stub"><button data-testid="shell-emit-tab" @click="$emit(\'update:active-tab\', \'sla\')">t</button><button data-testid="shell-emit-sidebar" @click="$emit(\'select-sidebar\', \'master-data\')">s</button><slot /></div>',
  }
  const stubs = {
    BankSubsystemShell: shellStub,
    IncidentPanel: { template: '<div data-testid="panel-incidents" />' },
    ChangeRequestPanel: { template: '<div data-testid="panel-changes" />' },
    ProblemWorkbench: { template: '<div data-testid="panel-problems" />' },
    KnowledgeWorkspace: { template: '<div data-testid="panel-knowledge" />' },
    SlaPanel: { template: '<div data-testid="panel-sla" />' },
    WorkflowCenterPanel: { template: '<div data-testid="panel-workflow" />' },
    NotificationCenterPanel: { template: '<div data-testid="panel-notifications" />' },
    MasterDataPanel: { template: '<div data-testid="panel-master-data" />' },
  }

  it('renders overview stats, jumps to panels, syncs router query and handles shell events', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ItsmServiceHubView }],
    })
    await router.push('/')
    await router.isReady()
    const wrapper = mount(ItsmServiceHubView, { global: { plugins: [router], stubs } })
    wrappers.push(wrapper)
    await flushPromises()

    expect(wrapper.get('[data-testid="itsm-live-health"]').text()).toContain('live')
    expect(wrapper.text()).toContain('问题单总数')
    expect(wrapper.text()).toContain('3')
    expect(wrapper.text()).toContain('4')

    await wrapper.get('[data-testid="overview-jump-sla"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.tab).toBe('sla')
    expect(wrapper.find('[data-testid="panel-sla"]').exists()).toBe(true)

    await wrapper.get('[data-testid="shell-emit-tab"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="panel-sla"]').exists()).toBe(true)

    await wrapper.get('[data-testid="shell-emit-sidebar"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.tab).toBe('master-data')
    expect(wrapper.find('[data-testid="panel-master-data"]').exists()).toBe(true)

    await router.push('/?tab=incidents')
    await flushPromises()
    expect(wrapper.find('[data-testid="panel-incidents"]').exists()).toBe(true)
  })

  it('marks backend unavailable when probe fails or source is not live', async () => {
    vi.spyOn(itsmApi, 'listChangeRequests').mockRejectedValueOnce(new ApiError('后端不可用', 503))
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ItsmServiceHubView }],
    })
    await router.push('/')
    await router.isReady()
    const wrapper = mount(ItsmServiceHubView, { global: { plugins: [router], stubs } })
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.get('[data-testid="itsm-live-health"]').text()).toContain('unavailable')
    expect(wrapper.text()).toContain('问题单总数')
  })
})
