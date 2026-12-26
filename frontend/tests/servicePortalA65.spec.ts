// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import ServicePortalView from '@/views/ServicePortalView.vue'

const REAL_STATUS_PAGE_FIXTURE = {
  generated_at: '2026-12-24T04:00:00Z',
  overall_health: 'yellow',
  summary: {
    overall_health: 'yellow',
    overall_health_label: '关注',
    applications_total: 2,
    product_lines_total: 1,
    groups_total: 1,
    green_groups: 0,
    yellow_groups: 1,
    red_groups: 0,
    active_p1_incidents: 0,
    active_p2_incidents: 1,
    active_p1_p2_incidents: 1,
    unresolved_alerts: 1,
  },
  product_lines: [
    {
      product_line: '零售金融',
      department: '零售金融',
      health: 'yellow',
      status: 'yellow',
      health_label: '关注',
      application_count: 2,
      system_tiers: [
        {
          tier: 'A',
          tier_label: '核心系统',
          health: 'yellow',
          status: 'yellow',
          health_label: '关注',
          application_count: 2,
          applications: [
            {
              id: 11,
              code: 'CBS-CORE',
              name: '核心账务系统',
              tier: 'A',
              tier_label: '核心系统',
              product_line: '零售金融',
              health: 'green',
              health_label: '正常',
              health_reasons: [],
            },
            {
              id: 12,
              code: 'MBANK-PAY',
              name: '移动支付网关',
              tier: 'A',
              tier_label: '核心系统',
              product_line: '零售金融',
              health: 'red',
              health_label: '故障',
              health_reasons: [{ kind: 'incident', severity: 'P1', ref: 'INC-2026-009', message: '支付渠道超时' }],
            },
          ],
          sla: {
            tier: 'A',
            window_days: 30,
            target_sla_pct: 99.99,
            actual_sla_pct: null,
            status: 'unconfigured',
            data_available: false,
            reason: '未接入 SLA 指标采集源',
          },
        },
      ],
      sla: {
        tier: null,
        window_days: 30,
        target_sla_pct: null,
        actual_sla_pct: null,
        status: 'unconfigured',
        data_available: false,
        reason: '未接入 SLA 指标采集源',
      },
    },
  ],
  active_incidents: [],
  sla: {
    window_days: 30,
    targets_pct: { A: 99.99, B: 99.9, C: 99.5 },
    actual_sla_pct: null,
    status: 'unconfigured',
    data_available: false,
    reason: '未接入 SLA 指标采集源',
  },
}

const REAL_MAINTENANCE_FIXTURE = {
  items: [
    {
      id: 7,
      code: 'MW-20261224-AAA111',
      title: '核心库补丁窗口',
      description: '安全补丁升级',
      maintenance_type: 'planned_maintenance',
      starts_at: '2026-12-28T01:00:00Z',
      ends_at: '2026-12-28T03:00:00Z',
      duration_minutes: 120,
      affected_applications: ['CBS-CORE'],
      affected_channels: ['手机银行', '网银'],
      impact_level: 'high',
      announcement: '窗口期短暂切换',
      status: 'scheduled',
    },
  ],
  total: 1,
}

const REAL_REQUESTS_FIXTURE = {
  items: [
    {
      id: 21,
      request_no: 'SR-ENV-20261224-112233',
      request_type: 'environment',
      request_type_label: '环境申请',
      title: '核心压测环境申请',
      reason: '年终大促性能压测',
      application_id: 11,
      application_code: 'CBS-CORE',
      application_name: '核心账务系统',
      environment: 'preprod',
      permission_name: '',
      planned_start: null,
      planned_end: null,
      priority: 'high',
      status: 'in_progress',
      requester_username: 'alice',
      requester_role: 'operator',
      progress: [
        { id: 101, node_key: 'submitted', sequence: 1, name: '提交申请', status: 'completed', actor_username: 'alice' },
        { id: 102, node_key: 'triage', sequence: 2, name: '服务台受理', status: 'in_progress', actor_username: 'ops1' },
        { id: 103, node_key: 'provision', sequence: 3, name: '环境交付与验证', status: 'pending', actor_username: '' },
        { id: 104, node_key: 'confirm', sequence: 4, name: '申请人验收归档', status: 'pending', actor_username: '' },
      ],
      current_node_id: 102,
      current_node_key: 'triage',
      created_at: '2026-12-24T03:00:00Z',
    },
  ],
  total: 1,
}

