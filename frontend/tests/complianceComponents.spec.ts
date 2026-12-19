import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createApp, defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { generateErrorTraceId, installGlobalErrorHandlers } from '@/appBootstrap'
import AuditChainStatusCard from '@/components/AuditChainStatusCard.vue'
import ChangeFreezeBanner from '@/components/ChangeFreezeBanner.vue'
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

  it('generateErrorTraceId returns ERR-XXXXXX format and renders fallback actions', () => {
    expect(generateErrorTraceId()).toMatch(/^ERR-[A-Z0-9]{6}$/)
    const ui = useUiStore()
    vi.spyOn(console, 'error').mockImplementation(() => {})

    const Broken = defineComponent({
      setup() {
        throw new Error('fallback boom')
      },
      render() {
        return h('div')
      },
    })
    const app = createApp(Broken)
    const cleanup = installGlobalErrorHandlers(app, ui)
    app.mount(document.createElement('div'))

    const fallback = document.querySelector('[data-testid="global-error-fallback"]')
    expect(fallback).not.toBeNull()
    expect(fallback?.textContent).toMatch(/ERR-[A-Z0-9]{6}/)
    expect(fallback?.textContent).toContain('复制排障信息')
    expect(fallback?.textContent).toContain('返回首页')

    cleanup()
    expect(document.querySelector('[data-testid="global-error-fallback"]')).toBeNull()
  })
})
