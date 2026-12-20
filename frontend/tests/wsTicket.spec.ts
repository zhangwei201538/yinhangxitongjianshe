// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, setAccessToken } from '@/api/client'

class FakeWebSocket {
  static lastUrl = ''
  url: string

  constructor(url: string) {
    this.url = url
    FakeWebSocket.lastUrl = url
  }

  close(): void {}
}

describe('api.openWs ws-ticket request contract', () => {
  const fetchSpy = vi.fn()

  function okTicket(ticket: string) {
    return new Response(JSON.stringify({ ticket, expires_in: 30 }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }

  beforeEach(() => {
    fetchSpy.mockReset()
    FakeWebSocket.lastUrl = ''
    setAccessToken('test-access-token')
    vi.stubGlobal('fetch', fetchSpy)
    vi.stubGlobal('WebSocket', FakeWebSocket)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    setAccessToken('')
  })

  it('requests purpose=logs for the observability live-log WebSocket', async () => {
    fetchSpy.mockResolvedValueOnce(okTicket('t-log'))

    await api.openWs('/api/v1/observability/ws/logs')

    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toContain('/api/v1/auth/ws-ticket')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({ purpose: 'logs' })
    expect(FakeWebSocket.lastUrl).toContain('/api/v1/observability/ws/logs?ticket=t-log')
  })

  it('requests purpose=ssh with asset_id for the SSH terminal WebSocket', async () => {
    fetchSpy.mockResolvedValueOnce(okTicket('t-ssh'))

    await api.openWs('/ws/ssh/7')

    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const [, init] = fetchSpy.mock.calls[0]
    expect(JSON.parse(init.body)).toEqual({ purpose: 'ssh', asset_id: 7 })
    expect(FakeWebSocket.lastUrl).toContain('/ws/ssh/7?ticket=t-ssh')
  })

  it('includes trimmed change_ticket (<=64 chars) in ws-ticket body and never in URL query', async () => {
    fetchSpy.mockResolvedValueOnce(okTicket('t-ssh-cr'))

    await api.openWs('/ws/ssh/9', { changeTicket: '  CR-2026-0098  ' })

    const [, init] = fetchSpy.mock.calls[0]
    expect(JSON.parse(init.body)).toEqual({
      purpose: 'ssh',
      asset_id: 9,
      change_ticket: 'CR-2026-0098',
    })
    expect(FakeWebSocket.lastUrl).not.toContain('CR-2026-0098')
    expect(FakeWebSocket.lastUrl).not.toContain('change_ticket')
  })

  it('omits blank change_ticket and caps length at 64 chars', async () => {
    fetchSpy.mockResolvedValueOnce(okTicket('t-ssh-empty'))
    await api.openWs('/ws/ssh/10', { changeTicket: '   ' })
    expect(JSON.parse(fetchSpy.mock.calls[0][1].body)).toEqual({ purpose: 'ssh', asset_id: 10 })

    const longTicket = `CR-${'1'.repeat(80)}`
    fetchSpy.mockResolvedValueOnce(okTicket('t-ssh-long'))
    await api.openWs('/ws/ssh/11', { changeTicket: longTicket })
    const sent = JSON.parse(fetchSpy.mock.calls[1][1].body) as { change_ticket: string }
    expect(sent.change_ticket.length).toBe(64)
  })
})
