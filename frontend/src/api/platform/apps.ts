import { api } from '@/api/client'
import { type BankEnv, type MentionCandidateItem, toQueryString } from '@/api/platform/common'

export interface AppBasicItem {
  id: number
  code: string
  name: string
  department: string
  tier: string
  status: string
}

export interface BankApplicationBasic {
  id: number
  code: string
  name: string
  department: string
  tier: string
  owner_user_id: number | null
  owner_username: string
  dev_owner?: string
  qa_owner?: string
  ops_owner?: string
  status: string
}

export interface BoundServerItem {
  binding_id: number
  app_id: number
  server_id: number
  hostname: string
  ip: string
  port: number
  group_name: string
  region: string
  status: string
  env: BankEnv
  role_label: string
  cpu_usage: number
  mem_usage: number
  disk_usage: number
  created_at: string | null
}

export interface BankApplication extends BankApplicationBasic {
  description: string
  dev_registry: string
  preprod_registry: string
  prod_registry: string
  gitea_repo?: string
  coolify_app_uuid?: string
  traefik_domain?: string
  architecture_type: 'mermaid' | 'image' | string
  architecture_mermaid: string
  architecture_image_url: string
  created_by: string
  created_at: string | null
  updated_at: string | null
  servers?: BoundServerItem[]
  my_roles?: string[]
  my_envs?: string[]
}

export interface AppServerBindPayload {
  server_id: number
  env?: BankEnv
  role_label?: string
}

export interface ApplicationCreatePayload {
  code: string
  name: string
  department?: string
  tier?: string
  owner_user_id?: number | null
  dev_owner?: string
  qa_owner?: string
  ops_owner?: string
  description?: string
  dev_registry?: string
  preprod_registry?: string
  prod_registry?: string
  gitea_repo?: string
  coolify_app_uuid?: string
  traefik_domain?: string
  server_ids?: number[]
  servers?: AppServerBindPayload[]
}

export interface ApplicationUpdatePayload {
  name?: string
  department?: string
  tier?: string
  owner_user_id?: number | null
  dev_owner?: string
  qa_owner?: string
  ops_owner?: string
  description?: string
  dev_registry?: string
  preprod_registry?: string
  prod_registry?: string
  gitea_repo?: string
  coolify_app_uuid?: string
  traefik_domain?: string
  status?: string
}

export interface AppAnnouncementItem {
  id: number
  app_id: number
  title: string
  content: string
  planned_update_time: string | null
  env: string
  severity: 'info' | 'warning' | 'critical' | string
  is_pinned: boolean
  created_by: string
  created_at: string | null
}

export interface PermissionRequestPayload {
  app_id: number
  role: 'dev' | 'qa' | 'ops' | 'viewer'
  envs: BankEnv[] | string
  duration_days?: number | null
  expires_at?: string | null
  reason?: string
}

export interface PermissionRequestItem {
  id: number
  app_id: number
  app_code: string
  app_name: string
  applicant_user_id: number
  applicant_username: string
  role: string
  envs: string
  env_list: string[]
  duration_days: number | null
  requested_expires_at: string | null
  reason: string
  status: 'pending' | 'approved' | 'rejected' | string
  reviewer_user_id: number | null
  reviewer_username: string
  review_comment: string
  reviewed_at: string | null
  created_at: string | null
}

export interface ActivePermissionItem {
  id: number
  app_id: number
  app_code: string
  app_name: string
  user_id: number
  role: string
  envs: string
  env_list: string[]
  granted_by: string
  expires_at: string | null
  is_active: boolean
  created_at: string | null
  updated_at: string | null
}

// ---- Applications API --------------------------------------------------------------------

export function listAllApps(keyword?: string): Promise<AppBasicItem[]> {
  return api.get<AppBasicItem[]>(`/apps${toQueryString({ scope: 'all', keyword })}`)
}

export function listMyApps(): Promise<BankApplication[]> {
  return api.get<BankApplication[]>('/apps/my')
}

export function listApps(keyword?: string): Promise<BankApplication[]> {
  return api.get<BankApplication[]>(`/apps${toQueryString({ keyword })}`)
}

export function createApp(payload: ApplicationCreatePayload): Promise<BankApplication> {
  return api.post<BankApplication>('/apps', payload)
}

export function getAppDetail(appId: number): Promise<BankApplication> {
  return api.get<BankApplication>(`/apps/${appId}`)
}

