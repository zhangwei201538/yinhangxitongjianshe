import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import DualControlModal from '@/components/DualControlModal.vue'
import DangerConfirmModal from '@/components/DangerConfirmModal.vue'

describe('DualControlModal', () => {
  it('renders accessible dialog attributes and closes on Escape', async () => {
    const wrapper = mount(DualControlModal, {
      props: {
        open: true,
        applicant: 'alice',
      },
    })

    const dialog = wrapper.get('[data-testid="dual-control-modal"]')
    expect(dialog.attributes('role')).toBe('dialog')
    expect(dialog.attributes('aria-modal')).toBe('true')
    expect(dialog.attributes('aria-labelledby')).toBe('dual-control-modal-title')
    expect(dialog.attributes('aria-describedby')).toBe('dual-control-modal-desc')

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(wrapper.emitted('cancel')).toHaveLength(1)
  })

  it('blocks self-review when reviewer matches applicant', async () => {
    const wrapper = mount(DualControlModal, {
      props: {
        open: true,
        applicant: 'dev_user',
      },
    })

    await wrapper.get('input[aria-label="变更单号 CR"]').setValue('CR-2026-1001')
    await wrapper.get('input[aria-label="复核人账号"]').setValue('dev_user')
    await wrapper.get('textarea[aria-label="审批意见"]').setValue('确认核验通过并放行生产')

    expect(wrapper.get('[role="alert"]').text()).toContain('SoD')
    expect(wrapper.get('[data-testid="dual-control-confirm-btn"]').attributes('disabled')).toBeDefined()
  })

  it('emits confirm payload when CR, reviewer, and comment are valid', async () => {
    const wrapper = mount(DualControlModal, {
      props: {
        open: true,
        applicant: 'dev_user',
      },
    })

    await wrapper.get('input[aria-label="变更单号 CR"]').setValue('CR-2026-2002')
    await wrapper.get('input[aria-label="复核人账号"]').setValue('qa_reviewer')
    await wrapper.get('textarea[aria-label="审批意见"]').setValue('已完成双人复核与配置差异校验')

    const btn = wrapper.get('[data-testid="dual-control-confirm-btn"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('confirm')?.[0]).toEqual([
      {
        changeRequestId: 'CR-2026-2002',
        reviewer: 'qa_reviewer',
        comment: '已完成双人复核与配置差异校验',
      },
    ])
  })
})

describe('DangerConfirmModal', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('enforces countdown and exact target resource name match before confirming', async () => {
    const wrapper = mount(DangerConfirmModal, {
      props: {
        open: true,
        targetName: 'prod-core-db-01',
        countdownSeconds: 3,
      },
    })

    const dialog = wrapper.get('[data-testid="danger-confirm-modal"]')
    expect(dialog.attributes('role')).toBe('alertdialog')
    expect(dialog.attributes('aria-modal')).toBe('true')

    const input = wrapper.get('input[aria-label="输入目标资源名称以确认"]')
    const btn = wrapper.get('[data-testid="danger-confirm-btn"]')

    // Matching name alone must still be disabled during countdown
    await input.setValue('prod-core-db-01')
    expect(btn.attributes('disabled')).toBeDefined()

    // Advance countdown to zero
    vi.advanceTimersByTime(3000)
    await nextTick()
    expect(btn.attributes('disabled')).toBeUndefined()

    // Wrong name disables confirm again
    await input.setValue('wrong-db')
    expect(btn.attributes('disabled')).toBeDefined()

    // Exact name re-enables and emits confirm
    await input.setValue('prod-core-db-01')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('confirm')).toHaveLength(1)
  })

  it('closes on Escape key', async () => {
    const wrapper = mount(DangerConfirmModal, {
      props: {
        open: true,
        targetName: 'aam-rsa-key-01',
        countdownSeconds: 2,
      },
    })

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(wrapper.emitted('cancel')).toHaveLength(1)
  })
})
