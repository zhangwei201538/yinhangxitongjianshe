// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/api/client'
import ComplianceAuditWorkbench from '@/components/compliance/ComplianceAuditWorkbench.vue'
import DrBcmPanel from '@/components/dr/DrBcmPanel.vue'
import { useAuthStore } from '@/stores/auth'
import ServicePortalView from '@/views/ServicePortalView.vue'

describe('A-27 Service Portal, DR/BCM, and Compliance Audit Workbench', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('shows honest unavailable state in ServicePortalView when backend endpoints are missing', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new ApiError('Not Found', 404))
    const wrapper = mount(ServicePortalView)
    await flushPromises()
    expect(wrapper.text()).toContain('未配置 / 待采集')
  })

  it('renders product-line health and logistics tracker when portal returns live data', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/portal/status-page') {
        return {
          generated_at: '2026-12-20T00:00:00Z',
          product_lines: [
            {
              product_line: '手机银行',
              health: 'green',
              system_tiers: [
                {
                  tier: 'A',
                  tier_label: '核心系统',
                  health: 'green',
                  applications: [
                    {
                      id: 1,
                      code: 'MBANK-PAY',
                      name: '移动支付网关',
                      product_line: '手机银行',
                      health: 'green',
                      health_label: '正常',
                      health_reasons: [],
                    },
                  ],
                  sla: { target_sla_pct: 99.99, actual_sla_pct: 99.985, status: 'live', data_available: true },
                },
              ],
            },
          ],
        }
      }
      if (path === '/portal/maintenance-windows') return { items: [] }
      return {
        items: [
          {
            id: 1,
            request_no: 'SR-RELW-20261220-001',
            title: '核心发版窗口申请',
            request_type: 'release_window',
            request_type_label: '发布窗口申请',
            application_name: '移动支付网关',
            status: 'in_progress',
            requester_username: 'biz1',
            progress: [
              { id: 1, node_key: 'submitted', sequence: 1, name: '提交申请', status: 'completed' },
              { id: 2, node_key: 'triage', sequence: 2, name: '窗口冲突与变更审核', status: 'in_progress' },
            ],
            created_at: '2026-12-20T00:00:00Z',
          },
        ],
      }
    })

    const wrapper = mount(ServicePortalView)
    await flushPromises()
    expect(wrapper.text()).toContain('移动支付网关')
    expect(wrapper.text()).toContain('99.985%')
    expect(wrapper.text()).toContain('窗口冲突与变更审核')
  })

  it('shows RTO/RPO metrics and drill timer in DrBcmPanel', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/dr-bcm/targets') {
        return {
          items: [
            {
              id: 1,
              code: 'CORE',
              application: 'core-ledger',
              application_name: '核心账务系统',
              system_tier: 'A',
              system_tier_label: '核心',
              rto_seconds: 1800,
              rpo_seconds: 300,
              last_drill_at: '2026-12-01',
              last_drill_status: 'passed',
              last_drill_passed: true,
            },
          ],
        }
      }
      if (path === '/dr-bcm/runbooks') {
        return {
          items: [
            {
              id: 10,
              code: 'RB-1',
              name: '切换手册',
              target_id: 1,
              steps: [{ name: '切换 DNS 流量', executor_role: 'netops' }],
            },
          ],
        }
      }
      return { items: [] }
    })
    const wrapper = mount(DrBcmPanel)
    await flushPromises()
    expect(wrapper.text()).toContain('核心账务系统')
    expect(wrapper.text()).toContain('1800 秒')
    expect(wrapper.get('[data-testid="dr-bcm-timer"]').text()).toContain('00:00')
  })

  it('strictly blocks viewer role from ComplianceAuditWorkbench', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'viewer1',
      full_name: '观察员',
      role: 'viewer',
      triad_role: 'viewer',
      email: 'v@bank.local',
      is_active: true,
      last_login_at: null,
    }
    const getSpy = vi.spyOn(api, 'get')
    const wrapper = mount(ComplianceAuditWorkbench, { global: { plugins: [pinia] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="audit-workbench-forbidden"]').exists()).toBe(true)
    expect(getSpy).not.toHaveBeenCalled()
  })

  it('grants auditor role access to ComplianceAuditWorkbench', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 2,
      username: 'aud1',
      full_name: '审计员',
      role: 'auditor',
      triad_role: 'auditor',
      email: 'aud@bank.local',
      is_active: true,
      last_login_at: null,
    }
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], content: '快报正常' })
    const wrapper = mount(ComplianceAuditWorkbench, { global: { plugins: [pinia] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="audit-workbench-forbidden"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('SSH 会话录像检索与回放')
  })
})
