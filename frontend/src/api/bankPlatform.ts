import { api } from '@/api/client'

export type BankEnv = 'dev' | 'preprod' | 'prod'
export type AppRole = 'dev' | 'qa' | 'ops' | 'viewer' | 'admin'
export type VariableType = 'dynamic' | 'paas' | 'non_paas'
export type VariableLevel = 'common' | 'node'
export type VariableScopeType = 'env' | 'version'
export type WikiCategory = 'overview' | 'api' | 'deploy' | 'runbook' | 'postmortem'
export type PackageCategory = 'runtime' | 'dev_tool' | 'database' | 'middleware_patch' | 'os_patch'

function toQueryString(params: Record<string, string | number | boolean | null | undefined>): string {
  const usp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      usp.set(k, String(v))
    }
  }
  const str = usp.toString()
  return str ? `?${str}` : ''
}

// ---- Domain Types ------------------------------------------------------------------------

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

export interface AppVariableItem {
  id: number
  app_id: number
  var_type: VariableType
  level: VariableLevel
  target_node_id: number | null
  paas_group: string
  scope_type: VariableScopeType
  scope_ref: string
  key: string
  value: string
  is_secret: boolean
  description: string
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

export interface EffectiveVariableEntry {
  key: string
  value: string
  var_type: string
  level: string
  source_layer: string
  is_secret: boolean
  paas_group?: string
  description?: string
}

export interface EffectiveVariablesResponse {
  app_id: number
  env: string
  version_ref: string | null
  node_id: number | null
  variables: Record<string, EffectiveVariableEntry>
  items?: EffectiveVariableEntry[]
}

export interface ExcelPreviewRow {
  row_number: number
  action: 'add' | 'update' | 'skip' | 'error' | string
  key: string
  var_type?: string
  level?: string
  old_value?: string | null
  new_value?: string | null
  message?: string
}

export interface ExcelImportPreviewResponse {
  preview_token: string
  app_id: number
  scope_type: string
  scope_ref: string
  filename: string
  summary: {
    total: number
    add: number
    update: number
    skip: number
    error: number
  }
  rows: ExcelPreviewRow[]
}

export interface SystemCapabilities {
  registry_mode: 'simulation' | 'harbor' | string
  pipeline_live_enabled: boolean
  ai_audit?: Record<string, unknown>
  executors?: Record<string, unknown>
}

export interface ImageRecordItem {
  id: number
  app_id: number
  env: BankEnv
  registry_url: string
  image_name: string
  image_tag: string
  image_digest: string
  git_commit: string
  source_image_id: number | null
  promoted_from_env: string
  mode?: string
  simulated?: boolean
  created_by: string
  created_at: string | null
}

export interface ImagePromotionItem {
  id: number
  app_id: number
  source_image_id: number
  target_image_id: number
  source_env: string
  target_env: string
  image_digest: string
  bundle_id: number | null
  mode: string
  promoted_by: string
  created_at: string | null
}

export interface ReleaseBundleItem {
  id: number
  app_id: number
  version_ref: string
  image_record_id: number
  image_name?: string
  image_tag?: string
  image_digest: string
  change_summary: string
  change_doc: string
  variable_manual?: unknown
  package_media?: Array<Record<string, unknown>>
  qa_diff_report?: Record<string, unknown>
  bundle_sha256: string
  qa_signed_by: string
  qa_signed_at: string | null
  status: string
  mode?: string
  execution_mode?: string
  simulated?: boolean
  created_at: string | null
}

export interface PipelineStageConfig {
  id?: string
  name: string
  env?: string
  steps: Array<Record<string, unknown>>
}

export interface VisualPipelineItem {
  id: number
  app_id: number
  app_code?: string
  app_name?: string
  name: string
  description: string
  template_key: string
  stages: PipelineStageConfig[]
  execution_mode: 'simulation' | 'live' | string
  created_by: string
  created_at: string | null
  updated_at: string | null
}

export interface PipelineRunItem {
  id: number
  pipeline_id: number
  app_id: number
  version_ref: string
  status: string
  execution_mode: string
  submitted_by?: number | null
  submitted_by_username?: string
  triggered_by?: string
  qa_signed_by: string
  ops_approved_by: string
  dev_image_id: number | null
  preprod_image_id: number | null
  prod_image_id: number | null
  bundle_id: number | null
  announcement_id: number | null
  change_summary: string
  started_at: string | null
  finished_at: string | null
  allowed_actions?: string[]
  steps?: Array<Record<string, unknown>>
  bundle?: ReleaseBundleItem | null
}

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

export interface WikiPageItem {
  id: number
  app_id: number
  parent_id: number | null
  title: string
  slug: string
  category: WikiCategory | string
  version: number
  updated_by: string
  created_at: string | null
  updated_at: string | null
  content_md?: string
  children?: WikiPageItem[]
}

export interface WikiPageVersionItem {
  id: number
  page_id: number
  app_id: number
  version: number
  title: string
  category: WikiCategory | string
  content_md: string
  updated_by: string
  created_at: string | null
}

export interface WikiListResponse {
  app_id: number
  view: 'list' | 'tree'
  total: number
  items: WikiPageItem[]
}

export interface SoftwarePackageItem {
  id: number
  name: string
  category: PackageCategory | string
  version: string
  os_arch: string
  storage_mode: 'upload' | 'external_url' | string
  file_path: string
  external_url: string
  file_size: number
  sha256: string
  is_baseline: boolean
  status: 'active' | 'archived' | string
  release_notes: string
  uploaded_by: string
  download_count: number
  created_at: string | null
  updated_at: string | null
}

// ---- System Capabilities API -------------------------------------------------------------

export function getCapabilities(): Promise<SystemCapabilities> {
  return api.get<SystemCapabilities>('/system/capabilities')
}

// ---- Applications API --------------------------------------------------------------------

export function listAllApps(keyword?: string): Promise<BankApplicationBasic[]> {
  return api.get<BankApplicationBasic[]>(`/apps${toQueryString({ scope: 'all', keyword })}`)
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

export function revokePermissionGrant(grantId: number): Promise<{ revoked: boolean; id: number }> {
  return api.post<{ revoked: boolean; id: number }>(`/permissions/grants/${grantId}/revoke`, {})
}

export function revokePermission(permId: number): Promise<{ revoked: boolean; id: number }> {
  return api.del<{ revoked: boolean; id: number }>(`/permissions/${permId}`)
}

// ---- Variables API -----------------------------------------------------------------------

export function listVariables(params: {
  app_id: number
  scope_type?: VariableScopeType
  scope_ref?: string
  var_type?: VariableType
  level?: VariableLevel
  target_node_id?: number
}): Promise<AppVariableItem[]> {
  return api.get<AppVariableItem[]>(`/variables${toQueryString(params)}`)
}

export function getEffectiveVariables(params: {
  app_id: number
  env: BankEnv
  version_ref?: string
  node_id?: number
}): Promise<EffectiveVariablesResponse> {
  return api.get<EffectiveVariablesResponse>(`/variables/effective${toQueryString(params)}`)
}

export function createVariable(payload: {
  app_id: number
  var_type?: VariableType
  level?: VariableLevel
  target_node_id?: number | null
  paas_group?: string
  scope_type?: VariableScopeType
  scope_ref: string
  key: string
  value: string
  is_secret?: boolean
  description?: string
  change_reason?: string
}): Promise<AppVariableItem> {
  return api.post<AppVariableItem>('/variables', payload)
}

export function updateVariable(
  varId: number,
  payload: {
    var_type?: VariableType
    paas_group?: string
    value?: string
    is_secret?: boolean
    description?: string
    change_reason?: string
  },
): Promise<AppVariableItem> {
  return api.put<AppVariableItem>(`/variables/${varId}`, payload)
}

export function deleteVariable(varId: number, changeReason = ''): Promise<{ deleted: boolean; id: number }> {
  return api.del(`/variables/${varId}${toQueryString({ change_reason: changeReason })}`)
}

export function downloadVariableExcelTemplate(): Promise<void> {
  return api.download('/variables/excel/template', 'variables_template.xlsx')
}

export function exportVariablesExcel(params: {
  app_id: number
  scope_type: VariableScopeType
  scope_ref: string
  filename?: string
}): Promise<void> {
  const name = params.filename ?? `variables_${params.app_id}_${params.scope_type}_${params.scope_ref}.xlsx`
  return api.download(
    `/variables/excel/export${toQueryString({
      app_id: params.app_id,
      scope_type: params.scope_type,
      scope_ref: params.scope_ref,
    })}`,
    name,
  )
}

export function previewVariablesExcelImport(
  file: File,
  params: { app_id: number; scope_type: VariableScopeType; scope_ref: string },
): Promise<ExcelImportPreviewResponse> {
  const form = new FormData()
  form.append('file', file)
  form.append('app_id', String(params.app_id))
  form.append('scope_type', params.scope_type)
  form.append('scope_ref', params.scope_ref)
  return api.postFormData<ExcelImportPreviewResponse>('/variables/excel/import/preview', form)
}

export function commitVariablesExcelImport(payload: {
  preview_token: string
  change_reason?: string
  ignore_errors?: boolean
}): Promise<{ import_log_id: number; added_count: number; updated_count: number; skipped_count: number }> {
  return api.post('/variables/excel/import/commit', payload)
}

// ---- Registries & Frozen Bundles API -----------------------------------------------------

export function listRegistryImages(appId: number, env?: BankEnv): Promise<ImageRecordItem[]> {
  return api.get<ImageRecordItem[]>(`/registries/images${toQueryString({ app_id: appId, env })}`)
}

export function registerDevImage(payload: {
  app_id: number
  env?: 'dev'
  image_name: string
  image_tag: string
  image_digest: string
  git_commit?: string
}): Promise<ImageRecordItem> {
  return api.post<ImageRecordItem>('/registries/images', { env: 'dev', ...payload })
}

export function promoteRegistryImage(payload: {
  app_id: number
  source_image_id: number
  target_env: 'preprod' | 'prod'
  bundle_id?: number
  expected_digest?: string
}): Promise<ImagePromotionItem> {
  return api.post<ImagePromotionItem>('/registries/promote', payload)
}

export function listImagePromotions(appId: number): Promise<ImagePromotionItem[]> {
  return api.get<ImagePromotionItem[]>(`/registries/promotions${toQueryString({ app_id: appId })}`)
}

export function runQaSecondaryDiff(payload: {
  app_id: number
  version_ref: string
  change_doc: string
  target_env?: BankEnv
}): Promise<Record<string, unknown>> {
  return api.post('/registries/qa/secondary-diff', payload)
}

export function freezeReleaseBundle(payload: {
  app_id: number
  version_ref: string
  image_record_id: number
  change_summary: string
  change_doc: string
  package_media?: Array<Record<string, unknown>>
}): Promise<ReleaseBundleItem> {
  return api.post<ReleaseBundleItem>('/registries/bundles/freeze', payload)
}

export function listReleaseBundles(appId: number, versionRef?: string): Promise<ReleaseBundleItem[]> {
  return api.get<ReleaseBundleItem[]>(`/registries/bundles${toQueryString({ app_id: appId, version_ref: versionRef })}`)
}

export function getReleaseBundleDetail(bundleId: number): Promise<ReleaseBundleItem> {
  return api.get<ReleaseBundleItem>(`/registries/bundles/${bundleId}`)
}

export function exportReleaseBundle(bundleId: number): Promise<void> {
  return api.download(`/registries/bundles/${bundleId}/export`, `release_bundle_${bundleId}.json`)
}

// ---- Visual Pipelines API ----------------------------------------------------------------

export function getPipelineTemplates(): Promise<{
  templates: Array<Record<string, unknown>>
  step_catalog?: Array<Record<string, unknown>>
}> {
  return api.get('/pipelines/templates')
}

export function listPipelines(appId?: number): Promise<VisualPipelineItem[]> {
  return api.get<VisualPipelineItem[]>(`/pipelines${toQueryString({ app_id: appId })}`)
}

export function createPipeline(payload: {
  app_id: number
  name: string
  description?: string
  template_key?: string
  stages?: PipelineStageConfig[]
  execution_mode?: 'simulation' | 'live'
}): Promise<VisualPipelineItem> {
  return api.post<VisualPipelineItem>('/pipelines', payload)
}

export function getPipeline(pipelineId: number): Promise<VisualPipelineItem> {
  return api.get<VisualPipelineItem>(`/pipelines/${pipelineId}`)
}

export function updatePipeline(
  pipelineId: number,
  payload: {
    name?: string
    description?: string
    template_key?: string
    stages?: PipelineStageConfig[]
    execution_mode?: 'simulation' | 'live'
  },
): Promise<VisualPipelineItem> {
  return api.put<VisualPipelineItem>(`/pipelines/${pipelineId}`, payload)
}

export function deletePipeline(pipelineId: number): Promise<{ deleted: boolean; id: number }> {
  return api.del(`/pipelines/${pipelineId}`)
}

export function triggerPipelineRun(
  pipelineId: number,
  payload: {
    version_ref: string
    change_summary?: string
    change_doc?: string
    image_tag?: string
    git_commit?: string
    image_digest?: string
    package_media?: Array<Record<string, unknown>>
  },
): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/${pipelineId}/runs`, payload)
}

export function listPipelineRuns(params?: {
  app_id?: number
  pipeline_id?: number
  status?: string
  limit?: number
}): Promise<PipelineRunItem[]> {
  return api.get<PipelineRunItem[]>(`/pipelines/runs${toQueryString(params ?? {})}`)
}

export function getPipelineRunDetail(runId: number): Promise<PipelineRunItem> {
  return api.get<PipelineRunItem>(`/pipelines/runs/${runId}`)
}

export function getPipelineRunSteps(runId: number): Promise<Array<Record<string, unknown>>> {
  return api.get<Array<Record<string, unknown>>>(`/pipelines/runs/${runId}/steps`)
}

export function qaSignoffPipelineRun(
  runId: number,
  payload: { comment?: string; change_doc?: string; package_media?: Array<Record<string, unknown>> },
): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/qa-signoff`, payload)
}

