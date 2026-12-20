import { api } from '@/api/client'
import { type WikiCategory, toQueryString } from '@/api/platform/common'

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
