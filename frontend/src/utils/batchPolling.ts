export const TERMINAL_BATCH_STATUSES = ['completed', 'partial_failed', 'failed'] as const
export type TerminalBatchStatus = (typeof TERMINAL_BATCH_STATUSES)[number]

/** Hard cap for a single job's status polling (5 minutes). */
export const DETAIL_POLL_TIMEOUT_MS = 5 * 60 * 1000

export function isTerminalStatus(status: string): status is TerminalBatchStatus {
  return (TERMINAL_BATCH_STATUSES as readonly string[]).includes(status)
}

/** Exponential backoff capped at 5 seconds: 500ms, 750ms, 1.1s, 1.7s, 2.5s, 3.8s, 5s... */
export function backoffDelay(attempt: number, baseMs = 500, maxMs = 5000): number {
  if (attempt <= 0) return baseMs
  return Math.min(maxMs, Math.round(baseMs * Math.pow(1.5, attempt)))
}

export function isDeadlineExceeded(deadline: number, now = Date.now()): boolean {
  return now >= deadline
}