describe('A-65 Service Portal canonical DTO mapping and strict form payloads', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }
  })

  function mockLivePortal() {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/portal/status-page') return REAL_STATUS_PAGE_FIXTURE
      if (path === '/portal/maintenance-windows') return REAL_MAINTENANCE_FIXTURE
      if (path === '/portal/service-requests') return REAL_REQUESTS_FIXTURE
      return { items: [] }
    })
  }

  it('renders canonical status-page apps, red/yellow/green health, nested SLA, maintenance channels, and request progress', async () => {
    mockLivePortal()
    const wrapper = mount(ServicePortalView)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('核心账务系统')
    expect(text).toContain('移动支付网关')
    expect(text).toContain('零售金融')
    expect(text).toContain('支付渠道超时')
    expect(text).toContain('99.99%')
    expect(text).toContain('未接入 SLA 指标采集源')

    // Maintenance window uses affected_channels / affected_applications
    expect(text).toContain('核心库补丁窗口')
    expect(text).toContain('手机银行')
    expect(text).toContain('CBS-CORE')

    // Service requests use application_name, requester_username, and progress nodes
    expect(text).toContain('SR-ENV-20261224-112233')
    expect(text).toContain('核心压测环境申请')
    expect(text).toContain('alice')
    expect(text).toContain('提交申请')
    expect(text).toContain('服务台受理')
    expect(text).toContain('环境交付与验证')
    expect(text).toContain('申请人验收归档')
    wrapper.unmount()
  })

  it('submits strict canonical payloads for environment, permission, and release_window without extra forbidden fields', async () => {
    mockLivePortal()
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue(REAL_REQUESTS_FIXTURE.items[0])
    const wrapper = mount(ServicePortalView)
    await flushPromises()

    // 1. environment request
    await wrapper.get('[data-testid="portal-req-type"]').setValue('environment')
    await wrapper.get('[data-testid="portal-req-app-code"]').setValue('CBS-CORE')
    await wrapper.get('[data-testid="portal-req-env"]').setValue('preprod')
    await wrapper.get('[data-testid="portal-req-title"]').setValue('预发环境扩容')
    await wrapper.get('[data-testid="portal-req-reason"]').setValue('满足季度联调与压测需求')
    await wrapper.get('[data-testid="portal-req-form"]').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenNthCalledWith(1, '/portal/service-requests', {
      request_type: 'environment',
      title: '预发环境扩容',
      reason: '满足季度联调与压测需求',
      application_code: 'CBS-CORE',
      environment: 'preprod',
      priority: 'medium',
    })
    const envPayload = postSpy.mock.calls[0][1] as Record<string, unknown>
    expect(envPayload).not.toHaveProperty('product_line')
    expect(envPayload).not.toHaveProperty('detail')
    expect(envPayload).not.toHaveProperty('permission_name')
    expect(envPayload).not.toHaveProperty('planned_start')
    expect(envPayload).not.toHaveProperty('planned_end')

    // 2. permission request
    await wrapper.get('[data-testid="portal-req-type"]').setValue('permission')
    await wrapper.get('[data-testid="portal-req-app-code"]').setValue('CBS-CORE')
    await wrapper.get('[data-testid="portal-req-permission"]').setValue('deploy:preprod')
    await wrapper.get('[data-testid="portal-req-title"]').setValue('申请预发部署权限')
    await wrapper.get('[data-testid="portal-req-reason"]').setValue('值班发布需要临时部署权限')
    await wrapper.get('[data-testid="portal-req-form"]').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenNthCalledWith(
      2,
      '/portal/service-requests',
      expect.objectContaining({
        request_type: 'permission',
        title: '申请预发部署权限',
        reason: '值班发布需要临时部署权限',
        application_code: 'CBS-CORE',
        permission_name: 'deploy:preprod',
        priority: 'medium',
      }),
    )
    const permPayload = postSpy.mock.calls[1][1] as Record<string, unknown>
    expect(permPayload).not.toHaveProperty('product_line')
    expect(permPayload).not.toHaveProperty('detail')
    expect(permPayload).not.toHaveProperty('planned_start')
    expect(permPayload).not.toHaveProperty('planned_end')

    // 3. release_window request
    await wrapper.get('[data-testid="portal-req-type"]').setValue('release_window')
    await wrapper.get('[data-testid="portal-req-app-code"]').setValue('MBANK-PAY')
    await wrapper.get('[data-testid="portal-req-env"]').setValue('prod')
    await wrapper.get('[data-testid="portal-req-planned-start"]').setValue('2026-12-29T01:00')
    await wrapper.get('[data-testid="portal-req-planned-end"]').setValue('2026-12-29T03:00')
    await wrapper.get('[data-testid="portal-req-title"]').setValue('支付网关投产窗口')
    await wrapper.get('[data-testid="portal-req-reason"]').setValue('双活切换窗口预留')
    await wrapper.get('[data-testid="portal-req-form"]').trigger('submit')
    await flushPromises()

    const relPayload = postSpy.mock.calls[2][1] as Record<string, unknown>
    expect(relPayload.request_type).toBe('release_window')
    expect(relPayload.environment).toBe('prod')
    expect(relPayload.application_code).toBe('MBANK-PAY')
    expect(relPayload.reason).toBe('双活切换窗口预留')
    expect(typeof relPayload.planned_start).toBe('string')
    expect(typeof relPayload.planned_end).toBe('string')
    expect(relPayload).not.toHaveProperty('permission_name')
    expect(relPayload).not.toHaveProperty('product_line')
    expect(relPayload).not.toHaveProperty('detail')
    wrapper.unmount()
  })
})
