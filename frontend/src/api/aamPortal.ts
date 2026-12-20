import { api } from './client'

export interface AamOverviewResponse {
  kpis: {
    active_clients: number
    active_sessions: number
    blocked_events: number
    active_kid: string
    mfa_required: boolean
    pkce_s256_required: boolean
  }
  demo_seeded?: boolean
  data_source?: 'seeded_demo' | 'mixed' | 'live'
  mfa_enrolled_users?: number
  mfa_unenrolled_users?: number
  recent_audits: AamAuditItem[]
}

export interface AamOidcClientItem {
  id: number
  client_id: string
  client_name: string
  app_code: string
  redirect_uris: string[]
  grant_types: string[]
  scopes: string
  require_pkce: boolean
  token_auth_method: string
  token_ttl_minutes: number
  owner: string
  status: string
  created_at: string | null
  updated_at: string | null
  client_secret?: string
}

export interface AamRbacItem {
  id?: number
  role_code: string
  role_name: string
  app_code: string
  permissions: string[]
  sod_conflicts: string[]
  description: string
  updated_by?: string
  updated_at?: string | null
}

export interface AamPolicyConfig {
  mfa_required: boolean
  mfa_methods: string[]
  supported_mfa_methods?: string[]
  pkce_s256_required: boolean
  session_timeout_minutes: number
  idle_lock_minutes: number
  max_concurrent_sessions: number
  password_rotation_days: number
  password_rotation_enforced?: boolean
  mfa_enforce_dual_control?: boolean
  mfa_enforce_high_risk_login?: boolean
  updated_by?: string
  updated_at?: string | null
}

export interface AamMfaStatus {
  username: string
  enrolled: boolean
  confirmed: boolean
  created_at: string | null
  confirmed_at: string | null
}

export interface AamAuditVerifyResult {
  ok: boolean
  checked: number
  first_break_id: number | null
}

export interface AamPurgeDemoResult {
  dry_run: boolean
  sessions_to_delete: number
  audits_to_delete: number
  deleted_sessions: number
  deleted_audits: number
}

export interface AamSigningKeyItem {
  id: number
  kid: string
  algorithm: string
  fingerprint_sha256: string
  public_jwk: Record<string, unknown>
  status: string
  created_at: string | null
  rotated_at: string | null
  expires_at: string | null
}

export interface AamSessionItem {
  session_id: string
  subject: string
  username: string
  display_name: string
  role: string
  client_id: string
  ip_address: string
  user_agent: string
  mfa_verified: boolean
  status: string
  created_at: string | null
  expires_at: string | null
  revoked_at: string | null
  revoked_by: string | null
}

export interface AamAuditItem {
  id: number
  event_type: string
  actor: string
  subject?: string
  client_id: string
  ip_address?: string
  status: string
  detail: string
  prev_hash?: string
  entry_hash?: string
  created_at: string | null
}

export function fetchAamOverview() {
  return api.get<AamOverviewResponse>('/aam/overview')
}

export function listAamClients() {
  return api.get<{ items: AamOidcClientItem[] }>('/aam/clients')
}

export function createAamClient(payload: {
  client_id: string
  client_name: string
  app_code: string
  client_secret?: string
  redirect_uris: string[]
  scopes: string
  require_pkce: boolean
  token_ttl_minutes: number
  owner: string
}) {
  return api.post<AamOidcClientItem>('/aam/clients', payload)
}

export function updateAamClient(clientId: string, payload: Partial<AamOidcClientItem> & { rotate_secret?: boolean }) {
  return api.put<AamOidcClientItem>(`/aam/clients/${encodeURIComponent(clientId)}`, payload)
}

export function deleteAamClient(clientId: string) {
  return api.del<{ ok: boolean }>(`/aam/clients/${encodeURIComponent(clientId)}`)
}

export function listAamRbac() {
  return api.get<{ enforced?: boolean; enforcement_note?: string; items: AamRbacItem[] }>('/aam/rbac')
}

export function saveAamRbac(items: AamRbacItem[]) {
  return api.put<{ enforced?: boolean; enforcement_note?: string; items: AamRbacItem[] }>('/aam/rbac', { items })
}

export function getAamPolicies() {
  return api.get<AamPolicyConfig>('/aam/policies')
}

export function updateAamPolicies(payload: AamPolicyConfig) {
  return api.put<AamPolicyConfig>('/aam/policies', payload)
}

export function listAamKeys() {
  return api.get<{ items: AamSigningKeyItem[] }>('/aam/keys')
}

export function rotateAamKey() {
  return api.post<{ kid: string; algorithm: string; fingerprint_sha256: string; status: string }>(
    '/aam/keys/rotate',
    {},
  )
}

export function listAamSessions() {
  return api.get<{ items: AamSessionItem[] }>('/aam/sessions')
}

export function revokeAamSession(sessionId: string) {
  return api.post<{ ok: boolean; session_id: string; status: string }>(
    `/aam/sessions/${encodeURIComponent(sessionId)}/revoke`,
    {},
  )
}

export function issueAamTestToken(payload: { client_id: string; username: string; role: string; ttl_minutes: number }) {
  return api.post<{ access_token: string; session_id: string; expires_in: number }>('/aam/tokens/test-issue', payload)
}

