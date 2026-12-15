// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'
import BaseModal from '@/components/BaseModal.vue'
import { isTopModal, modalStackSize, popModal, pushModal } from '@/composables/modalStack'

describe('modalStack', () => {
  it('tracks nesting order and size', () => {
    const first = pushModal()
    const second = pushModal()
    expect(modalStackSize()).toBe(2)
    expect(isTopModal(second)).toBe(true)
    expect(isTopModal(first)).toBe(false)
    popModal(second)
    expect(modalStackSize()).toBe(1)
    expect(isTopModal(first)).toBe(true)
    popModal(first)
    expect(modalStackSize()).toBe(0)
  })
})

describe('BaseModal scroll lock and Escape', () => {
  afterEach(() => {
    document.body.style.overflow = ''
  })

  it('keeps body locked until the last nested modal closes', async () => {
    const first = ref(true)
    const second = ref(true)
    const Host = defineComponent({
      components: { BaseModal },
      setup: () => ({ first, second }),
      template: `
        <div>
          <BaseModal v-if="first" title="outer"><input aria-label="outer input" /></BaseModal>
          <BaseModal v-if="second" title="inner"><input aria-label="inner input" /></BaseModal>
        </div>`,
    })
    const wrapper = mount(Host, { attachTo: document.body })
    await nextTick()
    expect(document.body.style.overflow).toBe('hidden')

    second.value = false
    await nextTick()
    expect(document.body.style.overflow).toBe('hidden')

    first.value = false
    await nextTick()
    expect(document.body.style.overflow).toBe('')

    wrapper.unmount()
  })

  it('stops Escape from propagating to window-level drawer/sidebar handlers', async () => {
    const windowHandler = vi.fn()
    window.addEventListener('keydown', windowHandler)
    try {
      const wrapper = mount(BaseModal, {
        props: { title: 'modal' },
        slots: { default: '<input aria-label="field" />' },
        attachTo: document.body,
      })
      await nextTick()
      // BaseModal teleports to body, so query the document rather than wrapper.
      const field = document.querySelector('input[aria-label="field"]') as HTMLInputElement
      field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      expect(windowHandler).not.toHaveBeenCalled()
      wrapper.unmount()
    } finally {
      window.removeEventListener('keydown', windowHandler)
    }
  })
})
