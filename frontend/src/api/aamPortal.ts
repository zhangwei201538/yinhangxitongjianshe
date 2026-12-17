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
  pkce_s256_required: boolean
  session_timeout_minutes: number
  idle_lock_minutes: number
  max_concurrent_sessions: number
  password_rotation_days: number
  updated_by?: string
  updated_at?: string | null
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

export function updateAamClient(
  clientId: string,
  payload: Partial<AamOidcClientItem> & { rotate_secret?: boolean },
) {
  return api.put<AamOidcClientItem>(`/aam/clients/${encodeURIComponent(clientId)}`, payload)
}

export function deleteAamClient(clientId: string) {
  return api.del<{ ok: boolean }>(`/aam/clients/${encodeURIComponent(clientId)}`)
}

export function listAamRbac() {
  return api.get<{ items: AamRbacItem[] }>('/aam/rbac')
}

export function saveAamRbac(items: AamRbacItem[]) {
  return api.put<{ items: AamRbacItem[] }>('/aam/rbac', { items })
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
  return api.post<{ kid: string; algorithm: string; fingerprint_sha256: string; status: string }>('/aam/keys/rotate', {})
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

export function issueAamTestToken(payload: {
  client_id: string
  username: string
  role: string
  ttl_minutes: number
}) {
  return api.post<{ access_token: string; session_id: string; expires_in: number }>('/aam/tokens/test-issue', payload)
}

export function listAamAudit(status?: string) {
  const qs = status ? `?status=${encodeURIComponent(status)}` : ''
  return api.get<{ items: AamAuditItem[] }>(`/aam/audit${qs}`)
}
