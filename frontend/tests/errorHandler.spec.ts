import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createApp, h } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { installGlobalErrorHandlers, isBenignBrowserError } from '@/appBootstrap'
import GlobalErrorFallback from '@/components/GlobalErrorFallback.vue'
import { useUiStore } from '@/stores/ui'

describe('global frontend error handler', () => {
  let cleanup: (() => void) | null = null

  beforeEach(() => {
    setActivePinia(createPinia())
  })

  afterEach(() => {
    cleanup?.()
    cleanup = null
    vi.restoreAllMocks()
  })

  it('notifies once per error for Vue render exceptions and unhandled rejections', () => {
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})

    const app = createApp(() => {
      throw new Error('render boom')
    })
    cleanup = installGlobalErrorHandlers(app, ui)

    const host = document.createElement('div')
    app.mount(host)

    expect(notifySpy).toHaveBeenCalledTimes(1)
    expect(notifySpy.mock.calls[0][0]).toContain('render boom')
    expect(notifySpy.mock.calls[0][1]).toBe('error')
    expect(ui.errorFallback.visible).toBe(true)
    expect(ui.errorFallback.isBackendId).toBe(false)

    // Duplicate error within throttle window must not duplicate toast
    app.config.errorHandler?.(new Error('render boom'), null, 'render')
    expect(notifySpy).toHaveBeenCalledTimes(1)

    // Unhandled promise rejection
    const rejEvent = new Event('unhandledrejection') as PromiseRejectionEvent
    Object.defineProperty(rejEvent, 'reason', { value: new Error('async boom') })
    window.dispatchEvent(rejEvent)

    expect(notifySpy).toHaveBeenCalledTimes(2)
    expect(notifySpy.mock.calls[1][0]).toContain('async boom')
    expect(consoleSpy).toHaveBeenCalled()
  })

  it('filters benign ResizeObserver loop noise without notifying or showing fallback', () => {
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')
    const app = createApp(() => h('div'))
    cleanup = installGlobalErrorHandlers(app, ui)

    expect(isBenignBrowserError(new Error('ResizeObserver loop limit exceeded'))).toBe(true)
    expect(isBenignBrowserError('ResizeObserver loop completed with undelivered notifications.')).toBe(true)
    expect(isBenignBrowserError(new Error('real crash'))).toBe(false)

    const errEvent = new ErrorEvent('error', {
      message: 'ResizeObserver loop completed with undelivered notifications.',
    })
    window.dispatchEvent(errEvent)

    expect(notifySpy).not.toHaveBeenCalled()
    expect(ui.errorFallback.visible).toBe(false)
  })

  it('surfaces backend ApiError correlationId in GlobalErrorFallback component', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const ui = useUiStore()
    vi.spyOn(console, 'error').mockImplementation(() => {})

    const app = createApp(() => h('div'))
    cleanup = installGlobalErrorHandlers(app, ui)

    const apiErr = new ApiError('服务端内部错误', 500, null, 'CID-BANK-987654')
    app.config.errorHandler?.(apiErr, null, 'setup')

    expect(ui.errorFallback.visible).toBe(true)
    expect(ui.errorFallback.isBackendId).toBe(true)
    expect(ui.errorFallback.traceId).toBe('CID-BANK-987654')

    const wrapper = mount(GlobalErrorFallback, { global: { plugins: [pinia] } })
    expect(wrapper.text()).toContain('后端追踪号')
    expect(wrapper.text()).toContain('CID-BANK-987654')
    expect(wrapper.text()).toContain('服务端内部错误')

    await wrapper.get('[data-testid="global-error-close"]').trigger('click')
    expect(ui.errorFallback.visible).toBe(false)
  })
})
