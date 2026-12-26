// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import LegacyReleaseBatchDeployPanel from '@/components/release/legacy/LegacyReleaseBatchDeployPanel.vue'
import StandardPipelinesPanel from '@/components/release/StandardPipelinesPanel.vue'
import { useAuthStore } from '@/stores/auth'

const DIGEST = `sha256:${'a'.repeat(64)}`

function setAdmin() {
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username: 'admin',
    full_name: 'Admin',
    role: 'admin',
    email: 'admin@bank.local',
    is_active: true,
    last_login_at: null,
  }
}

async function setField(wrapper: ReturnType<typeof mount>, selector: string, value: string) {
  const field = wrapper.find(selector)
  expect(field.exists()).toBe(true)
  await field.setValue(value)
}

describe('production release evidence', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    window.localStorage.clear()
    setAdmin()
  })

  it('requires and submits version/image_digest for a standard production pipeline', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/release-audit/standard-pipelines') {
        return {
          items: [
            {
              id: 5,
              name: '核心支付生产发布',
              pipeline_type: 'production',
              description: '生产发布',
              stages: [],
              requires_approval: true,
              enabled: true,
              created_by: 'admin',
            },
          ],
        }
      }
      if (path === '/release-audit/approvals') {
        return {
          items: [
            {
              id: 11,
              application: 'PAY',
              release_date: '2026-12-25',
              title: '投产审批',
              document_content: '文档',
              status: 'approved',
              submitted_by: 'dev',
            },
          ],
        }
      }
      if (path.startsWith('/release-audit/deployment-runs')) return { items: [] }
      if (path.startsWith('/release-audit/release-dates')) return { items: ['2026-12-25'] }
      throw new Error(`Unexpected GET ${path}`)
    })
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      run: { id: 10, pipeline_name: '核心支付生产发布', status: 'success', progress: 100, stages: [], logs: [] },
    })

    const wrapper = mount(StandardPipelinesPanel)
    await flushPromises()
    await setField(wrapper, 'input[placeholder="如 core-ledger"]', 'PAY')
    await setField(wrapper, 'input[type="date"]', '2026-12-25')
    const productionTab = wrapper.findAll('button').find((button) => button.text() === '生产流水线')
    expect(productionTab).toBeDefined()
    await productionTab!.trigger('click')
    const deployButton = wrapper.findAll('button').find((button) => button.text() === '立即部署')
    expect(deployButton).toBeDefined()

    await deployButton!.trigger('click')
    expect(post).not.toHaveBeenCalled()

    await setField(wrapper, '#standard-version', '2026.12.25')
    await setField(wrapper, '#standard-image-digest', DIGEST)
    await deployButton!.trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('/release-audit/standard-pipelines/5/deploy', {
      application: 'PAY',
      release_date: '2026-12-25',
      version: '2026.12.25',
      image_digest: DIGEST,
      note: '',
    })
    wrapper.unmount()
  })

  it('requires and submits version/image_digest for legacy production batch deployment', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/cmdb/assets')) {
        return { items: [{ id: 2, hostname: 'pay-db', ip: '10.0.0.2' }], total: 1, page: 1, page_size: 200 }
      }
      if (path === '/release-audit/approvals') {
        return {
          items: [
            {
              id: 11,
              application: 'PAY',
              release_date: '2026-12-25',
              title: '投产审批',
              document_content: '文档',
              status: 'approved',
              submitted_by: 'dev',
            },
          ],
        }
      }
      if (path.startsWith('/release-audit/batch-deployments')) return { items: [] }
      if (path.startsWith('/release-audit/release-dates')) return { items: ['2026-12-25'] }
      throw new Error(`Unexpected GET ${path}`)
    })
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      run: { id: 7, status: 'success', total_hosts: 1, results: [], progress: 100 },
    })

    const wrapper = mount(LegacyReleaseBatchDeployPanel)
    await flushPromises()
    await setField(wrapper, 'input[placeholder="应用编码"]', 'PAY')
    await setField(wrapper, 'input[type="date"]', '2026-12-25')
    await wrapper.find('select').setValue('production')
    await wrapper.find('input[type="checkbox"]').setValue(true)
    const submit = wrapper.find('button[type="submit"]')
    expect(submit.attributes('disabled')).toBeDefined()

    await setField(wrapper, '#batch-version', '2026.12.25')
    await setField(wrapper, '#batch-image-digest', DIGEST)
    expect(submit.attributes('disabled')).toBeUndefined()
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('/release-audit/batch-deployments', {
      application: 'PAY',
      release_date: '2026-12-25',
      version: '2026.12.25',
      image_digest: DIGEST,
      environment: 'production',
      asset_ids: [2],
      hostnames: [],
      note: '',
    })
    wrapper.unmount()
  })
})
