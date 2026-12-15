// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import { NAV_ITEMS } from '@/navigation'
import { safeNextPath } from '@/utils/auth'
import { useAuthStore } from '@/stores/auth'
import LoginView from '@/views/LoginView.vue'

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}))

describe('release-audit navigation', () => {
  it('exposes six independent release-audit pages in the release group', () => {
    const release = NAV_ITEMS.filter((item) => item.group === 'release')
    expect(release.map((item) => item.to)).toEqual([
      '/release-audit/pipelines',
      '/release-audit/standard-pipelines',
      '/release-audit/batch-deploy',
      '/release-audit/assets',
      '/release-audit/audit',
      '/release-audit/history',
      '/release-audit/knowledge',
      '/release-audit/settings',
    ])
    expect(release.find((item) => item.id === 'release-settings')?.minRole).toBe('admin')
    expect(release.find((item) => item.id === 'release-audit')?.minRole).toBe('viewer')
  })
})

describe('safeNextPath', () => {
  it('allows same-origin paths and rejects scheme-relative or backslash tricks', () => {
    expect(safeNextPath('/release-audit/assets?category=kafka')).toBe('/release-audit/assets?category=kafka')
    expect(safeNextPath('//evil.example/steal')).toBe('/dashboard')
    expect(safeNextPath('/\\evil.example')).toBe('/dashboard')
    expect(safeNextPath('https://evil.example')).toBe('/dashboard')
    expect(safeNextPath(null)).toBe('/dashboard')
  })
})

describe('LoginView AAM entry', () => {
  it('hides local password form and shows AAM login when AAM is required', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.aamEnabled = true
    auth.aamRequired = true
    auth.localLoginEnabled = false
    auth.aamProviderName = '集团 AAM'
    const wrapper = mount(LoginView)
    await wrapper.vm.$nextTick()
    expect(wrapper.get('[data-testid="aam-login"]').text()).toContain('集团 AAM')
    expect(wrapper.find('#login-username').exists()).toBe(false)
    expect(wrapper.text()).toContain('本地口令登录已停用')
    wrapper.unmount()
  })

  it('keeps local login and offers AAM as an optional alternative', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.aamEnabled = true
    auth.aamRequired = false
    auth.localLoginEnabled = true
    const wrapper = mount(LoginView)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('#login-username').exists()).toBe(true)
    expect(wrapper.find('[data-testid="aam-login"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
