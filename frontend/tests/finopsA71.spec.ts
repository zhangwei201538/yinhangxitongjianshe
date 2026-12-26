// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/api/client'
import { fetchFinOpsOverview } from '@/api/finops'
import FinOpsDashboardPanel from '@/components/finops/FinOpsDashboardPanel.vue'

const REAL_FORECAST_FIXTURE = {
  generated_at: '2026-12-24T05:00:00Z',
  status: 'ok',
  read_only: true,
  parameters: { horizon_hours: 24, lookback_hours: 168, warning_threshold: 75, critical_threshold: 90 },
  summary: {
    assets_total: 2,
    assets_with_any_forecast: 2,
    assets_without_forecast: 0,
    metrics_total: 6,
    metrics_forecast_ok: 6,
    metrics_insufficient_data: 0,
    high_water_alerts: 1,
    critical_alerts: 1,
  },
  high_water_alerts: [
    {
      asset_id: 101,
      hostname: 'cbs-core-01',
      resource: 'cpu',
      alert_level: 'critical',
      current_usage_pct: 84.5,
      projected_usage_pct: 93.2,
      projected_peak_pct: 93.2,
      thresholds: { warning: 75, critical: 90 },
      reason: '当前/预测峰值 93.20% 达到严重高水位阈值 90%',
    },
  ],
  items: [
    {
      asset_id: 101,
      hostname: 'cbs-core-01',
      status: 'ok',
      asset_status: 'online',
      applications: [{ id: 1, code: 'CBS', name: '核心账务系统', department: '零售金融部' }],
      metrics: {
        cpu: {
          status: 'ok',
          alert_level: 'critical',
          trend: 'rising',
          current_usage_pct: 84.5,
          projected_usage_pct: 93.2,
          projected_peak_pct: 93.2,
          reason: '当前/预测峰值 93.20% 达到严重高水位阈值 90%',
        },
        memory: {
          status: 'ok',
          alert_level: 'warning',
          trend: 'rising',
          current_usage_pct: 71.0,
          projected_usage_pct: 78.4,
          projected_peak_pct: 78.4,
          reason: '达到预警阈值',
        },
        disk: {
          status: 'ok',
          alert_level: 'ok',
          trend: 'stable',
          current_usage_pct: 52.0,
          projected_usage_pct: 53.0,
          projected_peak_pct: 53.0,
          reason: '',
        },
      },
    },
  ],
}

const REAL_ZOMBIE_FIXTURE = {
  generated_at: '2026-12-24T05:00:00Z',
  status: 'ok',
  read_only: true,
  summary: { assets_total: 2, assets_evaluated: 2, candidates: 1, insufficient_data: 0 },
  items: [
    {
      asset_id: 205,
      hostname: 'legacy-report-02',
      asset_status: 'online',
      region: 'bj-east',
      group_name: 'batch-pool',
      applications: [{ id: 7, code: 'RPT', name: '监管报表前置', department: '风控合规部' }],
      sample_count: 48,
      observed_span_hours: 168,
      avg_cpu_pct: 1.8,
      max_cpu_pct: 4.2,
      avg_memory_pct: 6.5,
      max_memory_pct: 9.1,
      matched_rule: '窗口内平均 CPU/内存与峰值 CPU/内存均不超过各自阈值，判定为低负载疑似僵尸资产',
      recommendation: '仅列入人工复核清单；确认业务绑定后再评估回收。',
    },
  ],
  insufficient_data: [],
}

