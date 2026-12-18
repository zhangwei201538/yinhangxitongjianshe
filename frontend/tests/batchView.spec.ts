// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import BatchView from '@/views/BatchView.vue'

const h = vi.hoisted(() => {
  const makeAsset = (id: number, hostname: string, status: string, authType = 'password') => ({
    id,
    hostname,
    ip: `10.30.0.${id}`,
    port: 22,
    ssh_user: 'root',
    auth_type: authType,
    group_name: 'prod',
    region: '',
    os_info: '',
    cpu_cores: 0,
    memory_gb: 0,
    disk_gb: 0,
    tags: [],
    status,
    cpu_usage: 0,
    mem_usage: 0,
    disk_usage: 0,
    disk_io_mbps: 0,
    net_in_kbps: 0,
    net_out_kbps: 0,
    load_avg: 0,
    services: {},
    description: '',
    last_heartbeat: null,
    created_at: null,
  })
  return {
    assets: [makeAsset(1, 'batch-1', 'online'), makeAsset(2, 'batch-2', 'online'), makeAsset(3, 'batch-3', 'offline')],
    get: vi.fn(async (_path: string): Promise<unknown> => []),
    notify: vi.fn(),
    loadAllAssets: vi.fn(async () => {}),
    loadMeta: vi.fn(async () => {}),
  }
})

vi.mock('@/api/client', () => ({
  api: { get: h.get, post: vi.fn() },
  ApiError: class ApiError extends Error {
    status = 0
  },
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ isOperator: true, isAdmin: true }),
}))
vi.mock('@/stores/cmdb', () => ({
  useCmdbStore: () => ({
    allAssets: h.assets,
    meta: { groups: ['prod'] },
    loadAllAssets: h.loadAllAssets,
    loadMeta: h.loadMeta,
  }),
}))
vi.mock('@/stores/ui', () => ({
  useUiStore: () => ({ notify: h.notify, confirmDialog: vi.fn(async () => true) }),
}))

function selectedCount(wrapper: ReturnType<typeof mount>): string {
  const label = wrapper.findAll('span').find((node) => node.text().includes('已选'))
  return label?.text() ?? ''
}

describe('BatchView 全选当前可见', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    h.get.mockImplementation(async () => [])
    window.scrollTo = vi.fn()
  })

  it('filters to visible targets only and never falls back to the whole cluster', async () => {
    const wrapper = mount(BatchView)
    await wrapper.vm.$nextTick()

    // Select all while no filter: two online assets are selected, offline is skipped.
    const selectAll = wrapper.findAll('button').find((node) => node.text() === '全选当前可见')
    expect(selectAll).toBeTruthy()
    await selectAll!.trigger('click')
    expect(selectedCount(wrapper)).toContain('已选 2 台')

    // A filter with no matches must clear the selection instead of selecting all assets.
    await wrapper.find('input[aria-label="搜索目标主机"]').setValue('no-such-host')
    await wrapper.vm.$nextTick()
    await wrapper
      .findAll('button')
      .find((node) => node.text() === '全选当前可见')!
      .trigger('click')
    expect(selectedCount(wrapper)).toContain('已选 0 台')
    expect(h.notify).toHaveBeenCalledWith('当前筛选条件下没有可执行主机', 'info')

    wrapper.unmount()
  })

  it('selects only the hosts matching the current group filter', async () => {
    const wrapper = mount(BatchView)
    await wrapper.vm.$nextTick()
    await wrapper
      .findAll('button')
      .find((node) => node.text() === '全选当前可见')!
      .trigger('click')
    expect(selectedCount(wrapper)).toContain('已选 2 台')

    // Switch to a group that has no hosts.
    const groupSelect = wrapper.find('select[aria-label="按分组过滤主机"]')
    await groupSelect.setValue('other')
    await wrapper.vm.$nextTick()
    await wrapper
      .findAll('button')
      .find((node) => node.text() === '全选当前可见')!
      .trigger('click')
    expect(selectedCount(wrapper)).toContain('已选 0 台')

    wrapper.unmount()
  })

  it('loads CMDB metadata on mount so direct /batch navigation has groups', async () => {
    const wrapper = mount(BatchView)
    await flushPromises()
    expect(h.loadMeta).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('does not append a second "(重跑)" when rerunning an already-rerun job', async () => {
    const job = {
      id: 42,
      name: '夜间巡检 (重跑)',
      execution_type: 'command',
      command: 'uptime',
      target_asset_ids: [1],
      status: 'completed',
      total_targets: 1,
      success_count: 1,
      failed_count: 0,
      operator: 'admin',
      duration_ms: 1,
      created_at: '2026-01-01T00:00:00Z',
      finished_at: '2026-01-01T00:00:00Z',
    }
    const detail = {
      ...job,
      results: [
        {
          id: 1,
          asset_id: 1,
          hostname: 'batch-1',
          ip: '10.30.0.1',
          status: 'success',
          exit_code: 0,
          stdout: 'ok',
          stderr: '',
          duration_ms: 1,
          executed_at: '2026-01-01T00:00:00Z',
        },
      ],
    }
    h.get.mockImplementation(async (path: string) => {
      if (path === '/batch/jobs') return [job]
      if (path === '/batch/jobs/42') return detail
      return []
    })

    const wrapper = mount(BatchView)
    await flushPromises()
    await flushPromises()
    const rerun = wrapper.findAll('button').find((node) => node.text() === '重跑全部')
    expect(rerun).toBeTruthy()
    await rerun!.trigger('click')
    const nameInput = wrapper.find('input[aria-label="批量任务名称"]')
    expect((nameInput.element as HTMLInputElement).value).toBe('夜间巡检 (重跑)')

    wrapper.unmount()
  })
})
