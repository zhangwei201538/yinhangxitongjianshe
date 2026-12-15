// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AppSidebar from '@/components/AppSidebar.vue'
import { useAuthStore } from '@/stores/auth'
import type { User } from '@/api/types'

vi.mock('vue-router', () => ({ useRoute: () => ({ path: '/dashboard' }) }))

type MediaListener = (event: { matches: boolean }) => void

const mediaListeners = new Set<MediaListener>()
let mediaMatches = false

function installMatchMedia(initial: boolean): void {
  mediaMatches = initial
  mediaListeners.clear()
  const query = {
    get matches() {
      return mediaMatches
    },
    media: '(min-width: 1024px)',
    onchange: null,
    addEventListener: (_type: string, listener: MediaListener) => mediaListeners.add(listener),
    removeEventListener: (_type: string, listener: MediaListener) => mediaListeners.delete(listener),
    addListener: (listener: MediaListener) => mediaListeners.add(listener),
    removeListener: (listener: MediaListener) => mediaListeners.delete(listener),
    dispatchEvent: () => true,
  }
  vi.stubGlobal('matchMedia', vi.fn(() => query))
}

function emitBreakpoint(matches: boolean): void {
  mediaMatches = matches
  for (const listener of mediaListeners) listener({ matches })
}

const adminUser: User = {
  id: 1,
  username: 'admin',
  full_name: 'Admin',
  role: 'admin',
  email: 'admin@example.test',
  is_active: true,
  last_login_at: null,
}

async function mountSidebar(open: boolean) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().user = adminUser
  const wrapper = mount(AppSidebar, {
    props: { open },
    global: {
      plugins: [pinia],
      stubs: { RouterLink: { template: '<a href="#"><slot /></a>' } },
    },
  })
  // onMounted 里读取 matchMedia 后才决定桌面/移动端属性。
  await nextTick()
  return wrapper
}

afterEach(() => {
  vi.unstubAllGlobals()
  mediaListeners.clear()
})

describe('AppSidebar breakpoint-aware accessibility', () => {
  it('keeps the permanently visible desktop sidebar interactive', async () => {
    installMatchMedia(true)
    const wrapper = await mountSidebar(false)
    const aside = wrapper.get('aside')

    expect(aside.attributes('inert')).toBeUndefined()
    expect(aside.attributes('aria-hidden')).toBeUndefined()
    wrapper.unmount()
  })

  it('hides the closed mobile drawer from focus and screen readers', async () => {
    installMatchMedia(false)
    const wrapper = await mountSidebar(false)
    const aside = wrapper.get('aside')

    expect(aside.attributes('inert')).toBeDefined()
    expect(aside.attributes('aria-hidden')).toBe('true')
    wrapper.unmount()
  })

  it('reveals the mobile drawer when opened', async () => {
    installMatchMedia(false)
    const wrapper = await mountSidebar(true)
    const aside = wrapper.get('aside')

    expect(aside.attributes('inert')).toBeUndefined()
    expect(aside.attributes('aria-hidden')).toBeUndefined()
    wrapper.unmount()
  })

  it('re-enables the sidebar when the viewport crosses into desktop width', async () => {
    installMatchMedia(false)
    const wrapper = await mountSidebar(false)
    expect(wrapper.get('aside').attributes('inert')).toBeDefined()

    emitBreakpoint(true)
    await nextTick()
    expect(wrapper.get('aside').attributes('inert')).toBeUndefined()
    expect(wrapper.get('aside').attributes('aria-hidden')).toBeUndefined()
    wrapper.unmount()
  })

  it('removes the breakpoint listener on unmount', async () => {
    installMatchMedia(false)
    const wrapper = await mountSidebar(false)
    expect(mediaListeners.size).toBe(1)

    wrapper.unmount()
    expect(mediaListeners.size).toBe(0)
  })
})
