import { api, ApiError } from '@/api/client'
import type { DataSourceStatus } from '@/api/itsm'

export interface SshRecordingItem {
  session_id: string
  username: string
  asset_id: number | null
  asset_name: string
  client_ip: string
  started_at: string
  size_bytes: number
  filename: string
}

export interface ActiveSshSessionItem {
  session_id: string
  username: string
  role: string
  asset_id: number | null
  asset_auth_type: string
  required_role: string
  connected_at: string
}

export interface WormVerifyResult {
  ok: boolean
  error: string
  archive_sha256?: string
  manifest_sha256?: string
  files_checked?: number
  bundle_id?: string
}

interface BackendSshRecording {
  session_id?: string
  username?: string
  asset_id?: number | null
  asset_name?: string
  client_ip?: string
  started_at?: string
  size_bytes?: number
  filename?: string
}

interface BackendActiveSshSession {
  session_id?: string
  username?: string
  role?: string
  asset_id?: number | null
  asset_auth_type?: string
  required_role?: string
  connected_at?: string
}

function unavailableMsg(err: unknown, endpoint: string): string {
  const status = err instanceof ApiError ? err.status : 0
  if (status === 404 || status === 405 || status === 501) return `未配置 / 待采集（后端 ${endpoint} 尚未接入）`
  return err instanceof Error && err.message ? err.message : `接口 ${endpoint} 暂不可用`
}

export async function listSshRecordings(q = ''): Promise<{
  items: SshRecordingItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const qs = q.trim() ? `?username=${encodeURIComponent(q.trim())}` : ''
    const res = await api.get<{ items?: BackendSshRecording[] } | BackendSshRecording[]>(`/pam/sessions${qs}`, {
      timeoutMs: 6000,
    })
    const rows = Array.isArray(res) ? res : (res.items ?? [])
    const items: SshRecordingItem[] = rows
      .filter((row) => Boolean(row.session_id))
      .map((row) => ({
        session_id: String(row.session_id),
        username: String(row.username || ''),
        asset_id: typeof row.asset_id === 'number' ? row.asset_id : null,
        asset_name: String(row.asset_name || (typeof row.asset_id === 'number' ? `资产 #${row.asset_id}` : '未知资产')),
        client_ip: String(row.client_ip || ''),
        started_at: String(row.started_at || ''),
        size_bytes: Number(row.size_bytes ?? 0),
        filename: String(row.filename || ''),
      }))
    return { items, source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/pam/sessions') }
  }
}

export async function fetchRecordingCast(sessionId: string): Promise<{ events: Array<[number, string, string]> }> {
  const cleanId = (sessionId || '').trim()
  if (!cleanId) {
    throw new Error('录像 session_id 不能为空')
  }
  return api.get<{ events: Array<[number, string, string]> }>(`/pam/sessions/${encodeURIComponent(cleanId)}/replay`, {
    timeoutMs: 8000,
  })
}

export async function listActiveSshSessions(): Promise<{
  items: ActiveSshSessionItem[]
  source: DataSourceStatus
  message?: string
}> {
  try {
    const res = await api.get<{ items?: BackendActiveSshSession[] } | BackendActiveSshSession[]>(
      '/pam/sessions/active',
      {
        timeoutMs: 6000,
      },
    )
    const rows = Array.isArray(res) ? res : (res.items ?? [])
    const items: ActiveSshSessionItem[] = rows
      .filter((row) => Boolean(row.session_id))
      .map((row) => ({
        session_id: String(row.session_id),
        username: String(row.username || ''),
        role: String(row.role || ''),
        asset_id: typeof row.asset_id === 'number' ? row.asset_id : null,
        asset_auth_type: String(row.asset_auth_type || ''),
        required_role: String(row.required_role || ''),
        connected_at: String(row.connected_at || ''),
      }))
    return { items, source: 'live' }
  } catch (err) {
    return { items: [], source: 'unavailable', message: unavailableMsg(err, '/api/v1/pam/sessions/active') }
  }
}

export async function killSshSession(sessionId: string): Promise<{ ok: boolean }> {
  return api.post<{ ok: boolean }>(`/pam/sessions/${encodeURIComponent(sessionId)}/terminate`, {})
}

export async function verifyWormArchive(archiveId: string): Promise<WormVerifyResult> {
  const res = await api.post<Partial<WormVerifyResult>>(
    `/compliance/bundles/${encodeURIComponent(archiveId)}/verify`,
    {},
  )
  return {
    ok: Boolean(res?.ok),
    error: String(res?.error || ''),
    archive_sha256: res?.archive_sha256,
    manifest_sha256: res?.manifest_sha256,
    files_checked: typeof res?.files_checked === 'number' ? res.files_checked : undefined,
    bundle_id: res?.bundle_id,
  }
}

export async function fetchRegulatoryPreview(incidentId: string | number = 1): Promise<{
  content: string
  generated_at?: string
  source: DataSourceStatus
  message?: string
}> {
  const path = `/compliance/major-incidents/${encodeURIComponent(String(incidentId))}/regulatory-report`
  try {
    const res = await api.get<{ content?: string; markdown?: string; generated_at?: string }>(path, {
      timeoutMs: 6000,
    })
    return { content: res.content || res.markdown || '', generated_at: res.generated_at, source: 'live' }
  } catch (err) {
    return { content: '', source: 'unavailable', message: unavailableMsg(err, `/api/v1${path}`) }
  }
}