export function opsApprovePipelineRun(runId: number, payload: { comment?: string }): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/ops-approve`, payload)
}

export function rollbackPipelineRun(runId: number, payload: { reason?: string }): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/rollback`, payload)
}

export function cancelPipelineRun(runId: number, payload?: { reason?: string }): Promise<PipelineRunItem> {
  return api.post<PipelineRunItem>(`/pipelines/runs/${runId}/cancel`, payload ?? {})
}

// ---- Collaborations & Notifications API --------------------------------------------------

export interface MentionCandidateItem {
  id: number
  username: string
  full_name: string
  role: string
  app_roles: string[]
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

// ---- Business Wiki API -------------------------------------------------------------------

export function listWikiPages(params: {
  app_id: number
  q?: string
  category?: WikiCategory
  view?: 'list' | 'tree'
}): Promise<WikiListResponse> {
  return api.get<WikiListResponse>(`/wiki${toQueryString(params)}`)
}

export function createWikiPage(payload: {
  app_id: number
  parent_id?: number | null
  title: string
  slug?: string
  category?: WikiCategory
  content_md?: string
}): Promise<WikiPageItem> {
  return api.post<WikiPageItem>('/wiki', payload)
}

export function getWikiPage(pageId: number): Promise<WikiPageItem> {
  return api.get<WikiPageItem>(`/wiki/${pageId}`)
}

export function updateWikiPage(
  pageId: number,
  payload: {
    parent_id?: number | null
    title?: string
    slug?: string
    category?: WikiCategory
    content_md?: string
  },
): Promise<WikiPageItem> {
  return api.put<WikiPageItem>(`/wiki/${pageId}`, payload)
}

export function deleteWikiPage(pageId: number): Promise<{ deleted: boolean; id: number }> {
  return api.del(`/wiki/${pageId}`)
}

export function listWikiVersions(pageId: number): Promise<WikiPageVersionItem[]> {
  return api.get<WikiPageVersionItem[]>(`/wiki/${pageId}/versions`)
}

export function getWikiVersion(pageId: number, version: number): Promise<WikiPageVersionItem> {
  return api.get<WikiPageVersionItem>(`/wiki/${pageId}/versions/${version}`)
}

export function restoreWikiVersion(pageId: number, version: number): Promise<WikiPageItem> {
  return api.post<WikiPageItem>(`/wiki/${pageId}/versions/${version}/restore`, {})
}

export function rollbackWikiVersion(pageId: number, version: number): Promise<WikiPageItem> {
  return api.post<WikiPageItem>(`/wiki/${pageId}/rollback/${version}`, {})
}

export function uploadWikiPageImage(
  pageId: number,
  file: File,
): Promise<{ page_id?: number; filename: string; url: string; size_bytes?: number }> {
  const form = new FormData()
  form.append('file', file)
  return api.postFormData(`/wiki/${pageId}/images`, form)
}

export function uploadWikiAttachment(
  appId: number,
  file: File,
): Promise<{ app_id: number; filename: string; url: string; size_bytes: number }> {
  const form = new FormData()
  form.append('file', file)
  return api.postFormData(`/wiki/attachments/upload?app_id=${appId}`, form)
}

// ---- Software Packages API ---------------------------------------------------------------

export function listPackages(params?: {
  category?: PackageCategory
  q?: string
  is_baseline?: boolean
  status?: 'active' | 'archived'
}): Promise<SoftwarePackageItem[]> {
  return api.get<SoftwarePackageItem[]>(`/packages${toQueryString(params ?? {})}`)
}

export function uploadPackage(
  file: File,
  meta: {
    name: string
    category: PackageCategory
    version: string
    os_arch?: string
    is_baseline?: boolean
    release_notes?: string
  },
): Promise<SoftwarePackageItem> {
  const form = new FormData()
  form.append('file', file)
  form.append('name', meta.name)
  form.append('category', meta.category)
  form.append('version', meta.version)
  if (meta.os_arch) form.append('os_arch', meta.os_arch)
  form.append('is_baseline', String(Boolean(meta.is_baseline)))
  if (meta.release_notes) form.append('release_notes', meta.release_notes)
  return api.postFormData<SoftwarePackageItem>('/packages/upload', form)
}

export function registerExternalPackage(payload: {
  name: string
  category: PackageCategory
  version: string
  os_arch?: string
  external_url: string
  file_size?: number
  sha256?: string
  is_baseline?: boolean
  release_notes?: string
}): Promise<SoftwarePackageItem> {
  return api.post<SoftwarePackageItem>('/packages/register', payload)
}

export function updatePackageStatus(
  pkgId: number,
  payload: { status: 'active' | 'archived'; is_baseline?: boolean },
): Promise<SoftwarePackageItem> {
  return api.patch<SoftwarePackageItem>(`/packages/${pkgId}/status`, payload)
}

export function downloadUploadedPackage(pkgId: number, filename: string): Promise<void> {
  return api.download(`/packages/${pkgId}/download`, filename)
}

export function getExternalPackageDownload(pkgId: number): Promise<{
  id: number
  name: string
  version: string
  os_arch: string
  storage_mode: string
  download_url: string
  sha256: string
  file_size: number
}> {
  return api.get(`/packages/${pkgId}/download`)
}

export function listPackageDownloads(
  pkgId: number,
  limit = 100,
): Promise<
  Array<{
    id: number
    package_id: number
    user_id: number | null
    username: string
    client_ip: string
    downloaded_at: string | null
  }>
> {
  return api.get(`/packages/${pkgId}/downloads${toQueryString({ limit })}`)
}
