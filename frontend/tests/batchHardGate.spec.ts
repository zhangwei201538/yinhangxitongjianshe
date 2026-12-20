// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/api/client'
import BatchView from '@/views/BatchView.vue'

const h = vi.hoisted(() => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(async () => true),
  assets: [
    {
      id: 1,
      hostname: 'prod-web-01',
      ip: '10.0.0.1',
      port: 22,
      ssh_user: 'ops',
      auth_type: 'key' as const,
      group_name: 'prod',
      region: 'cn-east',
      os_info: 'Linux',
      cpu_cores: 4,
      memory_gb: 8,
      disk_gb: 100,
      tags: ['prod'],
      status: 'online',
      cpu_usage: 10,
      mem_usage: 20,
      disk_usage: 30,
      disk_io_mbps: 1,
      net_in_kbps: 1,
      net_out_kbps: 1,
      load_avg: 0.1,
      services: {},
      description: '',
      last_heartbeat: null,
      created_at: null,
    },
    {
      id: 2,
      hostname: 'prod-web-02',
      ip: '10.0.0.2',
      port: 22,
      ssh_user: 'ops',
      auth_type: 'key' as const,
      group_name: 'prod',
      region: 'cn-east',
      os_info: 'Linux',
      cpu_cores: 4,
      memory_gb: 8,
      disk_gb: 100,
      tags: ['prod'],
      status: 'online',
      cpu_usage: 10,
      mem_usage: 20,
      disk_usage: 30,
      disk_io_mbps: 1,
      net_in_kbps: 1,
      net_out_kbps: 1,
      load_avg: 0.1,
      services: {},
      description: '',
      last_heartbeat: null,
      created_at: null,
    },
  ],
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    user: { id: 1, username: 'ops1', full_name: 'OPS 1', role: 'admin' },
    isOperator: true,
    isAdmin: true,
  }),
}))

vi.mock('@/stores/cmdb', () => ({
  useCmdbStore: () => ({
    allAssets: h.assets,
    meta: { groups: ['prod'] },
    loadAllAssets: vi.fn(async () => {}),
    loadMeta: vi.fn(async () => {}),
  }),
}))

vi.mock('@/stores/ui', () => ({
  useUiStore: () => ({
    notify: h.notify,
    confirmDialog: h.confirmDialog,
  }),
}))

const DualControlModalStub = {
  name: 'DualControlModal',
  props: ['open', 'action', 'resourceId', 'applicant', 'useBackendToken', 'defaultChangeRequestId'],
  emits: ['confirm', 'cancel'],
  template: `
    <div v-if="open" data-testid="dual-control-stub" :data-action="action" :data-resource-id="resourceId" :data-applicant="applicant" :data-use-backend-token="String(useBackendToken)">
      <button type="button" data-testid="dc-confirm" @click="$emit('confirm', { changeRequestId: 'CR-2026-88', reviewer: 'sec1', comment: '核验通过放行', approvalToken: 'aam_dc_batch_tok_1' })">确认</button>
      <button type="button" data-testid="dc-cancel" @click="$emit('cancel')">取消</button>
    </div>
  `,
}

