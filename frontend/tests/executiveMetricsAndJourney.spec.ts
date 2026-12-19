import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ExecutiveMetricsPanel from '@/components/metrics/ExecutiveMetricsPanel.vue'
import ReleaseJourneyTimeline from '@/components/metrics/ReleaseJourneyTimeline.vue'
import { ApiError, api } from '@/api/client'
import * as metricsApi from '@/api/metrics'

vi.mock('@/components/ChartPanel.vue', () => ({
  default: {
    props: ['empty', 'emptyText'],
    template: '<div data-testid="chart-panel-stub">{{ empty ? emptyText : "chart-rendered" }}</div>',
  },
}))

describe('A-22 metrics API contract', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('returns unconfigured empty metrics without probing nonexistent fallback endpoints on failure', async () => {
    const getSpy = vi.spyOn(api, 'get').mockRejectedValueOnce(new ApiError('Not Found', 404))

    const res = await metricsApi.fetchExecutiveMetrics()
    expect(getSpy).toHaveBeenCalledTimes(1)
    expect(getSpy).toHaveBeenCalledWith('/metrics/executive', { timeoutMs: 6000 })
    expect(res.source).toBe('unconfigured')
    expect(res.dora.deploy_frequency_per_week).toBeNull()
    expect(res.dora.lead_time_hours).toBeNull()
    expect(res.dora.change_failure_rate_pct).toBeNull()
    expect(res.dora.mttr_minutes).toBeNull()
    expect(res.dora.trend).toEqual([])
    expect(res.compliance.freeze_window_active).toBeNull()
    expect(res.compliance.aam_audit_chain_ok).toBeNull()
    expect(res.compliance.business_audit_chain_ok).toBeNull()
    expect(res.message).toContain('Not Found')
  })

  it('handles release-journey app_code query, empty unconfigured state, and live items', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValueOnce({ items: [], message: '暂无发布记录' })

    const emptyRes = await metricsApi.fetchReleaseJourneys('CBS')
    expect(getSpy).toHaveBeenCalledWith('/metrics/release-journey?app_code=CBS', { timeoutMs: 6000 })
    expect(emptyRes.source).toBe('unconfigured')
    expect(emptyRes.items).toEqual([])
    expect(emptyRes.message).toContain('暂无发布记录')

    getSpy.mockResolvedValueOnce({
      items: [
        {
          version_ref: 'v3.2.0',
          app_code: 'CBS',
          overall_status: 'in_progress',
          stages: metricsApi.buildEmptyJourneyStages(),
        },
      ],
    })
    const liveRes = await metricsApi.fetchReleaseJourneys()
    expect(getSpy).toHaveBeenCalledWith('/metrics/release-journey', { timeoutMs: 6000 })
    expect(liveRes.source).toBe('live')
    expect(liveRes.items).toHaveLength(1)

    getSpy.mockRejectedValueOnce(new Error('timeout'))
    const failRes = await metricsApi.fetchReleaseJourneys('PCC')
    expect(failRes.source).toBe('unconfigured')
    expect(failRes.items).toEqual([])
  })
})

