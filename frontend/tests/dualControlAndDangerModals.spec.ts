import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import DualControlModal from '@/components/DualControlModal.vue'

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
