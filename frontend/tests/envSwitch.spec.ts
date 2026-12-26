// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import * as bankApi from '@/api/bankPlatform'
import VariableManagerPanel from '@/components/VariableManagerPanel.vue'
import EnvSwitch from '@/components/shared/EnvSwitch.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import AppCenterView from '@/views/AppCenterView.vue'
import ImageRegistryView from '@/views/ImageRegistryView.vue'

const testRoutes = [
  { path: '/', redirect: '/registries' },
  { path: '/registries', component: ImageRegistryView },
  { path: '/apps', component: AppCenterView },
]

const sampleApp: bankApi.BankApplication = {
  id: 101,
  code: 'core-ledger',
  name: '核心账务系统',
  department: '核心业务研发部',
  tier: 'tier1',
  owner_user_id: 1,
  owner_username: 'admin',
  status: 'active',
  description: '',
  dev_registry: '',
  preprod_registry: '',
  prod_registry: '',
  architecture_type: 'mermaid',
  architecture_mermaid: '',
  architecture_image_url: '',
  created_by: 'admin',
  created_at: null,
  updated_at: null,
  my_roles: ['admin'],
}

describe('EnvSwitch reactive data reloading across consuming views', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(bankApi, 'getCapabilities').mockResolvedValue({
      registry_mode: 'simulation',
      pipeline_live_enabled: false,
    })
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('ImageRegistryView immediately re-fetches registry images and promotions on EnvSwitch change', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: 'Admin',
      email: 'admin@bank.local',
      role: 'admin',
      is_active: true,
      last_login_at: null,
    }
    const appContext = useAppContextStore()
    appContext.authorizedApps = [sampleApp]
    appContext.selectApp(101)
    appContext.setEnv('all')

    vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue(sampleApp)
    const imgSpy = vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([
      {
        id: 1,
        app_id: 101,
        env: 'dev',
        image_name: 'core-ledger',
        image_tag: 'v1.0.0',
        image_digest: 'sha256:' + 'a'.repeat(64),
        git_commit: 'abc1234',
        registry_url: '',
        mode: 'simulation',
        pushed_by: 'dev1',
        created_at: '2026-12-16T00:00:00Z',
      } as unknown as bankApi.ImageRecordItem,
      {
        id: 2,
        app_id: 101,
        env: 'preprod',
        image_name: 'core-ledger',
        image_tag: 'v1.0.0',
        image_digest: 'sha256:' + 'a'.repeat(64),
        git_commit: 'abc1234',
        registry_url: '',
        mode: 'simulation',
        pushed_by: 'qa1',
        created_at: '2026-12-16T00:00:00Z',
      } as unknown as bankApi.ImageRecordItem,
    ])
    const promSpy = vi.spyOn(bankApi, 'listImagePromotions').mockResolvedValue([])

    const memRouter = createRouter({ history: createMemoryHistory(), routes: testRoutes })
    await memRouter.push('/registries')
    await memRouter.isReady()
    const wrapper = mount(ImageRegistryView, {
      global: { plugins: [pinia, memRouter] },
    })
    await flushPromises()

    expect(imgSpy).toHaveBeenCalledTimes(1)
    expect(promSpy).toHaveBeenCalledTimes(1)

    const envSwitch = wrapper.findComponent(EnvSwitch)
    await envSwitch.find('[data-testid="registry-env-preprod"]').trigger('click')
    await flushPromises()

    expect(appContext.selectedEnv).toBe('preprod')
    expect(imgSpy).toHaveBeenCalledTimes(2)
    expect(promSpy).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('PREPROD · 模拟生产镜像库')

    wrapper.unmount()
  })

  it('VariableManagerPanel and AppCenterView immediately reload data when appContext.selectedEnv changes', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: 'Admin',
      email: 'admin@bank.local',
      role: 'admin',
      is_active: true,
      last_login_at: null,
    }
    const appContext = useAppContextStore()
    appContext.authorizedApps = [sampleApp]
    appContext.selectApp(101)
    appContext.setEnv('dev')

    vi.spyOn(bankApi, 'listAppServers').mockResolvedValue([])
    const listVarsSpy = vi.spyOn(bankApi, 'listVariables').mockResolvedValue([])
    const effectiveSpy = vi.spyOn(bankApi, 'getEffectiveVariables').mockResolvedValue({
      app_id: 101,
      env: 'dev',
      total: 0,
      items: [],
    } as unknown as bankApi.EffectiveVariablesResponse)

    const varsPanel = mount(VariableManagerPanel, {
      props: { appId: 101 },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const initialVarCalls = listVarsSpy.mock.calls.length
    appContext.setEnv('prod')
    await flushPromises()

    expect(listVarsSpy.mock.calls.length).toBeGreaterThan(initialVarCalls)
    expect(listVarsSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({
        app_id: 101,
        scope_type: 'env',
        scope_ref: 'prod',
      }),
    )
    expect(effectiveSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({
        app_id: 101,
        env: 'prod',
      }),
    )
    varsPanel.unmount()

    const detailSpy = vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue(sampleApp)
    const annSpy = vi.spyOn(bankApi, 'listAppAnnouncements').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppMembers').mockResolvedValue([])

    const memRouter = createRouter({ history: createMemoryHistory(), routes: testRoutes })
    await memRouter.push('/apps')
    await memRouter.isReady()
    const appCenter = mount(AppCenterView, {
      global: { plugins: [pinia, memRouter] },
    })
    await flushPromises()
    const initialDetailCalls = detailSpy.mock.calls.length

    appContext.setEnv('preprod')
    await flushPromises()
    expect(detailSpy.mock.calls.length).toBeGreaterThan(initialDetailCalls)
    expect(annSpy.mock.calls.length).toBeGreaterThan(initialDetailCalls - 1)
    appCenter.unmount()
  })
})
