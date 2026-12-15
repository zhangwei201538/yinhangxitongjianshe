import { describe, expect, it } from 'vitest'
import {
  parseWsSessionRevoked,
  shouldReconnectWs,
  WS_SESSION_REVOKED_CODE,
  wsCloseMessage,
} from '@/utils/wsSession'

describe('WebSocket session close handling', () => {
  it('shows the revocation message for 4410', () => {
    expect(wsCloseMessage(WS_SESSION_REVOKED_CODE)).toContain('会话已失效')
    expect(wsCloseMessage(WS_SESSION_REVOKED_CODE)).toContain('已在别处登出或权限变更')
  })

  it('parses the pre-close control frame', () => {
    const frame = JSON.stringify({
      type: 'ws_control',
      event: 'session_revoked',
      message: '会话已失效（已在别处登出或权限变更）',
    })
    expect(parseWsSessionRevoked(frame)).toBe('会话已失效（已在别处登出或权限变更）')
    expect(parseWsSessionRevoked('{"id":1,"message":"log"}')).toBeNull()
    expect(parseWsSessionRevoked('plain terminal output')).toBeNull()
  })

  it('never auto-reconnects into auth failures', () => {
    expect(shouldReconnectWs(4410)).toBe(false)
    expect(shouldReconnectWs(4401)).toBe(false)
    expect(shouldReconnectWs(4403)).toBe(false)
    expect(shouldReconnectWs(1006)).toBe(true)
    expect(shouldReconnectWs(1000)).toBe(true)
  })
})
