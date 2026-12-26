import { api } from './client'

export interface IgaProviderState {
  status: 'configured' | 'unconfigured' | 'degraded'
  note: string
}

export interface IgaOverviewResponse {
  counts: {
    service_accounts_active: number
    service_accounts_revoked: number
    jml_pending: number
    recert_open: number
    recert_overdue: number
    third_party_orgs: number
    third_party_active: number
    third_party_expired: number
  }
  providers: Record<string, IgaProviderState>
}

export interface ServiceAccountItem {
  id: number
  service_account_id: string
  name: string
  description: string
  owner: string
  audiences: string[]
  scopes: string[]
  token_ttl_minutes: number
  secret_fingerprint: string
  secret_version: number
  rotation_pending: boolean
  pending_secret_fingerprint: string | null
  pending_secret_version: number | null
  pending_created_at: string | null
  revocation_epoch: number
  status: 'active' | 'revoked'
  last_used_at: string | null
  expires_at: string | null
  created_by: string
  created_at: string
  updated_at: string
  revoked_at: string | null
  revoked_by: string | null
}

export interface JmlRequestItem {
  id: number
  request_id: string
  request_type: 'joiner' | 'mover' | 'leaver'
  target_username: string
  display_name: string
  email: string
  department: string
  business_line: string
  requested_role: string
  requested_triad_role: string
  reason: string
  source: string
  status: 'pending' | 'approved' | 'rejected' | 'applied' | 'cancelled'
  requester: string
  approver: string | null
  approver_comment: string
  approved_at: string | null
  applied_at: string | null
  applied_by: string | null
  created_at: string
  updated_at: string
}

export interface RecertItem {
  id: number
  username: string
  current_role: string
  current_triad_role: string
  department: string
  decision: 'pending' | 'keep' | 'revoke' | 'downgrade'
  target_role: string | null
  comment: string
  decided_by: string | null
  decided_at: string | null
  applied_at: string | null
}

export interface RecertCampaignItem {
  id: number
  campaign_id: string
  name: string
  scope: Record<string, unknown>
  reviewer: string
  due_at: string
  overdue_action: 'flag_only' | 'revoke_on_overdue'
  status: 'open' | 'completed' | 'overdue' | 'cancelled'
  created_by: string
  created_at: string
  updated_at: string
  completed_at: string | null
  items: RecertItem[]
}

