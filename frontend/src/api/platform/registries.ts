import { api } from '@/api/client'
import { type BankEnv, toQueryString } from '@/api/platform/common'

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
