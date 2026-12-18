// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import PaasGitopsPanel from '@/components/PaasGitopsPanel.vue'
import * as paasApi from '@/api/paas'
import { useAuthStore } from '@/stores/auth'

describe('PaasGitopsPanel', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: '系统管理员',
      role: 'admin',
      email: 'admin@aether.local',
      is_active: true,
      last_login_at: null,
    }
  })

  it('renders Gitea, Coolify, Traefik status and triggers deploy', async () => {
    vi.spyOn(paasApi, 'getPaasOverview').mockResolvedValue({
      enabled: true,
      urls: {
        gitea: 'http://localhost:3001',
        coolify: 'http://localhost:18000',
        traefik_api: '',
      },
      gitea: { ok: true, configured: true, error: '' },
      coolify: { ok: true, configured: true, error: '' },
      gitea_repos: [],
      coolify_apps: [],
      apps: [
        {
          app_id: 1,
          code: 'paas-demo',
          name: 'Visual PaaS Demo',
          gitea_repo: 'gitadmin/paas-demo',
          coolify_app_uuid: 'lqsq22crgpw5ox3wzepqdnfx',
          coolify_status: 'running:healthy',
          traefik_domain: 'demo.localhost',
          health: { domain: 'demo.localhost', ok: true, status_code: 200, url: 'http://demo.localhost' },
          recent_actions: [
            {
              id: 1,
              name: 'Deploy',
              status: 'completed',
              conclusion: 'success',
              head_branch: 'main',
              head_sha: '9c8156c9',
              html_url: 'http://localhost:3001/gitadmin/paas-demo/actions/runs/1',
              created_at: '',
              updated_at: '',
            },
          ],
        },
      ],
    })
    const deploySpy = vi.spyOn(paasApi, 'triggerCoolifyDeploy').mockResolvedValue({
      ok: true,
      app_uuid: 'lqsq22crgpw5ox3wzepqdnfx',
      deployment_uuid: 'dep-99',
      message: 'queued',
    })

    const wrapper = mount(PaasGitopsPanel)
    await flushPromises()

    expect(wrapper.text()).toContain('Visual PaaS Demo')
    expect(wrapper.text()).toContain('demo.localhost')
    expect(wrapper.text()).toContain('gitadmin/paas-demo')
    expect(wrapper.find('[data-testid="paas-config-btn"]').exists()).toBe(true)

    const deployBtn = wrapper.findAll('button').find((b) => b.text().includes('Coolify 部署'))
    expect(deployBtn).toBeDefined()
    await deployBtn!.trigger('click')
    await flushPromises()
    expect(deploySpy).toHaveBeenCalledWith('lqsq22crgpw5ox3wzepqdnfx')
  })

  it('calls /api/v1/paas/* without duplicated /api/v1 prefix', async () => {
    vi.restoreAllMocks()
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(
      async () =>
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    )

    await paasApi.getPaasConfig()
    await paasApi.updatePaasConfig({ enabled: true })
    await paasApi.testPaasConnectivity()
    await paasApi.getPaasOverview()
    await paasApi.listGiteaActions('gitadmin', 'paas-demo')
    await paasApi.dispatchGiteaAction('gitadmin', 'paas-demo', 'deploy.yml', 'main')
    await paasApi.listCoolifyDeployments('app-uuid-1')
    await paasApi.triggerCoolifyDeploy('app-uuid-1')
    await paasApi.restartCoolifyApp('app-uuid-1')

    const calledUrls = fetchMock.mock.calls.map(([input]) => String(input))
    expect(calledUrls).toEqual([
      '/api/v1/paas/config',
      '/api/v1/paas/config',
      '/api/v1/paas/test',
      '/api/v1/paas/overview',
      '/api/v1/paas/gitea/repos/gitadmin/paas-demo/actions?limit=10',
      '/api/v1/paas/gitea/repos/gitadmin/paas-demo/actions/dispatch',
      '/api/v1/paas/coolify/apps/app-uuid-1/deployments?limit=10',
      '/api/v1/paas/coolify/apps/app-uuid-1/deploy',
      '/api/v1/paas/coolify/apps/app-uuid-1/restart',
    ])
    for (const url of calledUrls) {
      expect(url).not.toContain('/api/v1/api/v1')
    }
  })
})
