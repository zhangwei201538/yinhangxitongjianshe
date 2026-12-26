// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { api } from '@/api/client'
import * as itsmApi from '@/api/itsm'
import BankOpsShell from '@/components/BankOpsShell.vue'
import BankSubsystemShell from '@/components/BankSubsystemShell.vue'
import ChangePasswordModal from '@/components/ChangePasswordModal.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'

const sampleUser = {
  id: 1,
  username: 'alice',
  full_name: 'Alice',
  email: 'alice@bank.local',
  role: 'operator' as const,
  is_active: true,
  last_login_at: null,
}

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  })
}

describe('A-52 change-password entry in both subsystem shells', () => {
  let assignSpy: ReturnType<typeof vi.fn>

  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(itsmApi, 'fetchInboxUnreadCount').mockResolvedValue({
      unread_count: 0,
      p1_unclaimed_count: 0,
      source: 'live',
    })
    assignSpy = vi.fn()
    Object.defineProperty(window, 'location', {
      writable: true,
      value: { ...window.location, origin: 'http://dev.localhost:8182', pathname: '/', search: '', assign: assignSpy },
    })
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('BankSubsystemShell opens ChangePasswordModal from user menu and clears session on saved', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = sampleUser
    auth.aamEnabled = false
    const appContext = useAppContextStore()
    appContext.selectedAppId = 42
    const resetSpy = vi.spyOn(appContext, 'reset')
    const logoutSpy = vi.spyOn(auth, 'logout').mockResolvedValue()

    const postSpy = vi.spyOn(api, 'post').mockResolvedValueOnce({ status: 'ok' })
    const router = makeRouter()
    const pushSpy = vi.spyOn(router, 'push')

    const wrapper = mount(BankSubsystemShell, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
      props: {
        systemName: '应用与研发交付中心',
        systemCode: 'DEV-HUB',
        brandMark: 'D',
        tabs: [{ id: 'apps', label: '应用档案' }],
        activeTab: 'apps',
        sidebarTitle: '应用',
        sidebarItems: [],
      },
    })

    await wrapper.get('.bank-user-btn').trigger('click')
    const menuItem = wrapper.get('[data-testid="bank-menu-change-password"]')
    expect(menuItem.text()).toContain('修改密码')
    await menuItem.trigger('click')
    await flushPromises()

    expect(wrapper.findComponent(ChangePasswordModal).exists()).toBe(true)

    await wrapper.get('#cp-old').setValue('OldPass123!')
    await wrapper.get('#cp-new').setValue('NewPass456!')
    await wrapper.get('#cp-confirm').setValue('NewPass456!')
    await wrapper.get('[role="dialog"] form').trigger('submit.prevent')
    await flushPromises()

    expect(postSpy).toHaveBeenCalledWith('/auth/change-password', {
      old_password: 'OldPass123!',
      new_password: 'NewPass456!',
    })
    expect(logoutSpy).toHaveBeenCalledTimes(1)
    expect(resetSpy).toHaveBeenCalled()
    expect(pushSpy).not.toHaveBeenCalledWith('/login')
    expect(assignSpy).toHaveBeenCalledWith('http://aam.localhost:8181/login')
    expect(wrapper.findComponent(ChangePasswordModal).exists()).toBe(false)
    wrapper.unmount()
  })

  it('BankOpsShell opens ChangePasswordModal from account menu and redirects to AAM logout on saved when SSO enabled', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = sampleUser
    auth.aamEnabled = true
    const appContext = useAppContextStore()
    const resetSpy = vi.spyOn(appContext, 'reset')
    const logoutSpy = vi.spyOn(auth, 'logout').mockResolvedValue()

    const router = makeRouter()
    const pushSpy = vi.spyOn(router, 'push')

    const wrapper = mount(BankOpsShell, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
      props: {
        systemCode: 'INFRA-OPS',
        systemName: '基础设施与运维中心',
        systemEn: 'INFRA',
        systemTag: '受控域',
        tabs: [{ id: 'cmdb', label: 'CMDB' }],
        activeTab: 'cmdb',
        sidebarLabel: '集群',
        sidebarItems: [],
      },
    })

    await wrapper.get('[data-testid="bank-account-btn"]').trigger('click')
    const menuItem = wrapper.get('[data-testid="bank-account-change-password"]')
    expect(menuItem.text()).toContain('修改密码')
    await menuItem.trigger('click')
    await flushPromises()

    const modal = wrapper.findComponent(ChangePasswordModal)
    expect(modal.exists()).toBe(true)

    modal.vm.$emit('saved')
    await flushPromises()

    expect(logoutSpy).toHaveBeenCalledTimes(1)
    expect(resetSpy).toHaveBeenCalled()
    expect(pushSpy).not.toHaveBeenCalledWith('/login')
    expect(assignSpy).toHaveBeenCalledWith(
      `http://aam.localhost:8181/oauth/logout?post_logout_redirect_uri=${encodeURIComponent('http://dev.localhost:8182/')}`,
    )
    expect(wrapper.findComponent(ChangePasswordModal).exists()).toBe(false)
    wrapper.unmount()
  })
})
