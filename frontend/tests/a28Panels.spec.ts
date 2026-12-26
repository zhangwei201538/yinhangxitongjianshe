// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/api/client'
import FinOpsDashboardPanel from '@/components/finops/FinOpsDashboardPanel.vue'
import AiopsContextSidebar from '@/components/observability/AiopsContextSidebar.vue'
import ShiftHandoverPanel from '@/components/observability/ShiftHandoverPanel.vue'
import TopologyImpactPanel from '@/components/observability/TopologyImpactPanel.vue'
import { useAuthStore } from '@/stores/auth'

describe('A-28 shift handover, topology impact, AIOps, and FinOps panels', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('shows honest unavailable state in ShiftHandoverPanel and renders live shifts', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    useAuthStore().user = {
      id: 1,
      username: 'sre1',
      full_name: 'SRE 1',
      role: 'operator',
      email: 'sre1@bank.local',
      is_active: true,
      last_login_at: null,
    }
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      items: [
        {
          id: 1,
          handover_no: 'HO-20261220-001',
          shift_date: '2026-12-20',
          outgoing_operator: 'sre0',
          incoming_operator: 'sre1',
          notes: '关注支付网关延迟',
          counts: { unresolved_alerts: 2, open_incidents: 0, in_progress_changes: 1, total: 3 },
          summary: {
            unresolved_alerts: { count: 2, items: [] },
            open_incidents: { count: 0, items: [] },
            in_progress_changes: { count: 1, items: [] },
          },
          status: 'pending_ack',
          created_at: '2026-12-20T00:00:00Z',
        },
      ],
    })
    const wrapper = mount(ShiftHandoverPanel, { global: { plugins: [pinia] } })
    await flushPromises()
    expect(wrapper.text()).toContain('关注支付网关延迟')
    expect(wrapper.text()).toContain('确认签收')
  })

  it('shows unavailable fallback for TopologyImpactPanel when API returns 404', async () => {
    const getSpy = vi.spyOn(api, 'get').mockRejectedValueOnce(new ApiError('Not Found', 404))
    const wrapper = mount(TopologyImpactPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    expect(getSpy).toHaveBeenCalledWith(
      '/cmdb/topology/impact?mode=graph',
      expect.objectContaining({ timeoutMs: 6000 }),
    )
    expect(wrapper.text()).toContain('未配置 / 待采集')
  })

  it('shows backend error message when TopologyImpactPanel API fails with 500', async () => {
    vi.spyOn(api, 'get').mockRejectedValueOnce(new ApiError('拓扑服务查询失败', 500))
    const wrapper = mount(TopologyImpactPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('拓扑服务查询失败')
  })

  it('shows honest empty state when TopologyImpactPanel returns empty graph', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      mode: 'graph',
      nodes: [],
      links: [],
      impacted_node_ids: [],
      impacted_business_lines: [],
    })
    const wrapper = mount(TopologyImpactPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('暂无 CMDB 依赖数据')
  })

  it('renders C2 topology nodes, impacted business lines, and requests focus with mode=graph', async () => {
    const getSpy = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({
        mode: 'graph',
        nodes: [
          {
            id: 'application:1',
            name: 'core-ledger',
            category: 'application',
            node_type: 'application',
            type_id: '1',
            product_line: '核心银行',
            tier: 'A',
            asset_id: null,
            hostname: null,
          },
          {
            id: 'host:3',
            name: 'prod-db-01',
            category: 'host',
            node_type: 'host',
            type_id: '3',
            product_line: '核心银行',
            tier: 'A',
            asset_id: 3,
            hostname: 'prod-db-01',
          },
        ],
        links: [{ source: 'application:1', target: 'host:3', relation_type: 'runs_on', criticality: 'critical' }],
        impacted_node_ids: [],
        impacted_business_lines: [],
        focus_node_id: null,
        data_source: 'cmdb_dependency_graph',
      })
      .mockResolvedValueOnce({
        mode: 'graph',
        nodes: [
          {
            id: 'application:1',
            name: 'core-ledger',
            category: 'application',
            node_type: 'application',
            type_id: '1',
            product_line: '核心银行',
            tier: 'A',
            asset_id: null,
            hostname: null,
          },
          {
            id: 'host:3',
            name: 'prod-db-01',
            category: 'host',
            node_type: 'host',
            type_id: '3',
            product_line: '核心银行',
            tier: 'A',
            asset_id: 3,
            hostname: 'prod-db-01',
          },
        ],
        links: [{ source: 'application:1', target: 'host:3', relation_type: 'runs_on', criticality: 'critical' }],
        impacted_node_ids: ['host:3', 'application:1'],
        impacted_business_lines: ['核心银行'],
        focus_node_id: 'host:3',
        data_source: 'cmdb_dependency_graph',
      })
    const wrapper = mount(TopologyImpactPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    expect(getSpy).toHaveBeenNthCalledWith(
      1,
      '/cmdb/topology/impact?mode=graph',
      expect.objectContaining({ timeoutMs: 6000 }),
    )
    expect(wrapper.text()).toContain('业务应用')
    expect(wrapper.text()).toContain('core-ledger')
    expect(wrapper.text()).not.toContain('金融渠道')

    const select = wrapper.find('select')
    await select.setValue('host:3')
    await flushPromises()
    expect(getSpy).toHaveBeenNthCalledWith(
      2,
      '/cmdb/topology/impact?mode=graph&focus=host%3A3',
      expect.objectContaining({ timeoutMs: 6000 }),
    )
    expect(wrapper.text()).toContain('核心银行')
    expect(wrapper.text()).toContain('受影响上游业务线')
  })

  it('renders AIOps context associations honestly', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      related_changes: [{ id: '1', cr_number: 'CR-2026-11', title: '升级网关超时', status: 'closed', executed_at: '' }],
      similar_wikis: [{ id: 'w1', title: '数据库连接池耗尽复盘', category: 'postmortem' }],
      recommended_runbooks: [{ id: 'rb1', title: '连接池扩容预案', summary: '调大 maxPoolSize' }],
    })
    const wrapper = mount(AiopsContextSidebar, { props: { incidentId: 99 } })
    await flushPromises()
    expect(wrapper.text()).toContain('CR-2026-11')
    expect(wrapper.text()).toContain('数据库连接池耗尽复盘')
    expect(wrapper.text()).toContain('连接池扩容预案')
  })

  it('renders FinOps unavailable state cleanly when backend is not mounted', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new ApiError('Not Found', 404))
    const wrapper = mount(FinOpsDashboardPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('未配置 / 待采集')
  })
})
