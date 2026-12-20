import { reactive, ref } from 'vue'
import { defineStore } from 'pinia'

export type ToastType = 'success' | 'error' | 'info' | 'warning'

export interface ToastItem {
  id: number
  text: string
  type: ToastType
}

export interface ErrorFallbackState {
  visible: boolean
  traceId: string
  isBackendId: boolean
  source: string
  message: string
  path: string
}
interface ConfirmOptions {
  title: string
  message: string
  code?: string
  confirmText?: string
  danger?: boolean
}

export interface ErrorFallbackOptions {
  traceId: string
  isBackendId: boolean
  source: string
  message: string
  path: string
}

export const useUiStore = defineStore('ui', () => {
  const toasts = ref<ToastItem[]>([])
  const timers = new Map<number, number>()
  let toastSeq = 0

  function dismissToast(id: number): void {
    const timer = timers.get(id)
    if (timer !== undefined) {
      window.clearTimeout(timer)
      timers.delete(id)
    }
    toasts.value = toasts.value.filter((toast) => toast.id !== id)
  }

  function notify(text: string, type: ToastType = 'info', duration = 3600): number {
    const id = ++toastSeq
    toasts.value.push({ id, text, type })
    // Keep a bounded stack so a failing poll cannot flood the screen.
    if (toasts.value.length > 5) {
      const oldest = toasts.value[0]
      if (oldest) dismissToast(oldest.id)
    }
    timers.set(
      id,
      window.setTimeout(() => dismissToast(id), duration),
    )
    return id
  }

  const confirmState = reactive({
    show: false,
    title: '',
    message: '',
    code: '',
    confirmText: '确认',
    danger: false,
  })
  let confirmResolver: ((value: boolean) => void) | null = null

  function confirmDialog(options: ConfirmOptions): Promise<boolean> {
    if (confirmResolver) {
      confirmResolver(false)
      confirmResolver = null
    }
    return new Promise<boolean>((resolve) => {
      confirmResolver = resolve
      confirmState.show = true
      confirmState.title = options.title
      confirmState.message = options.message
      confirmState.code = options.code ?? ''
      confirmState.confirmText = options.confirmText ?? '确认'
      confirmState.danger = Boolean(options.danger)
    })
  }

  function resolveConfirm(value: boolean): void {
    confirmState.show = false
    const resolver = confirmResolver
    confirmResolver = null
    resolver?.(value)
  }

  const errorFallback = reactive<ErrorFallbackState>({
    visible: false,
    traceId: '',
    isBackendId: false,
    source: '',
    message: '',
    path: '',
  })

  function showErrorFallback(options: ErrorFallbackOptions): void {
    errorFallback.visible = true
    errorFallback.traceId = options.traceId
    errorFallback.isBackendId = options.isBackendId
    errorFallback.source = options.source
    errorFallback.message = options.message
    errorFallback.path = options.path
  }

  function dismissErrorFallback(): void {
    errorFallback.visible = false
  }

  return {
    toasts,
    notify,
    dismissToast,
    confirmState,
    confirmDialog,
    resolveConfirm,
    errorFallback,
    showErrorFallback,
    dismissErrorFallback,
  }
})