export function listAamAudit(status?: string) {
  const qs = status ? `?status=${encodeURIComponent(status)}` : ''
  return api.get<{ items: AamAuditItem[] }>(`/aam/audit${qs}`)
}

export function verifyAamAuditChain() {
  return api.get<AamAuditVerifyResult>('/aam/audit/verify')
}

export function getAamMfaStatus() {
  return api.get<AamMfaStatus>('/aam/mfa/status')
}

export function enrollAamMfa() {
  return api.post<{ username: string; secret: string; otpauth_uri: string }>('/aam/mfa/enroll', {})
}

export function verifyAamMfa(code: string) {
  return api.post<{ ok: boolean; confirmed_at: string }>('/aam/mfa/verify', { code })
}

export function resetAamMfa(payload: { current_password?: string; username?: string }) {
  return api.del<{ ok: boolean; username: string }>('/aam/mfa', { body: payload })
}

export function purgeAamDemo(confirm: boolean) {
  return api.post<AamPurgeDemoResult>('/aam/maintenance/purge-demo', { confirm })
}

export interface DualControlChallengeItem {
  challenge_id: string
  action: string
  resource_id: string
  requester: string
  change_request_id: string
  reason: string
  status: 'pending' | 'approved' | 'consumed' | 'expired' | 'rejected' | string
  approver: string | null
  comment: string
  mfa_verified: boolean
  approved_at: string | null
  token_expires_at: string | null
  consumed_at: string | null
  consumed_by: string | null
  expires_at: string | null
  created_at: string | null
}

export interface DualControlApproveResult {
  challenge_id: string
  approval_token: string
  action: string
  resource_id: string
  requester: string
  approver: string
  change_request_id: string
  mfa_verified: boolean
  ttl_seconds: number
  expires_at: string | null
}

export interface DualControlVerifyResult {
  valid: boolean
  consumed: boolean
  error?: string
  detail?: string
  challenge_id?: string
  action?: string
  resource_id?: string
  requester?: string
  approver?: string
  change_request_id?: string
  mfa_verified?: boolean
}

export function listDualControlChallenges(status?: string) {
  const qs = status ? `?status=${encodeURIComponent(status)}` : ''
  return api.get<{ items: DualControlChallengeItem[] }>(`/aam/dual-control/challenges${qs}`)
}

export function createDualControlChallenge(payload: {
  action: string
  resource_id: string
  requester?: string
  change_request_id?: string
  reason?: string
  ttl_seconds?: number
}) {
  return api.post<DualControlChallengeItem>('/aam/dual-control/challenge', payload)
}

export function approveDualControlChallenge(payload: {
  challenge_id: string
  approver_username?: string
  approver_password: string
  otp?: string
  comment: string
  action_or_role?: string
  held_roles?: string[]
  token_ttl_seconds?: number
}) {
  return api.post<DualControlApproveResult>('/aam/dual-control/approve', payload)
}

export function verifyDualControlToken(payload: {
  approval_token: string
  action?: string
  resource_id?: string
  requester?: string
  executor?: string
}) {
  return api.post<DualControlVerifyResult>('/aam/dual-control/verify', payload)
}

export interface AamTriadRoleItem {
  username: string
  full_name: string
  legacy_role: string
  triad_role: 'sys_admin' | 'sec_admin' | 'auditor' | 'operator' | 'viewer' | string
  triad_role_label: string
  department: string
  business_line: string
  is_active: boolean
  assigned_by: string
  updated_at: string | null
}

export interface AamDelegationItem {
  delegation_id: string
  delegator: string
  delegatee: string
  scopes: string[]
  reason: string
  starts_at: string | null
  ends_at: string | null
  status: 'active' | 'revoked' | 'expired' | string
  created_by: string
  created_at: string | null
  revoked_at: string | null
  revoked_by: string | null
}

export function listAamTriadRoles() {
  return api.get<{
    exclusive_roles: string[]
    role_labels: Record<string, string>
    items: AamTriadRoleItem[]
  }>('/aam/triad-roles')
}

export function assignAamTriadRole(
  username: string,
  payload: {
    triad_role: string
    department: string
    business_line: string
    held_roles?: string[]
  },
) {
  return api.put<AamTriadRoleItem>(`/aam/triad-roles/${encodeURIComponent(username)}`, payload)
}

export function listAamDelegations(params?: { username?: string; include_inactive?: boolean }) {
  const sp = new URLSearchParams()
  if (params?.username) sp.set('username', params.username)
  if (params?.include_inactive === false) sp.set('include_inactive', 'false')
  const qs = sp.toString() ? `?${sp.toString()}` : ''
  return api.get<{ items: AamDelegationItem[] }>(`/aam/delegations${qs}`)
}

export function createAamDelegation(payload: {
  delegator?: string
  delegatee: string
  scopes: string[]
  starts_at: string
  ends_at: string
  reason: string
}) {
  return api.post<AamDelegationItem>('/aam/delegations', payload)
}

export function revokeAamDelegation(delegationId: string) {
  return api.del<AamDelegationItem>(`/aam/delegations/${encodeURIComponent(delegationId)}`)
}
