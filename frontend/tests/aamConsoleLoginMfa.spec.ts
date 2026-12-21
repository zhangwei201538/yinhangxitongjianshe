// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/api/client'
import LoginView from '@/views/LoginView.vue'
import { useAuthStore } from '@/stores/auth'

const mockReplace = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ replace: mockReplace }),
}))

describe('A-43 LoginView TOTP MFA step', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockReplace.mockReset()
    vi.restoreAllMocks()
  })

  it('reveals TOTP input on mfa_required 401 and resubmits with otp', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.localLoginEnabled = true

    const postSpy = vi.spyOn(api, 'post').mockImplementation(async (path: string, body?: unknown) => {
      if (path === '/auth/login') {
        const payload = body as { username: string; password: string; otp?: string }
        if (!payload.otp) {
          throw new ApiError('mfa_required: 请输入 6 位动态口令 (TOTP)', 401, {
            code: 'mfa_required',
            message: '请输入 6 位动态口令 (TOTP)',
            mfa_required: true,
          })
        }
        return {
          access_token: 'tok-mfa',
          token_type: 'bearer',
          user: {
            id: 1,
            username: 'secops',
            full_name: 'SecOps',
            role: 'admin',
            email: 'secops@bank.local',
            is_active: true,
            last_login_at: null,
          },
          password_change_required: false,
          password_change_reason: null,
        }
      }
      return {}
    })

    const wrapper = mount(LoginView, { global: { plugins: [pinia] } })
    expect(wrapper.find('#login-otp').exists()).toBe(false)

    await wrapper.get('#login-username').setValue('secops')
    await wrapper.get('#login-password').setValue('StrongPass123!')
    await wrapper.get('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('#login-otp').exists()).toBe(true)
    })
    expect(mockReplace).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请输入 6 位动态口令')

    await wrapper.get('#login-otp').setValue('123456')
    await wrapper.get('form').trigger('submit')

    await vi.waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith('/dashboard')
    })
    expect(postSpy).toHaveBeenLastCalledWith(
      '/auth/login',
      { username: 'secops', password: 'StrongPass123!', otp: '123456' },
      { autoRefresh: false },
    )
    wrapper.unmount()
  })

  it('validates 6-digit TOTP before resubmitting', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.localLoginEnabled = true

    const postSpy = vi.spyOn(api, 'post').mockRejectedValueOnce(
      new ApiError('mfa_required: 请输入 6 位动态口令 (TOTP)', 401, {
        code: 'mfa_required',
        message: '请输入 6 位动态口令 (TOTP)',
        mfa_required: true,
      }),
    )

    const wrapper = mount(LoginView, { global: { plugins: [pinia] } })
    await wrapper.get('#login-username').setValue('secops')
    await wrapper.get('#login-password').setValue('StrongPass123!')
    await wrapper.get('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('#login-otp').exists()).toBe(true)
    })

    await wrapper.get('#login-otp').setValue('12ab')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.text()).toContain('6 位数字动态口令')
    expect(postSpy).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })
})
