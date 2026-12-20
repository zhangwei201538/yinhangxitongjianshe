import { api } from '@/api/client'
import { type PackageCategory, toQueryString } from '@/api/platform/common'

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