const REAL_COST_FIXTURE = {
  generated_at: '2026-12-24T05:00:00Z',
  status: 'ok',
  read_only: true,
  estimated: true,
  actual_billing: false,
  currency: 'CNY',
  pricing: { source: 'caller_supplied_parameters', complete: true, rates: {}, missing: [] },
  summary: {
    assets_total: 2,
    assets_bound: 2,
    assets_unbound: 0,
    estimated_monthly_cost: 12500,
    allocated_to_departments_monthly_cost: 12500,
    unallocated_monthly_cost: 0,
  },
  by_department: [
    {
      department: '零售金融部',
      asset_ids: [101],
      asset_count: 1,
      application_count: 1,
      applications: [{ id: 1, code: 'CBS', name: '核心账务系统' }],
      allocated_resources: { cpu_cores: 32, memory_gb: 128, disk_gb: 2000 },
      capacity_incomplete: false,
      estimated_monthly_cost: 9000,
      cost_status: 'ok',
    },
    {
      department: '风控合规部',
      asset_ids: [205],
      asset_count: 1,
      application_count: 1,
      applications: [{ id: 7, code: 'RPT', name: '监管报表前置' }],
      allocated_resources: { cpu_cores: 8, memory_gb: 32, disk_gb: 500 },
      capacity_incomplete: false,
      estimated_monthly_cost: 3500,
      cost_status: 'ok',
    },
  ],
  by_application: [
    {
      application_id: 1,
      code: 'CBS',
      name: '核心账务系统',
      department: '零售金融部',
      asset_ids: [101],
      asset_count: 1,
      allocated_resources: { cpu_cores: 32, memory_gb: 128, disk_gb: 2000 },
      capacity_incomplete: false,
      estimated_monthly_cost: 9000,
      cost_status: 'ok',
    },
  ],
  unallocated: {
    asset_ids: [],
    asset_count: 0,
    allocated_resources: { cpu_cores: 0, memory_gb: 0, disk_gb: 0 },
    capacity_incomplete: false,
    estimated_monthly_cost: 0,
    cost_status: 'ok',
  },
}

describe('A-71 FinOps canonical backend response mapping', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('maps real backend forecast items/high_water_alerts, zombie asset_id/applications/matched_rule, and cost by_department/by_application', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/finops/capacity/forecast') return REAL_FORECAST_FIXTURE
      if (path === '/finops/zombie-assets') return REAL_ZOMBIE_FIXTURE
      if (path === '/finops/cost-allocation') return REAL_COST_FIXTURE
      throw new Error(`Unexpected GET ${path}`)
    })

    const res = await fetchFinOpsOverview()
    expect(res.source).toBe('live')
    expect(res.capacity_points).toHaveLength(1)
    expect(res.capacity_points[0]).toMatchObject({
      asset_id: 101,
      hostname: 'cbs-core-01',
      cpu_pct: 84.5,
      mem_pct: 71.0,
      forecast_pct: 93.2,
    })
    expect(res.scaling_suggestions).toHaveLength(1)
    expect(res.scaling_suggestions[0]).toMatchObject({
      asset_id: 101,
      hostname: 'cbs-core-01',
      resource: 'cpu',
      alert_level: 'critical',
    })
    expect(res.idle_assets).toHaveLength(1)
    expect(res.idle_assets[0]).toMatchObject({
      asset_id: 205,
      hostname: 'legacy-report-02',
      avg_cpu_pct: 1.8,
      matched_rule: expect.stringContaining('疑似僵尸资产'),
    })
    expect(res.idle_assets[0].applications.map((a) => a.code)).toContain('RPT')
    expect(res.cost_allocation).toHaveLength(2)
    expect(res.cost_allocation[0]).toMatchObject({
      business_line: '零售金融部',
      monthly_cost: 9000,
    })
    expect(res.cost_by_application).toHaveLength(1)
    expect(res.cost_by_application[0].code).toBe('CBS')

    const wrapper = mount(FinOpsDashboardPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('cbs-core-01')
    expect(text).toContain('93.20%')
    expect(text).toContain('legacy-report-02')
    expect(text).toContain('监管报表前置')
    expect(text).toContain('疑似僵尸资产')
    expect(text).toContain('零售金融部')
    expect(text).toContain('核心账务系统')
    expect(text).not.toContain('暂无容量时序样本')
    expect(text).not.toContain('暂无扩容建议')
    expect(text).not.toContain('未检出闲置资产')
    expect(text).not.toContain('暂无成本分摊明细')
    wrapper.unmount()
  })

  it('distinguishes backend errors and schema mismatch from genuine empty data instead of showing fake live empty states', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/finops/capacity/forecast') return { unexpected_payload: true }
      if (path === '/finops/zombie-assets') throw new ApiError('僵尸资产分析服务 503', 503)
      if (path === '/finops/cost-allocation')
        return { status: 'insufficient_pricing', by_department: [], by_application: [] }
      throw new Error(`Unexpected GET ${path}`)
    })

    const wrapper = mount(FinOpsDashboardPanel, { global: { stubs: { ChartPanel: true } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="finops-forecast-error"]').text()).toContain('结构异常')
    expect(wrapper.get('[data-testid="finops-zombie-error"]').text()).toContain('503')
    expect(wrapper.text()).not.toContain('未检出闲置资产')
    wrapper.unmount()
  })
})