describe('A-32 BatchView hard gates and dual-control flow', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.notify.mockReset()
    h.confirmDialog.mockReset().mockResolvedValue(true)
    vi.spyOn(api, 'get').mockResolvedValue([])
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it.each([
    ['CHANGE_TICKET_REQUIRED', '生产目标必须关联已审批变更单'],
    ['ITSM_CHANGE_NOT_APPROVED', '变更单尚未审批通过'],
    ['PAM_JIT_GRANT_REQUIRED', '缺少有效的 PAM JIT 临时授权'],
    ['CHANGE_FREEZE_EXEMPTION_REQUIRED', '当前处于变更封板期，需填写紧急豁免编号'],
  ])('displays prod gate error %s directly without confirm dialog', async (code, message) => {
    vi.spyOn(api, 'post').mockRejectedValueOnce(new ApiError(`${code}: ${message}`, 409, { code, message }))

    const wrapper = mount(BatchView, { global: { stubs: { DualControlModal: DualControlModalStub } } })
    await flushPromises()

    const checkboxes = wrapper.findAll('input[type="checkbox"]')
    await checkboxes[0].setValue(true)
    await wrapper.get('textarea[aria-label="批量命令"]').setValue('uptime')
    await wrapper.get('button.btn-primary').trigger('click')
    await flushPromises()

    expect(h.confirmDialog).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="dual-control-stub"]').exists()).toBe(false)
    expect(wrapper.text()).toContain(message)
    expect(h.notify).toHaveBeenCalledWith(expect.stringContaining(message), 'error')
    wrapper.unmount()
  })

  it('sends change_ticket and opens DualControlModal on DUAL_CONTROL_REQUIRED, then resends with dual_control_token', async () => {
    const postSpy = vi
      .spyOn(api, 'post')
      .mockRejectedValueOnce(new ApiError('需要二次确认', 409, '需要二次确认'))
      .mockRejectedValueOnce(
        new ApiError('DUAL_CONTROL_REQUIRED: 高危命令需要双人复核', 409, {
          code: 'DUAL_CONTROL_REQUIRED',
          message: '高危命令需要双人复核',
        }),
      )
      .mockResolvedValueOnce({
        id: 77,
        name: '批量命令下发',
        execution_type: 'command',
        command: 'systemctl restart nginx',
        status: 'success',
        target_asset_ids: [1, 2],
        success_count: 2,
        total_targets: 2,
        duration_ms: 120,
        operator: 'ops1',
        created_at: '2026-12-20T00:00:00Z',
        results: [],
      })

    const wrapper = mount(BatchView, { global: { stubs: { DualControlModal: DualControlModalStub } } })
    await flushPromises()

    await wrapper.get('[data-testid="batch-change-ticket-input"]').setValue('CR-2026-88')
    const checkboxes = wrapper.findAll('input[type="checkbox"]')
    await checkboxes[0].setValue(true)
    await checkboxes[1].setValue(true)
    await wrapper.get('textarea[aria-label="批量命令"]').setValue('systemctl restart nginx')
    await wrapper.get('button.btn-primary').trigger('click')
    await flushPromises()

    expect(h.confirmDialog).toHaveBeenCalledTimes(1)
    expect(postSpy).toHaveBeenNthCalledWith(
      1,
      '/batch/jobs',
      expect.objectContaining({ confirm: false, change_ticket: 'CR-2026-88' }),
    )
    expect(postSpy).toHaveBeenNthCalledWith(
      2,
      '/batch/jobs',
      expect.objectContaining({ confirm: true, change_ticket: 'CR-2026-88' }),
    )

    const dc = wrapper.get('[data-testid="dual-control-stub"]')
    expect(dc.attributes('data-action')).toBe('batch.execute.high_risk')
    expect(dc.attributes('data-resource-id')).toBe('prod-web-01,prod-web-02')
    expect(dc.attributes('data-applicant')).toBe('ops1')
    expect(dc.attributes('data-use-backend-token')).toBe('true')

    await wrapper.get('[data-testid="dc-confirm"]').trigger('click')
    await flushPromises()

    expect(postSpy).toHaveBeenNthCalledWith(
      3,
      '/batch/jobs',
      expect.objectContaining({
        confirm: true,
        change_ticket: 'CR-2026-88',
        dual_control_token: 'aam_dc_batch_tok_1',
      }),
    )
    expect(h.notify).toHaveBeenCalledWith(expect.stringContaining('#77'), 'success')
    wrapper.unmount()
  })

  it('handles INVALID_DUAL_CONTROL_TOKEN and DUAL_CONTROL_UNAVAILABLE honestly', async () => {
    vi.spyOn(api, 'post')
      .mockRejectedValueOnce(
        new ApiError('DUAL_CONTROL_REQUIRED: 需要复核', 409, {
          code: 'DUAL_CONTROL_REQUIRED',
          message: '需要复核',
        }),
      )
      .mockRejectedValueOnce(
        new ApiError('INVALID_DUAL_CONTROL_TOKEN: 审批令牌已失效', 403, {
          code: 'INVALID_DUAL_CONTROL_TOKEN',
          message: '审批令牌已失效',
        }),
      )
      .mockRejectedValueOnce(
        new ApiError('DUAL_CONTROL_UNAVAILABLE: AAM 服务不可用', 503, {
          code: 'DUAL_CONTROL_UNAVAILABLE',
          message: 'AAM 服务不可用',
        }),
      )

    const wrapper = mount(BatchView, { global: { stubs: { DualControlModal: DualControlModalStub } } })
    await flushPromises()

    await wrapper.findAll('input[type="checkbox"]')[0].setValue(true)
    await wrapper.get('textarea[aria-label="批量命令"]').setValue('rm -rf /tmp/test')
    await wrapper.get('button.btn-primary').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="dual-control-stub"]').exists()).toBe(true)
    await wrapper.get('[data-testid="dc-confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('审批令牌已失效')
    // Modal stays open (or can be retried) on invalid token.
    expect(wrapper.find('[data-testid="dual-control-stub"]').exists()).toBe(true)

    await wrapper.get('[data-testid="dc-confirm"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AAM 服务不可用')
    expect(wrapper.find('[data-testid="dual-control-stub"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
