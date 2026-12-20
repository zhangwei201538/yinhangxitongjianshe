import { computed, ref } from 'vue'

/**
 * Shared singleton reactive guard tracking active Web SSH sessions across tabs.
 * Used by SshView to register/unregister live connections, and by BankOpsShell /
 * BankSubsystemShell to warn users before reloading or switching subsystems.
 */
const activeSessionCount = ref(0)
let beforeUnloadBound = false

function handleBeforeUnload(event: BeforeUnloadEvent): void {
  if (activeSessionCount.value <= 0) return
  event.preventDefault()
  // Modern browsers ignore custom text but require returnValue to trigger the prompt.
  event.returnValue = ''
}

function syncBeforeUnloadListener(): void {
  if (typeof window === 'undefined') return
  if (activeSessionCount.value > 0 && !beforeUnloadBound) {
    window.addEventListener('beforeunload', handleBeforeUnload)
    beforeUnloadBound = true
  } else if (activeSessionCount.value <= 0 && beforeUnloadBound) {
    window.removeEventListener('beforeunload', handleBeforeUnload)
    beforeUnloadBound = false
  }
}

export function setActiveSshSessionCount(count: number): void {
  activeSessionCount.value = Math.max(0, Math.floor(count))
  syncBeforeUnloadListener()
}

export function useSshSessionGuard() {
  const hasActiveSshSessions = computed(() => activeSessionCount.value > 0)
  return {
    activeSshSessionCount: computed(() => activeSessionCount.value),
    hasActiveSshSessions,
    setActiveSshSessionCount,
  }
}

/**
 * Confirm before leaving the current page/subsystem when active SSH sessions exist.
 * Falls back gracefully to true when there are no active sessions.
 */
export async function confirmLeaveIfActiveSsh(
  confirmFn: (options: { title: string; message: string; confirmText?: string; danger?: boolean }) => Promise<boolean>,
): Promise<boolean> {
  if (activeSessionCount.value <= 0) return true
  return confirmFn({
    title: '检测到活跃 SSH 终端会话',
    message: `当前仍有 ${activeSessionCount.value} 个活跃 Web SSH 会话。切换子系统将断开所有终端连接，确认继续离开吗？`,
    confirmText: '断开并离开',
    danger: true,
  })
}
