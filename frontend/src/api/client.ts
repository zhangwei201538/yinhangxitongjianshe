import { runExclusiveRefresh } from './refreshCoordinator'
import type { LoginResponse, User } from './types'

const API_BASE = '/api/v1'
const DEFAULT_TIMEOUT_MS = 15000

let accessToken = ''
let sessionVersion = 0
let refreshPromise: { version: number; promise: Promise<LoginResponse | null> } | null = null
let sessionListener: ((user: User) => void) | null = null
let authExpiredHandler: (() => void) | null = null

export class ApiError extends Error {
  status: number
  detail: unknown

  constructor(message: string, status: number, detail: unknown = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

export function setAccessToken(token: string): void {
  sessionVersion += 1
  accessToken = token
}

export function getAccessToken(): string {
  return accessToken
}

export function setSessionListener(listener: ((user: User) => void) | null): void {
  sessionListener = listener
}

export function setAuthExpiredHandler(handler: (() => void) | null): void {
  authExpiredHandler = handler
}

function detailToMessage(detail: unknown, fallback: string): string {
  if (!detail) return fallback
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const record = item as Record<string, unknown>
        const loc = Array.isArray(record.loc) ? record.loc.slice(1).join('.') : ''
        return loc ? `${loc}: ${String(record.msg ?? '')}` : String(record.msg ?? JSON.stringify(item))
      })
      .join('；')
  }
  if (typeof detail === 'object' && detail && 'msg' in detail) {
    return String((detail as { msg: unknown }).msg)
  }
  return fallback
}

async function fetchWithTimeout(url: string, init: RequestInit, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<Response> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    return await fetch(url, { ...init, signal: controller.signal })
  } catch (error) {
    if ((error as DOMException)?.name === 'AbortError') {
      throw new ApiError('请求超时，请检查网络或服务状态', 408)
    }
    throw new ApiError('无法连接到管控中心服务端', 0)
  } finally {
    window.clearTimeout(timer)
  }
}

/** Exchange the HttpOnly refresh cookie for a fresh access token. Deduplicated across concurrent 401s. */
export async function refreshSession(): Promise<LoginResponse | null> {
  const version = sessionVersion
  if (refreshPromise?.version === version) return refreshPromise.promise
  // Serialize across tabs before touching the single-use refresh cookie. Within a tab
  // only requests from the same session share an in-flight refresh.
  const promise = runExclusiveRefresh(async () => {
    try {
      if (version !== sessionVersion) return null
      const response = await fetchWithTimeout(
        `${API_BASE}/auth/refresh`,
        {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'AetherOpsUI' },
          body: '{}',
        },
        15000,
      )
      if (!response.ok || version !== sessionVersion) return null
      const data = (await response.json()) as LoginResponse
      if (!data.access_token || !data.user || version !== sessionVersion) return null
      setAccessToken(data.access_token)
      sessionListener?.(data.user)
      return data
    } catch {
      return null
    }
  })
  const active = { version, promise }
  refreshPromise = active
  try {
    return await promise
  } finally {
    if (refreshPromise === active) refreshPromise = null
  }
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  timeoutMs?: number
  autoRefresh?: boolean
}

function rawRequest(path: string, options: RequestOptions, absolute = false): Promise<Response> {
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (options.body !== undefined && !isFormData) {
    headers['Content-Type'] = 'application/json'
  }
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  const requestBody =
    options.body === undefined ? undefined : isFormData ? (options.body as FormData) : JSON.stringify(options.body)
  return fetchWithTimeout(
    absolute ? path : `${API_BASE}${path}`,
    {
      method: options.method ?? 'GET',
      headers,
      body: requestBody,
      credentials: 'same-origin',
    },
    options.timeoutMs ?? DEFAULT_TIMEOUT_MS,
  )
}

async function responseError(response: Response): Promise<ApiError> {
  let message = `请求失败 (${response.status})`
  let detail: unknown = null
  try {
    const body = (await response.json()) as { detail?: unknown }
    detail = body.detail ?? null
    message = detailToMessage(body.detail, message)
  } catch {
    // Non-JSON error body; keep the status-based message.
  }
  return new ApiError(message, response.status, detail)
}

async function requestResponse(path: string, options: RequestOptions = {}, absolute = false): Promise<Response> {
  const requestVersion = sessionVersion
  let response = await rawRequest(path, options, absolute)
  if (response.status === 401 && options.autoRefresh !== false) {
    if (requestVersion !== sessionVersion) {
      if (!accessToken) throw await responseError(response)
      response = await rawRequest(path, options, absolute)
    } else {
      const session = await refreshSession()
      if (requestVersion !== sessionVersion && !session) {
        if (!accessToken) throw await responseError(response)
        response = await rawRequest(path, options, absolute)
      } else if (session) {
        response = await rawRequest(path, options, absolute)
      } else {
        setAccessToken('')
        authExpiredHandler?.()
        throw new ApiError('登录状态已失效，请重新登录', 401)
      }
    }
  }
  if (!response.ok) throw await responseError(response)
  return response
}

async function request<T>(path: string, options: RequestOptions = {}, absolute = false): Promise<T> {
  const response = await requestResponse(path, options, absolute)
  const contentType = response.headers.get('content-type') ?? ''
  if (response.status === 204) return undefined as T
  if (contentType.includes('application/json')) return (await response.json()) as T
  return (await response.text()) as T
}

export const api = {
  get<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return request<T>(path, { ...options, method: 'GET' })
  },
  post<T>(path: string, body: unknown = {}, options: RequestOptions = {}): Promise<T> {
    return request<T>(path, { ...options, method: 'POST', body })
  },
  put<T>(path: string, body: unknown = {}, options: RequestOptions = {}): Promise<T> {
    return request<T>(path, { ...options, method: 'PUT', body })
  },
  patch<T>(path: string, body: unknown = {}, options: RequestOptions = {}): Promise<T> {
    return request<T>(path, { ...options, method: 'PATCH', body })
  },
  postFormData<T>(path: string, formData: FormData, options: RequestOptions = {}): Promise<T> {
    return request<T>(path, { ...options, method: 'POST', body: formData })
  },
  del<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return request<T>(path, { ...options, method: 'DELETE' })
  },
  /** Authenticated text fetch for endpoints outside /api/v1 (e.g. /metrics). */
  text(path: string): Promise<string> {
    return request<string>(path, { method: 'GET' }, true)
  },
  async download(path: string, filename: string): Promise<void> {
    const response = await requestResponse(path, { method: 'GET' })
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
  },
  async openWs(path: string): Promise<WebSocket> {
    // The backend ticket endpoint requires an explicit purpose; SSH tickets are also bound
    // to the target asset id (/ws/ssh/{asset_id}). Sending `{}` always failed with 422.
    const sshMatch = /^\/ws\/ssh\/(\d+)(?:[?#]|$)/.exec(path)
    const ticketRequest = sshMatch ? { purpose: 'ssh', asset_id: Number(sshMatch[1]) } : { purpose: 'logs' }
    const { ticket } = await api.post<{ ticket: string }>('/auth/ws-ticket', ticketRequest)
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const separator = path.includes('?') ? '&' : '?'
    return new WebSocket(`${protocol}//${window.location.host}${path}${separator}ticket=${encodeURIComponent(ticket)}`)
  },
}
