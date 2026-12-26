// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/api/client'
import ShiftHandoverPanel from '@/components/observability/ShiftHandoverPanel.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const REAL_HANDOVER_FIXTURE = {
  items: [
    {
      id: 31,
      handover_no: 'HO-20261224-080000-ABCD',
      shift_date: '2026-12-24',
      outgoing_operator: 'op_a',
      outgoing_role: 'operator',
      incoming_operator: 'op_b',
      incoming_role: 'operator',
      status: 'pending_ack',
      notes: '请重点盯防核心支付通道延迟抖动',
      summary: {
        generated_at: '2026-12-24T08:00:00Z',
        unresolved_alerts: {
          count: 2,
          items: [{ id: 1, rule_name: 'CPU High', severity: 'warning', message: 'db-01 cpu > 85%' }],
        },
        open_incidents: {
          count: 1,
          items: [{ id: 5, code: 'INC-2026-05', title: '支付超时', severity: 'P2' }],
        },
        in_progress_changes: {
          count: 3,
          items: [{ id: 9, change_no: 'CR-2026-09', title: '网关配置调整', status: 'executing' }],
        },
        counts: { unresolved_alerts: 2, open_incidents: 1, in_progress_changes: 3, total: 6 },
      },
      counts: { unresolved_alerts: 2, open_incidents: 1, in_progress_changes: 3, total: 6 },
      ack_comment: '',
      acknowledged_by: '',
      acknowledged_at: null,
      created_at: '2026-12-24T08:00:00Z',
    },
  ],
  total: 1,
}

function setUser(username: string, role: 'operator' | 'admin' | 'viewer' = 'operator') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username,
    full_name: username,
    role,
    email: `${username}@bank.local`,
    is_active: true,
    last_login_at: null,
  }
  return pinia
}

describe('A-66 ShiftHandoverPanel canonical DTOs and designated incoming operator gating', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }
  })

  it('submits strict canonical payload (incoming_operator/notes/shift_date) without forbidden fields', async () => {
    const pinia = setUser('op_a', 'operator')
    vi.spyOn(api, 'get').mockResolvedValue(REAL_HANDOVER_FIXTURE)
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue(REAL_HANDOVER_FIXTURE.items[0])

    const wrapper = mount(ShiftHandoverPanel, { global: { plugins: [pinia] } })
    await flushPromises()

    await wrapper.get('[data-testid="handover-shift-date"]').setValue('2026-12-24')
    await wrapper.get('[data-testid="handover-incoming-input"]').setValue('op_b')
    await wrapper.get('[data-testid="handover-notes-input"]').setValue('晚班重点关注 DB 主从延迟')
    await wrapper.get('[data-testid="handover-create-form"]').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenCalledWith('/obs-collab/handovers', {
      incoming_operator: 'op_b',
      notes: '晚班重点关注 DB 主从延迟',
      shift_date: '2026-12-24',
    })
    const sent = postSpy.mock.calls[0][1] as Record<string, unknown>
    expect(sent).not.toHaveProperty('shift_name')
    expect(sent).not.toHaveProperty('incoming_user')
    expect(sent).not.toHaveProperty('summary')
    wrapper.unmount()
  })

  it('renders structured counts and summary without [object Object] and gates ack button strictly to incoming_operator', async () => {
    // 1. Outgoing operator op_a: sees structured data, NO ack button
    const piniaA = setUser('op_a', 'operator')
    vi.spyOn(api, 'get').mockResolvedValue(REAL_HANDOVER_FIXTURE)
    const wA = mount(ShiftHandoverPanel, { global: { plugins: [piniaA] } })
    await flushPromises()
    expect(wA.text()).not.toContain('[object Object]')
    expect(wA.text()).not.toContain('undefined')
    expect(wA.text()).toContain('HO-20261224-080000-ABCD')
    expect(wA.text()).toContain('op_a')
    expect(wA.text()).toContain('op_b')
    expect(wA.text()).toContain('未闭环告警 2')
    expect(wA.text()).toContain('未闭环故障 1')
    expect(wA.text()).toContain('进行中变更 3')
    expect(wA.text()).toContain('请重点盯防核心支付通道延迟抖动')
    expect(wA.text()).toContain('支付超时')
    expect(wA.find('[data-testid="handover-ack-btn-31"]').exists()).toBe(false)
    wA.unmount()

    // 2. Third-party operator op_c (even admin): NO ack button
    const piniaC = setUser('op_c', 'admin')
    vi.spyOn(api, 'get').mockResolvedValue(REAL_HANDOVER_FIXTURE)
    const wC = mount(ShiftHandoverPanel, { global: { plugins: [piniaC] } })
    await flushPromises()
    expect(wC.find('[data-testid="handover-ack-btn-31"]').exists()).toBe(false)
    wC.unmount()

    // 3. Designated incoming_operator op_b: sees ack button; 403 error is never treated as success
    const piniaB = setUser('op_b', 'operator')
    vi.spyOn(api, 'get').mockResolvedValue(REAL_HANDOVER_FIXTURE)
    const postSpy = vi.spyOn(api, 'post').mockRejectedValueOnce(new ApiError('仅指定接班人可确认签收', 403))
    const wB = mount(ShiftHandoverPanel, { global: { plugins: [piniaB] } })
    await flushPromises()
    const ackBtn = wB.get('[data-testid="handover-ack-btn-31"]')
    await ackBtn.trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith('/obs-collab/handovers/31/ack', { comment: '' })
    const ui = useUiStore()
    expect(ui.toasts.some((t) => t.type === 'error')).toBe(true)
    expect(ui.toasts.some((t) => t.type === 'success')).toBe(false)
    wB.unmount()
  })
})
