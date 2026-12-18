import { createPinia, setActivePinia } from 'pinia'
import { createApp, defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { installGlobalErrorHandlers } from '@/appBootstrap'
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

    const Broken = defineComponent({
      setup() {
        throw new Error('render boom')
      },
      render() {
        return h('div')
      },
    })

    const app = createApp(Broken)
    cleanup = installGlobalErrorHandlers(app, ui)

    const host = document.createElement('div')
    app.mount(host)

    expect(notifySpy).toHaveBeenCalledTimes(1)
    expect(notifySpy.mock.calls[0][0]).toContain('render boom')
    expect(notifySpy.mock.calls[0][1]).toBe('error')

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
})
