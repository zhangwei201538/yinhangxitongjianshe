import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createApp } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { generateErrorTraceId, installGlobalErrorHandlers } from '@/appBootstrap'
import AuditChainStatusCard from '@/components/AuditChainStatusCard.vue'
import ChangeFreezeBanner from '@/components/ChangeFreezeBanner.vue'
import ComplianceAuditWorkbench from '@/components/compliance/ComplianceAuditWorkbench.vue'
import GlobalErrorFallback from '@/components/GlobalErrorFallback.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

describe('bank compliance components & error trace fallback', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  afterEach(() => {
    document.querySelectorAll('[data-testid="global-error-fallback"]').forEach((el) => el.remove())
    vi.restoreAllMocks()
  })

  it('AuditChainStatusCard displays unverified, ok, and broken states and emits verify', async () => {
    const wrapper = mount(AuditChainStatusCard, {
      props: { endpoint: '/api/v1/aam/audit/verify' },
    })
    expect(wrapper.get('[data-testid="audit-chain-status-badge"]').text()).toBe('未校验')
    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('verify')).toHaveLength(1)

    await wrapper.setProps({ result: { ok: true, checked: 42 } })
    expect(wrapper.get('[data-testid="audit-chain-status-badge"]').text()).toBe('链完整')
    expect(wrapper.text()).toContain('42')

    await wrapper.setProps({ result: { ok: false, checked: 10, first_break_id: 7, reason: 'hash mismatch' } })
    expect(wrapper.get('[data-testid="audit-chain-status-badge"]').text()).toBe('发现断点')
    expect(wrapper.text()).toContain('#7')
  })

  it('ChangeFreezeBanner renders nothing when inactive and shows window when active', async () => {
    const wrapper = mount(ChangeFreezeBanner, {
      props: { freezeWindow: null },
    })
    expect(wrapper.find('[data-testid="change-freeze-banner"]').exists()).toBe(false)

    await wrapper.setProps({
      freezeWindow: {
        active: true,
        name: '年终决算封板期',
        startsAt: '2026-12-30',
        endsAt: '2027-01-02',
      },
    })
    expect(wrapper.get('[data-testid="change-freeze-banner"]').text()).toContain('年终决算封板期')
  })

  it('generateErrorTraceId returns LOC-XXXXXXXX format and renders Vue GlobalErrorFallback actions', async () => {
    expect(generateErrorTraceId()).toMatch(/^LOC-[A-Z0-9]{6,8}$/)
    const pinia = createPinia()
    setActivePinia(pinia)
    const ui = useUiStore()
    vi.spyOn(console, 'error').mockImplementation(() => {})

    const app = createApp(() => {
      throw new Error('fallback boom')
    })
    const cleanup = installGlobalErrorHandlers(app, ui)
    app.mount(document.createElement('div'))

    const fallbackWrapper = mount(GlobalErrorFallback, { global: { plugins: [pinia] } })
    const fallback = fallbackWrapper.get('[data-testid="global-error-fallback"]')
    expect(fallback.text()).toMatch(/LOC-[A-Z0-9]{6,8}/)
    expect(fallback.text()).toContain('复制排障信息')
    expect(fallback.text()).toContain('返回首页')

    cleanup()
    await fallbackWrapper.vm.$nextTick()
    expect(fallbackWrapper.find('[data-testid="global-error-fallback"]').exists()).toBe(false)
    fallbackWrapper.unmount()
  })

  it('A-33 does not call regulatory preview when there are no major incidents and hides kick for auditor', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 2,
      username: 'auditor1',
      full_name: 'Auditor',
      role: 'viewer',
      triad_role: 'auditor',
      email: 'auditor@bank.local',
      is_active: true,
      last_login_at: null,
    }
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/pam/recordings')) return { items: [] }
      if (path === '/pam/sessions/active') {
        return {
          items: [
            {
              session_id: 'sess-1',
              username: 'ops1',
              hostname: 'prod-db-01',
              client_ip: '10.0.0.9',
              started_at: '2026-12-20T00:00:00Z',
            },
          ],
        }
      }
      if (path === '/itsm/incidents') return { items: [] }
      return {}
    })

    const wrapper = mount(ComplianceAuditWorkbench, { global: { plugins: [pinia] } })
    await flushPromises()

    expect(wrapper.text()).toContain('暂无重大故障报告，无法生成监管快报')
    expect(getSpy.mock.calls.some(([p]) => String(p).includes('regulatory-report'))).toBe(false)
    expect(wrapper.text()).toContain('ops1 @ prod-db-01')
    expect(wrapper.text()).toContain('仅系统管理员/安全保密员可强制下线在线会话')
    expect(wrapper.findAll('button').some((b) => b.text() === '强踢')).toBe(false)
    wrapper.unmount()
  })

  it('A-33 selects major incident for regulatory preview, allows admin kick, and exports .zip WORM archive', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: 'Admin',
      role: 'admin',
      triad_role: 'sys_admin',
      email: 'admin@bank.local',
      is_active: true,
      last_login_at: null,
    }
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')
    const downloadSpy = vi.spyOn(api, 'download').mockResolvedValueOnce(undefined)
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/pam/recordings')) return { items: [] }
      if (path === '/pam/sessions/active') {
        return {
          items: [
            {
              session_id: 'sess-9',
              username: 'ops2',
              hostname: 'prod-app-09',
              client_ip: '10.0.0.10',
              started_at: '2026-12-20T00:00:00Z',
            },
          ],
        }
      }
      if (path === '/itsm/incidents') {
        return {
          items: [
            { id: 101, incident_code: 'INC-101', title: '支付超时', severity: 'P1', status: 'open' },
            { id: 202, incident_code: 'INC-202', title: '清算延迟', severity: 'P1', status: 'reported' },
          ],
        }
      }
      if (path === '/compliance/major-incidents/101/regulatory-report') {
        return { content: '快报内容-101' }
      }
      if (path === '/compliance/major-incidents/202/regulatory-report') {
        return { content: '快报内容-202' }
      }
      return {}
    })

    const wrapper = mount(ComplianceAuditWorkbench, { global: { plugins: [pinia] } })
    await flushPromises()

    expect(getSpy).toHaveBeenCalledWith('/compliance/major-incidents/101/regulatory-report', expect.anything())
    expect(wrapper.text()).toContain('快报内容-101')
    expect(wrapper.findAll('button').some((b) => b.text() === '强踢')).toBe(true)

    const select = wrapper.get('[data-testid="regulatory-incident-select"]')
    await select.setValue('202')
    await flushPromises()
    expect(getSpy).toHaveBeenCalledWith('/compliance/major-incidents/202/regulatory-report', expect.anything())
    expect(wrapper.text()).toContain('快报内容-202')

    const exportBtn = wrapper.findAll('button').find((b) => b.text().includes('导出 WORM 归档'))
    await exportBtn!.trigger('click')
    await flushPromises()
    expect(downloadSpy).toHaveBeenCalledWith('/compliance/worm/export', 'worm-audit-archive.zip')
    expect(notifySpy).toHaveBeenCalledWith(expect.stringContaining('已发起下载'), 'info')
    wrapper.unmount()
  })
})
