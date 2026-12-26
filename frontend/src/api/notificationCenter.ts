import { api } from '@/api/client'

/**
 * Notification center API module.
 * Host ownership (C3): `itsm_hub` only. Secrets and sensitive fields are redacted.
 */
export type NotificationSeverity = 'info' | 'warning' | 'critical'
export type NotificationDeliveryMode = 'immediate' | 'digest'

export interface NotificationSubscriptionRecord {
  id: number
  username: string
  event_type: string
  min_severity: NotificationSeverity | string
  channels: string[]
  delivery_mode: NotificationDeliveryMode | string
  enabled: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface NotificationPreferenceRecord {
  id: number | null
  username: string
  timezone: string
  dnd_enabled: boolean
  dnd_start: string | null
  dnd_end: string | null
  digest_enabled: boolean
  digest_frequency: string
  digest_hour: number
  digest_minute: number
  created_at: string | null
  updated_at: string | null
}

export interface NotificationOncallRecord {
  id: number
  principal_username: string
  agent_username: string
  starts_at: string
  ends_at: string
  enabled: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface NotificationDeliveryRecord {
  id: number
  alert_event_id: number | null
  source_outbox_id: number | null
  event_type: string
  severity: string
  recipient: string
  principal_username: string
  on_call_routed: boolean
  channel: string
  title: string
  message: string
  status: string
  delivery_mode: string
  dedupe_key: string
  correlation_id: string
  attempts: number
  max_attempts: number
  next_attempt_at: string | null
  last_error: string | null
  digest_id: number | null
  created_at: string
  updated_at: string
  delivered_at: string | null
}

export interface NotificationDeliveryAttemptRecord {
  id: number
  delivery_id: number
  attempt_no: number
  channel: string
  status: string
  error: string | null
  correlation_id: string
  attempted_at: string
}

export interface NotificationDigestRecord {
  id: number
  username: string
  window_start: string
  window_end: string
  scheduled_for: string
  status: string
  item_count: number
  attempts: number
  max_attempts: number
  last_error: string | null
  correlation_id: string
  dedupe_key: string
  created_at: string
  updated_at: string
  sent_at: string | null
}

export interface NotificationPreferenceUpdate {
  timezone?: string
  dnd_enabled?: boolean
  dnd_start?: string
  dnd_end?: string
  digest_enabled?: boolean
  digest_frequency?: string
  digest_hour?: number
  digest_minute?: number
}

export interface NotificationSubscriptionCreate {
  username?: string
  event_type: string
  min_severity: string
  channels: string[]
  delivery_mode: string
  enabled: boolean
}

export interface NotificationDigestRunSummary {
  digests_generated?: number
  digests_attempted?: number
  digests_sent?: number
  digest_failures?: number
  deliveries_attempted?: number
  deliveries_sent?: number
  deliveries_failed?: number
}

/**
 * Client-side defensive redaction for display. Server already applies _safe_error_text;
 * this ensures any accidental credential-shaped string never renders in the browser.
 */
export function redactSensitiveText(input: string | null | undefined, maxLength = 400): string {
  const raw = (input || '').trim()
  if (!raw) return ''
  const redacted = raw
    .replace(/BEGIN [A-Z ]*PRIVATE KEY[\s\S]*?(END [A-Z ]*PRIVATE KEY)?/g, '[REDACTED PRIVATE KEY]')
    .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer [REDACTED]')
    .replace(/(password|passwd|secret|token|api_key|credential)\s*[:=]\s*[^\s,;]+/gi, '$1=[REDACTED]')
  return redacted.length > maxLength ? `${redacted.slice(0, maxLength)}…` : redacted
}

export const notificationCenterApi = {
  listSubscriptions: () =>
    api.get<{ items: NotificationSubscriptionRecord[]; total: number }>('/notifications/subscriptions'),
  createSubscription: (payload: NotificationSubscriptionCreate) =>
    api.post<NotificationSubscriptionRecord>('/notifications/subscriptions', payload),
  updateSubscription: (
    id: number,
    payload: Partial<Omit<NotificationSubscriptionCreate, 'username'>> & { username?: string },
  ) => api.put<NotificationSubscriptionRecord>(`/notifications/subscriptions/${id}`, payload),
  deleteSubscription: (id: number) => api.del<{ deleted: boolean; id: number }>(`/notifications/subscriptions/${id}`),
  getPreferences: () => api.get<NotificationPreferenceRecord>('/notifications/preferences'),
  updatePreferences: (payload: NotificationPreferenceUpdate) =>
    api.put<NotificationPreferenceRecord>('/notifications/preferences', payload),
  listOncall: () => api.get<{ items: NotificationOncallRecord[]; total: number }>('/notifications/on-call'),
  createOncall: (payload: {
    principal_username: string
    agent_username: string
    starts_at: string
    ends_at: string
    enabled?: boolean
  }) => api.post<NotificationOncallRecord>('/notifications/on-call', payload),
  updateOncall: (
    id: number,
    payload: Partial<{
      principal_username: string
      agent_username: string
      starts_at: string
      ends_at: string
      enabled: boolean
    }>,
  ) => api.put<NotificationOncallRecord>(`/notifications/on-call/${id}`, payload),
  deleteOncall: (id: number) => api.del<{ deleted: boolean; id: number }>(`/notifications/on-call/${id}`),
  listDeliveries: () => api.get<{ items: NotificationDeliveryRecord[]; total: number }>('/notifications/deliveries'),
  listDeliveryAttempts: (deliveryId: number) =>
    api.get<{ items: NotificationDeliveryAttemptRecord[]; total: number }>(
      `/notifications/deliveries/${deliveryId}/attempts`,
    ),
  listDigests: () => api.get<{ items: NotificationDigestRecord[]; total: number }>('/notifications/digests'),
  runDigests: () => api.post<NotificationDigestRunSummary>('/notifications/digests/run', {}),
}
