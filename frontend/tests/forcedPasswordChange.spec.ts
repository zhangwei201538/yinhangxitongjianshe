// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import BaseModal from '@/components/BaseModal.vue'
import ChangePasswordModal from '@/components/ChangePasswordModal.vue'
import LoginView from '@/views/LoginView.vue'
import { useAuthStore } from '@/stores/auth'

const mockReplace = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ replace: mockReplace }),
}))

describe('A-35 forced password change on login', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockReplace.mockReset()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('BaseModal blocks Escape and hides close button when closable is false', async () => {
    const wrapper = mount(BaseModal, {
      props: { title: '强制修改密码', closable: false },
      attachTo: document.body,
    })
    await flushPromises()
    expect(document.body.querySelector('button[aria-label="关闭对话框"]')).toBeNull()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toBeUndefined()
    wrapper.unmount()
  })

  it('opens unclosable ChangePasswordModal when login returns password_change_required=true and logs out on save', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.localLoginEnabled = true

    const postSpy = vi.spyOn(api, 'post').mockImplementation(async (path: string) => {
      if (path === '/auth/login') {
        return {
          access_token: 'tok-1',
          token_type: 'bearer',
          user: {
            id: 1,
            username: 'alice',
            full_name: 'Alice',
            role: 'operator',
            email: 'alice@bank.local',
            is_active: true,
            last_login_at: null,
          },
          password_change_required: true,
          password_change_reason: '口令已超过 90 天有效期',
        }
      }
      if (path === '/users/me/change-password') return { ok: true }
      if (path === '/auth/logout') return { ok: true }
      return {}
    })

    const wrapper = mount(LoginView, {
      global: { plugins: [pinia] },
      attachTo: document.body,
    })
    await wrapper.get('#login-username').setValue('alice')
    await wrapper.get('#login-password').setValue('OldPass123!')
    await wrapper.get('form').trigger('submit')
    // The refresh coordinator takes a storage lock (setTimeout hops when Web Locks are
    // unavailable), so wait for the modal instead of assuming one flushPromises is enough.
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('口令已超过 90 天有效期')
    })

    expect(mockReplace).not.toHaveBeenCalled()
    expect(document.body.querySelector('button[aria-label="关闭对话框"]')).toBeNull()
    expect(wrapper.findComponent(ChangePasswordModal).exists()).toBe(true)

    const oldInput = document.body.querySelector('#cp-old') as HTMLInputElement
    const newInput = document.body.querySelector('#cp-new') as HTMLInputElement
    const confirmInput = document.body.querySelector('#cp-confirm') as HTMLInputElement
    oldInput.value = 'OldPass123!'
    oldInput.dispatchEvent(new Event('input'))
    newInput.value = 'NewPass456!'
    newInput.dispatchEvent(new Event('input'))
    confirmInput.value = 'NewPass456!'
    confirmInput.dispatchEvent(new Event('input'))
    await flushPromises()

    const modalForm = document.body.querySelector('[role="dialog"] form') as HTMLFormElement
    modalForm.dispatchEvent(new Event('submit', { cancelable: true }))
    await vi.waitFor(() => {
      expect(auth.user).toBeNull()
    })

    expect(postSpy).toHaveBeenCalledWith('/users/me/change-password', {
      old_password: 'OldPass123!',
      new_password: 'NewPass456!',
    })
    expect(postSpy).toHaveBeenCalledWith('/auth/logout', {}, expect.anything())
    expect(auth.user).toBeNull()
    expect(auth.passwordChangeRequired).toBe(false)
    expect(wrapper.findComponent(ChangePasswordModal).exists()).toBe(false)
    wrapper.unmount()
  })

  it('redirects directly without modal when password_change_required is false or missing', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.localLoginEnabled = true

    vi.spyOn(api, 'post').mockResolvedValueOnce({
      access_token: 'tok-2',
      token_type: 'bearer',
      user: {
        id: 2,
        username: 'bob',
        full_name: 'Bob',
        role: 'operator',
        email: 'bob@bank.local',
        is_active: true,
        last_login_at: null,
      },
      password_change_required: false,
      password_change_reason: null,
    })

    const wrapper = mount(LoginView, { global: { plugins: [pinia] } })
    await wrapper.get('#login-username').setValue('bob')
    await wrapper.get('#login-password').setValue('ValidPass123!')
    await wrapper.get('form').trigger('submit')
    await vi.waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith('/dashboard')
    })

    expect(wrapper.findComponent(ChangePasswordModal).exists()).toBe(false)
    wrapper.unmount()
  })
})
