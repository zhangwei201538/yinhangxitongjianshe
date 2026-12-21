import { api } from './client'

export type SecretAssetKind =
  'tls_cert' | 'ssh_key' | 'db_credential' | 'api_secret' | 'channel_secret' | 'registry_credential' | 'signing_key'

export const SECRET_KIND_LABELS: Record<SecretAssetKind, string> = {
  tls_cert: 'TLS 证书',
  ssh_key: 'SSH 密钥',
  db_credential: '数据库凭据',
  api_secret: 'API 密钥',
  channel_secret: '通知渠道密钥',
  registry_credential: '镜像仓库凭据',
  signing_key: '签名密钥',
}

export interface SecretAssetItem {
  id: number | string
  name: string
  kind: SecretAssetKind | string
  environment: string
  owner: string
  provider: string
  provider_ref: string
  version: string
  fingerprint: string
  not_before: string | null
  not_after: string | null
  expires_at: string | null
  rotation_days: number | null
  status: string
  last_rotated_at: string | null
  last_verified_at: string | null
  labels: Record<string, string> | string[]
  source_table_ref: string
}

export interface SecretAssetListResponse {
  items: SecretAssetItem[]
  total: number
}

export interface SecretVerifyResult {
  result: 'ok' | 'failed' | 'unconfigured'
  reason: string
  checked_at: string
}

export function listSecretAssets(params?: {
  kind?: string
  environment?: string
  status?: string
  expiring_within_days?: number | string
  page?: number
  page_size?: number
}) {
  const sp = new URLSearchParams()
  if (params?.kind) sp.set('kind', params.kind)
  if (params?.environment) sp.set('environment', params.environment)
  if (params?.status) sp.set('status', params.status)
  if (params?.expiring_within_days !== undefined && params.expiring_within_days !== '') {
    sp.set('expiring_within_days', String(params.expiring_within_days))
  }
  if (params?.page) sp.set('page', String(params.page))
  if (params?.page_size) sp.set('page_size', String(params.page_size))
  const qs = sp.toString() ? `?${sp.toString()}` : ''
  return api.get<SecretAssetListResponse>(`/secrets/assets${qs}`)
}

export function getSecretAsset(id: number | string) {
  return api.get<SecretAssetItem>(`/secrets/assets/${encodeURIComponent(String(id))}`)
}

export function listExpiringSecrets(withinDays = 30) {
  return api.get<{ items: SecretAssetItem[] }>(
    `/secrets/expiring?within_days=${encodeURIComponent(String(withinDays))}`,
  )
}

export function verifySecretAsset(id: number | string) {
  return api.post<SecretVerifyResult>(`/secrets/assets/${encodeURIComponent(String(id))}/verify`, {})
}
