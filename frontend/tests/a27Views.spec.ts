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
          items: [
            {
              id: 's1',
              product_line: '手机银行',
              service_name: '移动支付网关',
              status: 'healthy',
              sla_30d_pct: 99.985,
              summary: '运行平稳',
            },
          ],
        }
      }
      if (path === '/portal/maintenance-windows') return { items: [] }
      return {
        items: [
          {
            id: 'r1',
            title: '核心发版窗口申请',
            request_type: 'release_window',
            product_line: '手机银行',
            status: 'approving',
            current_stage_index: 1,
            stages: ['已提交', 'CAB 审批', '已排期', '已完成'],
            requester: 'biz1',
            created_at: '2026-12-20T00:00:00Z',
          },
        ],
      }
    })

    const wrapper = mount(ServicePortalView)
    await flushPromises()
    expect(wrapper.text()).toContain('移动支付网关')
    expect(wrapper.text()).toContain('99.985%')
    expect(wrapper.text()).toContain('CAB 审批')
  })

  it('shows RTO/RPO metrics and drill timer in DrBcmPanel', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/dr-bcm/targets') {
        return {
          items: [
            {
              id: 'sys1',
              system_code: 'CORE',
              system_name: '核心账务系统',
              tier: 'core',
              rto_target_min: 30,
              rto_actual_min: 18,
              rpo_target_min: 5,
              rpo_actual_min: 2,
              last_drill_at: '2026-12-01',
              status: 'compliant',
            },
          ],
        }
      }
      return {
        runbook_steps: [{ id: 'st1', title: '切换 DNS 流量', owner: 'netops', status: 'pending' }],
      }
    })
    const wrapper = mount(DrBcmPanel)
    await flushPromises()
    expect(wrapper.text()).toContain('核心账务系统')
    expect(wrapper.text()).toContain('18 分钟')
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
      role: 'operator',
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
