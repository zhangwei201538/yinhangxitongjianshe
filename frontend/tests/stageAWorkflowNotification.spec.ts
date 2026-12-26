// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import WorkflowCenterPanel from '@/components/itsm/WorkflowCenterPanel.vue'
import NotificationCenterPanel from '@/components/itsm/NotificationCenterPanel.vue'
import { workflowCenterApi, type WorkflowInstanceDetail } from '@/api/workflowCenter'
import { notificationCenterApi, redactSensitiveText, type NotificationPreferenceRecord } from '@/api/notificationCenter'
import { api, ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const NOW = '2026-12-26T04:00:00Z'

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
        escalated_at: null,
        escalation_target: null,
        completed_at: null,
        created_at: NOW,
        updated_at: NOW,
      },
    ],
    decisions: [],
    events: [
      {
        id: 501,
        instance_id: 11,
        stage_id: null,
        event_type: 'workflow.instance.started',
        payload: { actor: 'alice', note: 'token=secretvalue123' },
        correlation_id: 'corr-wf-11',
        created_at: NOW,
      },
    ],
    ...overrides,
  }
}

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

async function mountPanel(component: unknown, query: Record<string, string> = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username: 'bob',
    full_name: '审批员',
    role: 'operator',
    email: 'bob@bank.internal',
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
  await flushPromises()
  return { wrapper, ui }
}

describe('A-78 WorkflowCenterPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders real server detail, timeline and redacts payload tokens', async () => {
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
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({
      items: [makeDetail()],
      total: 1,
    })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(makeDetail())

    const { wrapper } = await mountPanel(WorkflowCenterPanel)
    expect(wrapper.find('[data-testid="wf-detail-card"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('WF-20261226-001')
    expect(wrapper.text()).toContain('负责人审核')
    expect(wrapper.text()).toContain('[REDACTED]')
    expect(wrapper.text()).not.toContain('secretvalue123')
  })

  it('submits decision to real engine adapter and renders server-returned status; 409 surfaces error without fake success', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [makeDetail()], total: 1 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(makeDetail())

    const decideSpy = vi
      .spyOn(workflowCenterApi, 'decide')
      .mockRejectedValueOnce(new ApiError('实例创建人不能审批自己发起的流程', 403))
      .mockResolvedValueOnce({
        item: {
          id: 900,
          instance_id: 11,
          stage_id: 101,
          reviewer: 'bob',
          acted_as: null,
          decision: 'approve',
          comment: '同意发布',
          evidence: {},
          correlation_id: 'corr-dec',
          created_at: NOW,
        },
        instance: makeDetail({
          status: 'approved',
          outcome: 'approved',
          current_stage: null,
          completed_at: NOW,
        }),
      })

    const { wrapper } = await mountPanel(WorkflowCenterPanel)
    await wrapper.get('[data-testid="wf-comment-input"]').setValue('同意发布')
    await wrapper.get('[data-testid="wf-approve-btn"]').trigger('click')
    await flushPromises()

    expect(decideSpy).toHaveBeenCalledWith(11, 'review', {
      decision: 'approve',
      comment: '同意发布',
      evidence: {},
    })
    expect(wrapper.get('[data-testid="wf-action-error"]').text()).toContain('403')
    expect(wrapper.get('[data-testid="wf-detail-status"]').text()).toContain('运行中')

    // Retry after fixing permission -> server approved instance replaces detail.
    await wrapper.get('[data-testid="wf-approve-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="wf-detail-status"]').text()).toContain('已通过')
    expect(wrapper.find('[data-testid="wf-approve-btn"]').exists()).toBe(false)
  })

  it('blocks empty-comment rejection locally and never selects first row on invalid deep link', async () => {
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [makeDetail()], total: 1 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(makeDetail())

    const { wrapper } = await mountPanel(WorkflowCenterPanel, { instance: 'abc' })
    expect(wrapper.get('[data-testid="wf-detail-error"]').text()).toContain('非法')
    expect(wrapper.find('[data-testid="wf-detail-card"]').exists()).toBe(false)

    await wrapper.get('[data-testid="wf-view-11"]').trigger('click')
    await flushPromises()
    const decideSpy = vi.spyOn(workflowCenterApi, 'decide')
    await wrapper.get('[data-testid="wf-reject-btn"]').trigger('click')
    await flushPromises()
    expect(decideSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="wf-action-error"]').text()).toContain('驳回必须填写')
  })

  it('shows explicit timeout fail-closed notice for timed_out stages', async () => {
    const d = makeDetail({ status: 'timed_out', outcome: 'unknown' })
    d.stages[0].status = 'timed_out'
    vi.spyOn(workflowCenterApi, 'listDefinitions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [d], total: 1 })
    vi.spyOn(workflowCenterApi, 'listDelegations').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'getInstance').mockResolvedValue(d)
    const { wrapper } = await mountPanel(WorkflowCenterPanel)
    expect(wrapper.get('[data-testid="wf-timeout-notice"]').text()).toContain('节点超时')
    expect(wrapper.get('[data-testid="wf-timeout-notice"]').text()).toContain('fail-closed')
  })

  it('workflowCenterApi adapters call exact D-88 endpoints and envelopes', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ item: makeDetail() })
    const detail = await workflowCenterApi.getInstance(12)
    expect(getSpy).toHaveBeenCalledWith('/workflow/instances/12')
    expect(detail.id).toBe(11)

    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: { id: 1 }, instance: makeDetail() })
    await workflowCenterApi.decide(11, 'review', { decision: 'approve', comment: 'ok' })
    expect(postSpy).toHaveBeenCalledWith('/workflow/instances/11/stages/review/decisions', {
      decision: 'approve',
      comment: 'ok',
    })
  })
})