export function updateApp(appId: number, payload: ApplicationUpdatePayload): Promise<BankApplication> {
  return api.put<BankApplication>(`/apps/${appId}`, payload)
}

export function listAppServers(appId: number): Promise<BoundServerItem[]> {
  return api.get<BoundServerItem[]>(`/apps/${appId}/servers`)
}

export function bindAppServers(
  appId: number,
  payload: { server_ids?: number[]; servers?: AppServerBindPayload[]; env?: BankEnv; replace?: boolean },
): Promise<BoundServerItem[]> {
  return api.post<BoundServerItem[]>(`/apps/${appId}/servers`, payload)
}

export function updateAppArchitecture(
  appId: number,
  payload: { architecture_type: 'mermaid' | 'image'; architecture_mermaid?: string },
): Promise<{
  app_id: number
  architecture_type: string
  architecture_mermaid: string
  architecture_image_url: string
}> {
  return api.put(`/apps/${appId}/architecture`, payload)
}

export function uploadAppArchitecture(appId: number, file: File): Promise<{ architecture_image_url: string }> {
  const form = new FormData()
  form.append('file', file)
  return api.postFormData(`/apps/${appId}/architecture/upload`, form)
}

export function listAppMembers(appId: number): Promise<MentionCandidateItem[]> {
  return api.get<MentionCandidateItem[]>(`/apps/${appId}/members`)
}

export function listAppAnnouncements(appId: number): Promise<AppAnnouncementItem[]> {
  return api.get<AppAnnouncementItem[]>(`/apps/${appId}/announcements`)
}

export function createAppAnnouncement(
  appId: number,
  payload: {
    title: string
    content?: string
    planned_update_time?: string | null
    env?: string
    severity?: 'info' | 'warning' | 'critical'
    is_pinned?: boolean
  },
): Promise<AppAnnouncementItem> {
  return api.post<AppAnnouncementItem>(`/apps/${appId}/announcements`, payload)
}

export function updateAppAnnouncement(
  appId: number,
  annId: number,
  payload: {
    title?: string
    content?: string
    planned_update_time?: string | null
    env?: string
    severity?: 'info' | 'warning' | 'critical'
    is_pinned?: boolean
  },
): Promise<AppAnnouncementItem> {
  return api.put<AppAnnouncementItem>(`/apps/${appId}/announcements/${annId}`, payload)
}

export function deleteAppAnnouncement(appId: number, annId: number): Promise<{ deleted: boolean; id: number }> {
  return api.del<{ deleted: boolean; id: number }>(`/apps/${appId}/announcements/${annId}`)
}

// ---- Permissions API ---------------------------------------------------------------------

export function createPermissionRequest(payload: PermissionRequestPayload): Promise<PermissionRequestItem> {
  return api.post<PermissionRequestItem>('/permissions/requests', payload)
}

export function listMyPermissionRequests(): Promise<PermissionRequestItem[]> {
  return api.get<PermissionRequestItem[]>('/permissions/requests/mine')
}

export function listPendingPermissionRequests(): Promise<PermissionRequestItem[]> {
  return api.get<PermissionRequestItem[]>('/permissions/requests/pending')
}

export function reviewPermissionRequest(
  reqId: number,
  payload: { action: 'approve' | 'reject'; comment?: string; duration_days?: number; expires_at?: string },
): Promise<PermissionRequestItem> {
  return api.post<PermissionRequestItem>(`/permissions/requests/${reqId}/review`, payload)
}

export function listMyActivePermissions(): Promise<ActivePermissionItem[]> {
  return api.get<ActivePermissionItem[]>('/permissions/my')
}

export function listAppPermissionGrants(appId: number): Promise<Array<ActivePermissionItem & { username?: string }>> {
  return api.get<Array<ActivePermissionItem & { username?: string }>>(`/permissions/apps/${appId}/grants`)
}

export function revokePermissionGrant(
  grantId: number,
  payload: { reason: string },
): Promise<{ revoked: boolean; id: number; revoked_by?: string }> {
  return api.post<{ revoked: boolean; id: number; revoked_by?: string }>(`/permissions/grants/${grantId}/revoke`, {
    reason: payload.reason.trim(),
  })
}

export function revokeMyPermission(
  permId: number,
  payload?: { reason?: string },
): Promise<{ revoked: boolean; id: number }> {
  const trimmed = payload?.reason?.trim()
  return api.post<{ revoked: boolean; id: number }>(
    `/permissions/my/${permId}/revoke`,
    trimmed ? { reason: trimmed } : {},
  )
}