export interface ThirdPartyOrgItem {
  id: number
  org_code: string
  name: string
  org_type: 'vendor' | 'outsourcing' | 'partner'
  sponsor: string
  contact_name: string
  contact_email: string
  status: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface ThirdPartyAccessItem {
  id: number
  access_id: string
  org_code: string
  username: string
  full_name: string
  email: string
  contract_ref: string
  sponsor: string
  owner: string
  allowed_scopes: string[]
  valid_from: string
  contract_expires_at: string
  status: 'active' | 'expired' | 'revoked'
  auto_revoked_at: string | null
  revoked_by: string | null
  revoke_reason: string | null
  created_by: string
  created_at: string
  updated_at: string
}

export interface ClientAudienceItem {
  client_id: string
  client_name: string
  app_code: string
  audiences: string[]
  effective_default_audience: string
  status: string
}

export const aamIgaApi = {
  getOverview: () => api.get<IgaOverviewResponse>('/aam/iga/overview'),
  listServiceAccounts: () => api.get<{ items: ServiceAccountItem[] }>('/aam/iga/service-accounts'),
  createServiceAccount: (payload: {
    service_account_id: string
    name: string
    description?: string
    owner: string
    audiences: string[]
    scopes: string[]
    token_ttl_minutes: number
    expires_at?: string | null
  }) =>
    api.post<{ item: ServiceAccountItem; one_time_secret: string; secret_warning: string }>(
      '/aam/iga/service-accounts',
      payload,
    ),
  startRotation: (saId: string) =>
    api.post<{ item: ServiceAccountItem; one_time_pending_secret: string; secret_warning: string }>(
      `/aam/iga/service-accounts/${encodeURIComponent(saId)}/rotate/start`,
    ),
  confirmRotation: (saId: string) =>
    api.post<{ item: ServiceAccountItem }>(`/aam/iga/service-accounts/${encodeURIComponent(saId)}/rotate/confirm`),
  cancelRotation: (saId: string) =>
    api.post<{ item: ServiceAccountItem }>(`/aam/iga/service-accounts/${encodeURIComponent(saId)}/rotate/cancel`),
  revokeServiceAccount: (saId: string) =>
    api.post<{ item: ServiceAccountItem }>(`/aam/iga/service-accounts/${encodeURIComponent(saId)}/revoke`),
  listClients: () => api.get<{ items: ClientAudienceItem[] }>('/aam/iga/clients'),
  updateClientAudiences: (clientId: string, audiences: string[]) =>
    api.put<ClientAudienceItem>(`/aam/iga/clients/${encodeURIComponent(clientId)}/audiences`, {
      audiences,
    }),
  listJml: () => api.get<{ items: JmlRequestItem[]; hr_feed_status: string }>('/aam/iga/jml'),
  createJml: (payload: {
    request_type: 'joiner' | 'mover' | 'leaver'
    target_username: string
    display_name?: string
    email?: string
    department?: string
    business_line?: string
    requested_role?: string
    requested_triad_role?: string
    reason?: string
  }) => api.post<{ item: JmlRequestItem }>('/aam/iga/jml', payload),
  decideJml: (requestId: string, approve: boolean, comment = '') =>
    api.post<{ item: JmlRequestItem }>(`/aam/iga/jml/${encodeURIComponent(requestId)}/decide`, {
      approve,
      comment,
    }),
  applyJml: (requestId: string) =>
    api.post<{ item: JmlRequestItem }>(`/aam/iga/jml/${encodeURIComponent(requestId)}/apply`),
  listRecertifications: () => api.get<{ items: RecertCampaignItem[] }>('/aam/iga/recertifications'),
  createRecertification: (payload: {
    name: string
    reviewer: string
    due_at: string
    overdue_action: 'flag_only' | 'revoke_on_overdue'
    scope: Record<string, unknown>
  }) => api.post<{ item: RecertCampaignItem }>('/aam/iga/recertifications', payload),
  decideRecertItem: (
    campaignId: string,
    itemId: number,
    decision: 'keep' | 'revoke' | 'downgrade',
    target_role?: string,
    comment = '',
  ) =>
    api.post(`/aam/iga/recertifications/${encodeURIComponent(campaignId)}/items/${itemId}/decide`, {
      decision,
      target_role,
      comment,
    }),
  applyRecertification: (campaignId: string) =>
    api.post<{ item: RecertCampaignItem }>(`/aam/iga/recertifications/${encodeURIComponent(campaignId)}/apply`),
  listThirdPartyOrgs: () => api.get<{ items: ThirdPartyOrgItem[] }>('/aam/iga/third-party/orgs'),
  createThirdPartyOrg: (payload: {
    org_code: string
    name: string
    org_type: 'vendor' | 'outsourcing' | 'partner'
    sponsor: string
    contact_name?: string
    contact_email?: string
  }) => api.post<{ item: ThirdPartyOrgItem }>('/aam/iga/third-party/orgs', payload),
  listThirdPartyAccess: () => api.get<{ items: ThirdPartyAccessItem[] }>('/aam/iga/third-party/access'),
  createThirdPartyAccess: (payload: {
    org_code: string
    username: string
    full_name?: string
    email?: string
    contract_ref?: string
    sponsor: string
    owner: string
    allowed_scopes: string[]
    valid_from?: string
    contract_expires_at: string
  }) => api.post<{ item: ThirdPartyAccessItem }>('/aam/iga/third-party/access', payload),
  revokeThirdPartyAccess: (accessId: string, reason = '') =>
    api.post<{ item: ThirdPartyAccessItem }>(`/aam/iga/third-party/access/${encodeURIComponent(accessId)}/revoke`, {
      reason,
    }),
  sweepExpiredThirdParty: () =>
    api.post<{ revoked_access_ids: string[]; count: number }>('/aam/iga/third-party/sweep-expired'),
}
