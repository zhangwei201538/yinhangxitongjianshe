// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import AlertDrawer from '@/components/AlertDrawer.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/api/client', () => ({ api: { post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isOperator: true }) }))
vi.mock('@/stores/system', () => ({
  useSystemStore: () => ({ overview: { firing_alerts: [] }, loadOverview: vi.fn() }),
}))
vi.mock('@/stores/ui', () => ({ useUiStore: () => ({ notify: vi.fn() }) }))

describe('AlertDrawer layers and dismissal', () => {
  it('sits below modals, focuses itself on open and closes on outside click', async () => {
    const wrapper = mount(AlertDrawer, { props: { open: true }, attachTo: document.body })
    await flushPromises()

    const drawer = wrapper.find('[role="region"]')
    expect(drawer.classes()).toContain('z-40')
    expect(drawer.classes()).not.toContain('z-[60]')

    // Focus moves into the drawer container so Escape and actions work immediately.
    expect(document.activeElement).toBe(drawer.element)

    await wrapper.find('.z-30').trigger('mousedown')
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
    document.body.innerHTML = ''
  })

  it('renders nothing while closed', async () => {
    const wrapper = mount(AlertDrawer, { props: { open: false } })
    await flushPromises()
    expect(wrapper.find('[role="region"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
