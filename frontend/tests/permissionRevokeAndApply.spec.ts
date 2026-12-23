// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import * as bankApi from '@/api/bankPlatform'
import { ApiError } from '@/api/client'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import GovernanceView from '@/views/GovernanceView.vue'

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }],
  })
}

const adminUser = {
  id: 1,
  username: 'admin',
  full_name: 'Admin',
  email: 'admin@bank.local',
  role: 'admin' as const,
  is_active: true,
  last_login_at: null,
}

const sampleGrant = {
  id: 55,
  app_id: 10,
  app_code: 'core-pay',
  app_name: '核心支付系统',
  user_id: 2,
  username: 'alice',
  role: 'dev',
  envs: 'dev,preprod',
  env_list: ['dev', 'preprod'],
  granted_by: 'admin',
  expires_at: null,
  is_active: true,
  created_at: null,
  updated_at: null,
}

describe('A-50 GovernanceView revoke active grant requires reason', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('opens reason modal, blocks empty/whitespace reason, and calls revokePermissionGrant with trimmed reason', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 10
    vi.spyOn(appContext, 'refreshApps').mockResolvedValue()

    const pendingSpy = vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppPermissionGrants').mockResolvedValue([sampleGrant])
    const revokeSpy = vi
      .spyOn(bankApi, 'revokePermissionGrant')
      .mockResolvedValue({ revoked: true, id: 55, revoked_by: 'admin' })

    const router = makeRouter()
    await router.push('/permissions')
    await router.isReady()

    const wrapper = mount(GovernanceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="gov-revoke-perm-55"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="perm-revoke-confirm-btn"]').attributes('disabled')).toBeDefined()

    // Whitespace-only must stay disabled and never call the API
    await wrapper.get('[data-testid="perm-revoke-reason-input"]').setValue('   \t  ')
    await wrapper.get('[data-testid="permission-revoke-modal"]').trigger('submit.prevent')
    await flushPromises()
    expect(revokeSpy).not.toHaveBeenCalled()

    const beforeRefreshCount = pendingSpy.mock.calls.length
    await wrapper.get('[data-testid="perm-revoke-reason-input"]').setValue('  人员调岗回收权限  ')
    await flushPromises()
    expect(wrapper.get('#perm-revoke-reason-hint').text()).toContain('8 / 1000')
    expect(wrapper.get('[data-testid="perm-revoke-confirm-btn"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="permission-revoke-modal"]').trigger('submit.prevent')
    await flushPromises()

    expect(revokeSpy).toHaveBeenCalledWith(55, { reason: '人员调岗回收权限' })
    expect(pendingSpy.mock.calls.length).toBeGreaterThan(beforeRefreshCount)
    expect(wrapper.find('[data-testid="permission-revoke-modal"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows server 422 detail error on revoke failure and restores button availability', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 10
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')

    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppPermissionGrants').mockResolvedValue([sampleGrant])
    vi.spyOn(bankApi, 'revokePermissionGrant').mockRejectedValueOnce(new ApiError('reason: 不能为空字符串', 422))

    const router = makeRouter()
    await router.push('/permissions')
    await router.isReady()

    const wrapper = mount(GovernanceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="gov-revoke-perm-55"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="perm-revoke-reason-input"]').setValue('触发422测试')
    await wrapper.get('[data-testid="permission-revoke-modal"]').trigger('submit.prevent')
    await flushPromises()

    expect(wrapper.get('[data-testid="perm-revoke-error"]').text()).toContain('reason: 不能为空字符串')
    expect(notifySpy).toHaveBeenCalledWith('reason: 不能为空字符串', 'error')
    expect(wrapper.get('[data-testid="perm-revoke-confirm-btn"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})

describe('A-51 Permission request entry, self-revoke, and scope=all DTO alignment', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('allows non-approver to open PermissionRequestModal from GovernanceView and submit full payload using ownerless AppBasicItem', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 9,
      username: 'viewer1',
      full_name: 'Viewer One',
      email: 'viewer1@bank.local',
      role: 'viewer',
      is_active: true,
      last_login_at: null,
    }
    const appContext = useAppContextStore()
    vi.spyOn(appContext, 'refreshApps').mockResolvedValue()

    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockRejectedValue(
      new ApiError('仅系统管理员或应用负责人可审批应用权限申请', 403),
    )
    vi.spyOn(bankApi, 'listMyActivePermissions').mockResolvedValue([])
    vi.spyOn(bankApi, 'listMyPermissionRequests').mockResolvedValue([])

    const scopeAllApps: bankApi.AppBasicItem[] = [
      { id: 101, code: 'cbs', name: '核心账务', department: '核心部', tier: 'tier1', status: 'active' },
      { id: 102, code: 'pay', name: '支付清算', department: '支付部', tier: 'tier1', status: 'active' },
    ]
    vi.spyOn(bankApi, 'listAllApps').mockResolvedValue(scopeAllApps)
    const createReqSpy = vi
      .spyOn(bankApi, 'createPermissionRequest')
      .mockResolvedValue({} as bankApi.PermissionRequestItem)

    const router = makeRouter()
    await router.push('/permissions')
    await router.isReady()

    const wrapper = mount(GovernanceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('仅系统管理员或应用负责人可审批应用权限申请')
    expect(wrapper.find('[data-testid="gov-forbidden-apply-btn"]').exists()).toBe(true)

    await wrapper.get('[data-testid="gov-forbidden-apply-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="permission-request-modal"]').exists()).toBe(true)
    const optionTexts = wrapper.findAll('#perm-app-select option').map((o) => o.text())
    expect(optionTexts).toHaveLength(2)
    expect(optionTexts[1]).toContain('支付清算 (pay)')

    await wrapper.get('#perm-app-select').setValue('102')
    await wrapper.get('#perm-role-select').setValue('qa')
    await wrapper.get('[data-testid="perm-env-dev"]').setValue(false)
    await wrapper.get('[data-testid="perm-env-preprod"]').setValue(true)
    await wrapper.get('#perm-duration-select').setValue('90')
    await wrapper.get('#perm-reason-input').setValue('CR-2026-088 联调验证权限申请')
    await wrapper.get('[data-testid="permission-request-modal"] form').trigger('submit.prevent')
    await flushPromises()

    expect(createReqSpy).toHaveBeenCalledWith({
      app_id: 102,
      role: 'qa',
      envs: ['preprod'],
      duration_days: 90,
      reason: 'CR-2026-088 联调验证权限申请',
    })
    wrapper.unmount()
  })

  it('self-revokes grant from my-grants tab via revokeMyPermission and handles 404/409 honestly', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    vi.spyOn(appContext, 'refreshApps').mockResolvedValue()
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')

    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue([])
    const myGrantsSpy = vi.spyOn(bankApi, 'listMyActivePermissions').mockResolvedValue([sampleGrant])
    const selfRevokeSpy = vi
      .spyOn(bankApi, 'revokeMyPermission')
      .mockRejectedValueOnce(new ApiError('授权记录不存在或无权撤销', 404))
      .mockResolvedValueOnce({ revoked: true, id: 55 })

    const router = makeRouter()
    await router.push('/permissions?tab=my-grants')
    await router.isReady()

    const wrapper = mount(GovernanceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="my-grant-revoke-55"]').trigger('click')
    await flushPromises()

    // Empty reason is allowed for self-revoke
    expect(wrapper.get('[data-testid="perm-revoke-confirm-btn"]').attributes('disabled')).toBeUndefined()

    // First attempt returns 404 — must show honest error and stay open
    await wrapper.get('[data-testid="permission-revoke-modal"]').trigger('submit.prevent')
    await flushPromises()
    expect(selfRevokeSpy).toHaveBeenCalledWith(55, undefined)
    expect(wrapper.get('[data-testid="perm-revoke-error"]').text()).toContain('授权记录不存在或无权撤销')
    expect(notifySpy).toHaveBeenCalledWith('授权记录不存在或无权撤销', 'error')

    // Second attempt succeeds with optional reason
    await wrapper.get('[data-testid="perm-revoke-reason-input"]').setValue('任务已完成自助回收')
    await wrapper.get('[data-testid="permission-revoke-modal"]').trigger('submit.prevent')
    await flushPromises()
    expect(selfRevokeSpy).toHaveBeenLastCalledWith(55, { reason: '任务已完成自助回收' })
    expect(myGrantsSpy.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(wrapper.find('[data-testid="permission-revoke-modal"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows honest error when createPermissionRequest returns 403', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockRejectedValue(new ApiError('无审批权限', 403))
    vi.spyOn(bankApi, 'listAllApps').mockResolvedValue([
      { id: 101, code: 'cbs', name: '核心账务', department: '核心部', tier: 'tier1', status: 'active' },
    ])
    vi.spyOn(bankApi, 'createPermissionRequest').mockRejectedValue(new ApiError('目标应用不允许自助申请', 403))
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')

    const router = makeRouter()
    await router.push('/permissions')
    await router.isReady()

    const wrapper = mount(GovernanceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { Teleport: true } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="gov-open-apply-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('#perm-reason-input').setValue('测试 403 报错')
    await wrapper.get('[data-testid="permission-request-modal"] form').trigger('submit.prevent')
    await flushPromises()

    expect(wrapper.get('[data-testid="permission-request-modal"] [role="alert"]').text()).toContain(
      '目标应用不允许自助申请',
    )
    expect(notifySpy).not.toHaveBeenCalledWith(expect.stringContaining('已提交'), 'success')
    wrapper.unmount()
  })
})
