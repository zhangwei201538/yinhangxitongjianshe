export const WS_INVALID_TICKET_CODE = 4401
export const WS_FORBIDDEN_CODE = 4403
/** Server-initiated close when production change gate rejects SSH connect. */
export const WS_PROD_GATE_DENIED_CODE = 4409
/** Server-initiated close after logout / disable / password / role change. */
export const WS_SESSION_REVOKED_CODE = 4410

export const WS_SESSION_REVOKED_MESSAGE = '会话已失效（已在别处登出或权限变更）'
export const WS_PROD_GATE_DENIED_MESSAGE = '生产变更门禁拒绝连接，请核验变更单与临时授权'

export type WsControlEvent =
  | { event: 'session_revoked'; message: string }
  | { event: 'prod_gate_denied'; code: string; message: string }
  | { event: 'auth_ok' }

/** Parse structured server control frames sent over the WebSocket channel. */
export function parseWsControlEvent(raw: unknown): WsControlEvent | null {
  if (typeof raw !== 'string' || !raw.startsWith('{"type":"ws_control"')) return null
  try {
    const parsed = JSON.parse(raw) as {
      type?: string
      event?: string
      code?: string
      message?: string
    }
    if (parsed.type !== 'ws_control') return null
    if (parsed.event === 'session_revoked') {
      return { event: 'session_revoked', message: parsed.message || WS_SESSION_REVOKED_MESSAGE }
    }
    if (parsed.event === 'prod_gate_denied') {
      return {
        event: 'prod_gate_denied',
        code: parsed.code || 'PROD_GATE_DENIED',
        message: parsed.message || WS_PROD_GATE_DENIED_MESSAGE,
      }
    }
    if (parsed.event === 'auth_ok') {
      return { event: 'auth_ok' }
    }
  } catch {
    return null
  }
  return null
}

/** Server sends this control frame immediately before closing a revoked session. */
export function parseWsSessionRevoked(raw: unknown): string | null {
  const evt = parseWsControlEvent(raw)
  return evt?.event === 'session_revoked' ? evt.message : null
}

export function wsCloseMessage(code: number): string | null {
  if (code === WS_SESSION_REVOKED_CODE) return WS_SESSION_REVOKED_MESSAGE
  if (code === WS_PROD_GATE_DENIED_CODE) return WS_PROD_GATE_DENIED_MESSAGE
  if (code === WS_INVALID_TICKET_CODE) return '一次性票据无效或已过期，请重连'
  if (code === WS_FORBIDDEN_CODE) return '权限不足：无法连接该节点终端'
  return null
}

/** Never auto-reconnect into an auth failure or production gate denial loop. */
export function shouldReconnectWs(code: number): boolean {
  return !(
    code === WS_SESSION_REVOKED_CODE ||
    code === WS_PROD_GATE_DENIED_CODE ||
    code === WS_INVALID_TICKET_CODE ||
    code === WS_FORBIDDEN_CODE
  )
}
