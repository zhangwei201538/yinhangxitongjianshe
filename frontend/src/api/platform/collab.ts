import { api } from '@/api/client'
import { type MentionCandidateItem, toQueryString } from '@/api/platform/common'
import type { WikiPageItem } from '@/api/platform/wiki'

export interface CollaborationCommentItem {
  id: number
  collaboration_id: number
  author_user_id: number | null
  author_username: string
  content: string
  mentions: string[]
  created_at: string | null
}

export interface AlertCollaborationItem {
  id: number
  app_id: number
  app_code: string
  app_name: string
  alert_event_id: number | null
  title: string
  severity: 'info' | 'warning' | 'critical' | string
  status: 'open' | 'investigating' | 'resolved' | string
  summary: string
  assignee_user_id: number | null
  assignee_username: string
  created_by: string
  promoted_wiki_id: number | null
  comment_count: number
  created_at: string | null
  updated_at: string | null
  comments?: CollaborationCommentItem[]
  alert_event?: Record<string, unknown>
}

export interface NotificationItem {
  id: number
  user_id: number
  category: string
  title: string
  content: string
  link_path: string
  is_read: boolean
  created_at: string | null
}

export interface NotificationListResponse {
  unread_count: number
  total: number
  items: NotificationItem[]
}

export function listMentionCandidates(appId: number): Promise<MentionCandidateItem[]> {
  return api.get<MentionCandidateItem[]>(`/collaborations/mention-candidates${toQueryString({ app_id: appId })}`)
}

export function listCollaborations(params?: {
  app_id?: number
  status?: string
  severity?: string
}): Promise<AlertCollaborationItem[]> {
  return api.get<AlertCollaborationItem[]>(`/collaborations${toQueryString(params ?? {})}`)
}

export function createCollaboration(payload: {
  app_id?: number
  alert_event_id?: number
  title?: string
  severity?: string
  summary?: string
  assignee_user_id?: number
}): Promise<AlertCollaborationItem> {
  return api.post<AlertCollaborationItem>('/collaborations', payload)
}

export function getCollaboration(collabId: number): Promise<AlertCollaborationItem> {
  return api.get<AlertCollaborationItem>(`/collaborations/${collabId}`)
}

export function addCollaborationComment(collabId: number, content: string): Promise<CollaborationCommentItem> {
  return api.post<CollaborationCommentItem>(`/collaborations/${collabId}/comments`, { content })
}

export function updateCollaborationStatus(
  collabId: number,
  payload: { status: 'open' | 'investigating' | 'resolved'; summary?: string; assignee_user_id?: number },
): Promise<AlertCollaborationItem> {
  return api.patch<AlertCollaborationItem>(`/collaborations/${collabId}/status`, payload)
}

export function promoteCollaborationToWiki(
  collabId: number,
  payload?: { title?: string; parent_id?: number; extra_notes?: string },
): Promise<{ collaboration_id: number; status: string; promoted_wiki_id: number; wiki_page: WikiPageItem }> {
  return api.post(`/collaborations/${collabId}/promote-to-wiki`, payload ?? {})
}

export function listNotifications(params?: {
  unread_only?: boolean
  category?: string
  limit?: number
}): Promise<NotificationListResponse> {
  return api.get<NotificationListResponse>(`/notifications${toQueryString(params ?? {})}`)
}

export function markNotificationRead(notifId: number): Promise<NotificationItem> {
  return api.post<NotificationItem>(`/notifications/${notifId}/read`, {})
}

export function markAllNotificationsRead(): Promise<{ marked_read: number }> {
  return api.post<{ marked_read: number }>('/notifications/read-all', {})
}
