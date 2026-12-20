// @vitest-environment happy-dom
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import SshJitModal from '@/components/ssh/SshJitModal.vue'
import { useAuthStore } from '@/stores/auth'

const BaseModalStub = {
  template: '<div><slot /></div>',
}

function setUser(
  role: 'admin' | 'operator' | 'viewer',
  username: string,
  triadRole?: 'auditor' | 'viewer' | 'sys_admin',
) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username,
    full_name: username,
    role,
    triad_role: triadRole,
    email: `${username}@bank.local`,
    is_active: true,
    last_login_at: null,
  }
  return pinia
}

describe('SshJitModal (A-36)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('submits to /pam/grants, keeps modal open, refreshes list showing pending, and does not emit granted', async () => {
    const pinia = setUser('operator', 'ops1')
    const getSpy = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ items: [] })
      .mockResolvedValueOnce({
        items: [
          {
            id: 1,
            request_no: 'JIT-1',
            applicant: 'ops1',
            asset_id: 10,
            asset_name: 'prod-app-01',
            operation: 'ssh.connect',
            reason: '配合变更单排查告警',
            duration_minutes: 30,
            status: 'pending',
            starts_at: null,
            expires_at: null,
          },
        ],
      })
    const postSpy = vi.spyOn(api, 'post').mockResolvedValueOnce({
      item: { request_no: 'JIT-1', status: 'pending', expires_at: null },
    })
    const wrapper = mount(SshJitModal, {
      props: { open: true, assetId: 10, hostname: 'prod-app-01' },
      global: { plugins: [pinia], stubs: { BaseModal: BaseModalStub } },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('暂无 JIT 申请')

    await wrapper.get('textarea').setValue('配合变更单排查告警')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenCalledWith(
      '/pam/grants',
      expect.objectContaining({ asset_id: 10, asset_name: 'prod-app-01', operation: 'ssh.connect' }),
    )
    expect(getSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('JIT-1')
    expect(wrapper.text()).toContain('待审批')
    expect(wrapper.emitted('granted')).toBeUndefined()
    expect(wrapper.emitted('close')).toBeUndefined()
    wrapper.unmount()
  })

  it('emits granted with server expiry only when the grant is active', async () => {
    const pinia = setUser('operator', 'ops1')
    const future = new Date(Date.now() + 30 * 60 * 1000).toISOString()
    vi.spyOn(api, 'get').mockResolvedValue({ items: [] })
    vi.spyOn(api, 'post').mockResolvedValueOnce({
      item: { request_no: 'JIT-2', status: 'active', expires_at: future },
    })
    const wrapper = mount(SshJitModal, {
      props: { open: true, assetId: 11, hostname: 'prod-app-02' },
      global: { plugins: [pinia], stubs: { BaseModal: BaseModalStub } },
    })
    await flushPromises()
    await wrapper.get('textarea').setValue('配合变更单排查告警')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const granted = wrapper.emitted('granted') as unknown[][] | undefined
    expect(granted?.[0]?.[0]).toMatchObject({ reason: '配合变更单排查告警' })
    wrapper.unmount()
  })

  it('allows admin to toggle all=true and approve/reject pending grants', async () => {
    const pinia = setUser('admin', 'admin1', 'sys_admin')
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/pam/grants?all=true') {
        return {
          items: [
            {
              id: 42,
              request_no: 'JIT-42',
              applicant: 'ops2',
              asset_id: 20,
              asset_name: 'prod-db-01',
              operation: 'ssh.connect',
              reason: '紧急扩容',
              duration_minutes: 60,
              status: 'pending',
              starts_at: null,
              expires_at: null,
            },
          ],
        }
      }
      return { items: [] }
    })
    const postSpy = vi.spyOn(api, 'post').mockResolvedValueOnce({
      item: { id: 42, request_no: 'JIT-42', status: 'active', expires_at: null },
    })

    const wrapper = mount(SshJitModal, {
      props: { open: true, assetId: 20, hostname: 'prod-db-01' },
      global: { plugins: [pinia], stubs: { BaseModal: BaseModalStub } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="jit-all-users-toggle"]').setValue(true)
    await flushPromises()
    expect(getSpy).toHaveBeenCalledWith('/pam/grants?all=true', expect.anything())
    expect(wrapper.text()).toContain('JIT-42')

    await wrapper.get('[data-testid="jit-decision-comment"]').setValue('核验变更单通过')
    await wrapper.get('[data-testid="jit-approve-42"]').trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith('/pam/grants/42/approve', { comment: '核验变更单通过' })
    wrapper.unmount()
  })

  it('hides approval controls for auditor and viewer roles', async () => {
    const pinia = setUser('viewer', 'auditor1', 'auditor')
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      items: [
        {
          id: 9,
          request_no: 'JIT-9',
          applicant: 'ops2',
          asset_id: 10,
          asset_name: 'prod-app-01',
          operation: 'ssh.connect',
          reason: '巡检',
          duration_minutes: 15,
          status: 'pending',
          starts_at: null,
          expires_at: null,
        },
      ],
    })
    const wrapper = mount(SshJitModal, {
      props: { open: true, assetId: 10, hostname: 'prod-app-01' },
      global: { plugins: [pinia], stubs: { BaseModal: BaseModalStub } },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="jit-all-users-toggle"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="jit-approve-9"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="jit-reject-9"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('allows applicant to revoke pending grant with a reason', async () => {
    const pinia = setUser('operator', 'ops1')
    vi.spyOn(api, 'get').mockResolvedValue({
      items: [
        {
          id: 55,
          request_no: 'JIT-55',
          applicant: 'ops1',
          asset_id: 10,
          asset_name: 'prod-app-01',
          operation: 'ssh.connect',
          reason: '变更取消',
          duration_minutes: 30,
          status: 'pending',
          starts_at: null,
          expires_at: null,
        },
      ],
    })
    const postSpy = vi.spyOn(api, 'post').mockResolvedValueOnce({
      item: { id: 55, request_no: 'JIT-55', status: 'revoked' },
    })
    const wrapper = mount(SshJitModal, {
      props: { open: true, assetId: 10, hostname: 'prod-app-01' },
      global: { plugins: [pinia], stubs: { BaseModal: BaseModalStub } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="jit-revoke-reason-55"]').setValue('任务已取消')
    await wrapper.get('[data-testid="jit-revoke-55"]').trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith('/pam/grants/55/revoke', { reason: '任务已取消' })
    wrapper.unmount()
  })
})