describe('A-16 / A-22 ExecutiveMetricsPanel & ReleaseJourneyTimeline', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('honestly marks missing DORA / SLA metrics and displays live compliance signals when source is partial', async () => {
    vi.spyOn(metricsApi, 'fetchExecutiveMetrics').mockResolvedValue({
      source: 'partial',
      message: 'DORA 指标接口暂未接入',
      dora: {
        deploy_frequency_per_week: null,
        lead_time_hours: null,
        change_failure_rate_pct: null,
        mttr_minutes: null,
        trend: [],
        status: 'unconfigured',
      },
      tier_sla: [
        {
          tier: 'A',
          label: '核心系统（A 类）',
          target_sla_pct: 99.99,
          actual_sla_pct: null,
          error_budget_used_pct: null,
          status: 'unconfigured',
        },
      ],
      compliance: {
        unconfirmed_ssh_hosts: 2,
        overdue_password_users: null,
        freeze_window_active: true,
        freeze_window_name: '年终决算封网',
        aam_audit_chain_ok: true,
        business_audit_chain_ok: false,
      },
    })

    const wrapper = mount(ExecutiveMetricsPanel)
    await flushPromises()

    expect(wrapper.get('[data-testid="exec-unconfigured-notice"]').text()).toContain('暂未接入')
    expect(wrapper.text()).toContain('未采集')
    expect(wrapper.text()).toContain('2 台')
    expect(wrapper.text()).toContain('年终决算封网')
    expect(wrapper.text()).toContain('完整')
    expect(wrapper.text()).toContain('发现断点')
  })

  it('hides notice when ExecutiveMetricsPanel receives source=live', async () => {
    vi.spyOn(metricsApi, 'fetchExecutiveMetrics').mockResolvedValue({
      source: 'live',
      dora: {
        deploy_frequency_per_week: 4.5,
        lead_time_hours: 12,
        change_failure_rate_pct: 2.1,
        mttr_minutes: 18,
        trend: [],
        status: 'live',
      },
      tier_sla: [],
      compliance: {
        unconfirmed_ssh_hosts: 0,
        overdue_password_users: 0,
        freeze_window_active: false,
        freeze_window_name: '',
        aam_audit_chain_ok: true,
        business_audit_chain_ok: true,
      },
    })

    const wrapper = mount(ExecutiveMetricsPanel)
    await flushPromises()
    expect(wrapper.find('[data-testid="exec-unconfigured-notice"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('4.5 次/周')
  })

  it('renders 6-stage release journey placeholder when unconfigured and live stages when present', async () => {
    const spy = vi.spyOn(metricsApi, 'fetchReleaseJourneys').mockResolvedValue({
      source: 'unconfigured',
      items: [],
      message: '未接入：/api/v1/metrics/release-journey',
    })

    const wrapper = mount(ReleaseJourneyTimeline, { props: { appCode: 'CBS' } })
    await flushPromises()
    expect(wrapper.findAll('.rj-node')).toHaveLength(6)
    expect(wrapper.get('[data-testid="rj-unconfigured-banner"]').text()).toContain('未接入')

    spy.mockResolvedValue({
      source: 'live',
      items: [
        {
          version_ref: 'v3.2.0',
          app_code: 'CBS',
          overall_status: 'blocked',
          stages: [
            {
              key: 'cr',
              label: '变更单 CR',
              status: 'passed',
              owner: 'chenyu',
              ref: 'CR-2026-0042',
              timestamp: '2026-12-19',
              summary: '已通过',
            },
            {
              key: 'build',
              label: '镜像构建',
              status: 'passed',
              owner: 'ci',
              ref: 'sha256:abc',
              timestamp: '2026-12-19',
              summary: '构建完成',
            },
            {
              key: 'qa_uat',
              label: 'QA / UAT 门禁',
              status: 'blocked',
              owner: 'zhoumin',
              ref: 'GATE-10',
              timestamp: '2026-12-19',
              summary: '存在 Critical 漏洞',
            },
            {
              key: 'audit',
              label: '合规审核',
              status: 'pending',
              owner: '待审核',
              ref: '—',
              timestamp: null,
              summary: '等待门禁',
            },
            {
              key: 'canary',
              label: '灰度发布',
              status: 'pending',
              owner: '待执行',
              ref: '—',
              timestamp: null,
              summary: '等待审批',
            },
            {
              key: 'prod_verify',
              label: '生产指标验证',
              status: 'pending',
              owner: '待校验',
              ref: '—',
              timestamp: null,
              summary: '等待发布',
            },
          ],
        },
      ],
    })
    await wrapper.setProps({ appCode: 'PCC' })
    await flushPromises()
    expect(wrapper.text()).toContain('CR-2026-0042')
    expect(wrapper.text()).toContain('已阻断')
  })
})