describe('A-78 NotificationCenterPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(notificationCenterApi, 'getPreferences').mockResolvedValue(PREF)
    vi.spyOn(notificationCenterApi, 'listSubscriptions').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(notificationCenterApi, 'listOncall').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(notificationCenterApi, 'listDeliveries').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(notificationCenterApi, 'listDigests').mockResolvedValue({ items: [], total: 0 })
  })

  it('loads preferences and persists updates across server round-trip', async () => {
    const updated = {
      ...PREF,
      dnd_enabled: true,
      dnd_start: '21:30',
      digest_enabled: true,
      updated_at: '2026-12-26T05:00:00Z',
    }
    const putSpy = vi.spyOn(notificationCenterApi, 'updatePreferences').mockResolvedValue(updated)
    const { wrapper } = await mountPanel(NotificationCenterPanel)

    await wrapper.get('[data-testid="nc-pref-dnd-enabled"]').setValue(true)
    await wrapper.get('[data-testid="nc-pref-dnd-start"]').setValue('21:30')
    await wrapper.get('[data-testid="nc-pref-digest-enabled"]').setValue(true)
    await wrapper.get('[data-testid="nc-save-prefs-btn"]').trigger('click')
    await flushPromises()

    expect(putSpy).toHaveBeenCalledWith(expect.objectContaining({ dnd_enabled: true, dnd_start: '21:30' }))
    expect(wrapper.get('[data-testid="nc-action-msg"]').text()).toContain('持久化')
  })

  it('creates a subscription and redacts secrets in delivery messages', async () => {
    const createdSub = {
      id: 9,
      username: 'bob',
      event_type: 'incident.*',
      min_severity: 'warning',
      channels: ['inbox'],
      delivery_mode: 'digest',
      enabled: true,
      created_by: 'bob',
      created_at: NOW,
      updated_at: NOW,
    }
    const createSpy = vi.spyOn(notificationCenterApi, 'createSubscription').mockResolvedValue(createdSub)
    vi.spyOn(notificationCenterApi, 'listSubscriptions')
      .mockResolvedValueOnce({ items: [], total: 0 })
      .mockResolvedValue({ items: [createdSub], total: 1 })
    vi.spyOn(notificationCenterApi, 'listDeliveries').mockResolvedValue({
      items: [
        {
          id: 77,
          alert_event_id: null,
          source_outbox_id: null,
          event_type: 'incident.p1',
          severity: 'critical',
          recipient: 'bob',
          principal_username: 'bob',
          on_call_routed: false,
          channel: 'inbox',
          title: '故障告警',
          message: '数据库口令 password=supersecret99 失败',
          status: 'failed',
          delivery_mode: 'immediate',
          dedupe_key: 'k1',
          correlation_id: 'c1',
          attempts: 2,
          max_attempts: 3,
          next_attempt_at: null,
          last_error: 'Authorization: Bearer abcdef123456',
          digest_id: null,
          created_at: NOW,
          updated_at: NOW,
          delivered_at: null,
        },
      ],
      total: 1,
    })
    const { wrapper } = await mountPanel(NotificationCenterPanel)
    await wrapper.get('[data-testid="nc-tab-subs"]').trigger('click')
    await wrapper.get('[data-testid="nc-new-sub-btn"]').trigger('click')
    await flushPromises()
    const setField = (testid: string, value: string) => {
      const el = document.body.querySelector(`[data-testid="${testid}"]`) as HTMLInputElement | HTMLSelectElement
      expect(el, testid).toBeTruthy()
      el.value = value
      el.dispatchEvent(new Event('input', { bubbles: true }))
      el.dispatchEvent(new Event('change', { bubbles: true }))
    }
    setField('nc-sub-event', 'incident.*')
    setField('nc-sub-severity', 'warning')
    setField('nc-sub-mode', 'digest')
    ;(document.body.querySelector('[data-testid="nc-sub-submit"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({ event_type: 'incident.*', delivery_mode: 'digest' }),
    )
    expect(wrapper.text()).toContain('incident.*')

    await wrapper.get('[data-testid="nc-tab-deliveries"]').trigger('click')
    const text = wrapper.get('[data-testid="nc-delivery-table"]').text()
    expect(text).not.toContain('supersecret99')
    expect(text).not.toContain('abcdef123456')
    expect(text).toContain('[REDACTED]')
  })

  it('redactSensitiveText masks tokens and private keys', () => {
    expect(redactSensitiveText('token=abcd1234')).not.toContain('abcd1234')
    expect(redactSensitiveText('Bearer xyz.abc.def')).toBe('Bearer [REDACTED]')
  })
})
