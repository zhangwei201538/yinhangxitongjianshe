import { ref } from 'vue'
import { fetchInboxUnreadCount } from '@/api/itsm'
import { usePolling } from '@/composables/usePolling'
import { useAuthStore } from '@/stores/auth'

const INBOX_POLL_INTERVAL_MS = 30_000

/**
 * Visibility-aware polling for unified inbox unread badge and P1 unclaimed alert indicator.
 * Automatically pauses when the tab is hidden and refreshes immediately when visible again.
 */
export function useInboxUnread(intervalMs = INBOX_POLL_INTERVAL_MS) {
  const auth = useAuthStore()
  const unreadCount = ref(0)
  const p1UnclaimedCount = ref(0)

  async function refreshUnread(): Promise<void> {
    if (!auth.isAuthenticated) return
    const summary = await fetchInboxUnreadCount(auth.user?.username)
    if (summary.source === 'live') {
      unreadCount.value = summary.unread_count
      p1UnclaimedCount.value = summary.p1_unclaimed_count
    }
  }

  const polling = usePolling(refreshUnread, intervalMs, {
    immediate: true,
    enabled: () => auth.isAuthenticated,
  })

  function setUnreadCount(count: number): void {
    unreadCount.value = Math.max(0, count)
  }

  function setP1UnclaimedCount(count: number): void {
    p1UnclaimedCount.value = Math.max(0, count)
  }

  return {
    unreadCount,
    p1UnclaimedCount,
    refreshUnread,
    setUnreadCount,
    setP1UnclaimedCount,
    stopPolling: polling.stop,
  }
}
