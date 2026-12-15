export const WS_INVALID_TICKET_CODE = 4401
export const WS_FORBIDDEN_CODE = 4403
/** Server-initiated close after logout / disable / password / role change. */
export const WS_SESSION_REVOKED_CODE = 4410

export const WS_SESSION_REVOKED_MESSAGE = '会话已失效（已在别处登出或权限变更）'

/** Server sends this control frame immediately before closing a revoked session. */
export function parseWsSessionRevoked(raw: unknown): string | null {
  if (typeof raw !== 'string' || !raw.startsWith('{"type":"ws_control"')) return null
  try {
    const parsed = JSON.parse(raw) as {
      type?: string
      event?: string
      message?: string
    }
    if (parsed.type === 'ws_control' && parsed.event === 'session_revoked') {
      return parsed.message || WS_SESSION_REVOKED_MESSAGE
    }
  } catch {
    return null
  }
  return null
}

export function wsCloseMessage(code: number): string | null {
  if (code === WS_SESSION_REVOKED_CODE) return WS_SESSION_REVOKED_MESSAGE
  if (code === WS_INVALID_TICKET_CODE) return '一次性票据无效或已过期，请重连'
  if (code === WS_FORBIDDEN_CODE) return '权限不足：无法连接该节点终端'
  return null
}

/** Never auto-reconnect into an auth failure loop. */
export function shouldReconnectWs(code: number): boolean {
  return !(code === WS_SESSION_REVOKED_CODE || code === WS_INVALID_TICKET_CODE || code === WS_FORBIDDEN_CODE)
}
