// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import ComplianceAuditWorkbench from '@/components/compliance/ComplianceAuditWorkbench.vue'
import { useAuthStore } from '@/stores/auth'

const RECORDINGS_FIXTURE = {
  items: [
    {
      session_id: 'ssh-sess-real-987654',
      username: 'ops_li',
      asset_id: 7,
      asset_name: 'core-db-prod-01',
      client_ip: '10.24.8.15',
      started_at: '2026-12-24T01:15:00Z',
      size_bytes: 2048,
      filename: 'abcd1234.cast',
    },
  ],
  total: 1,
  read_only: true,
}

const ACTIVE_SESSIONS_FIXTURE = {
  items: [
    {
      session_id: 'ws-live-abc123',
      username: 'ops_wang',
      role: 'operator',
      asset_id: 7,
      asset_auth_type: 'key',
      required_role: 'operator',
      connected_at: '2026-12-24T04:10:00Z',
    },
  ],
  total: 1,
  read_only: true,
}

describe('A-68 ComplianceAuditWorkbench SSH replay, active sessions, and WORM verify DTOs', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('replays recordings via real session_id, renders real active session fields, and displays WORM archive_sha256 / error', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: '系统管理员',
      role: 'admin',
      email: 'admin@bank.local',
      is_active: true,
      last_login_at: null,
    }

    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/pam/sessions/active')) return ACTIVE_SESSIONS_FIXTURE
      if (path === '/pam/sessions/ssh-sess-real-987654/replay') {
        return {
          session: RECORDINGS_FIXTURE.items[0],
          header: { version: 2 },
          events: [[0.1, 'o', 'whoami\r\nops_li\r\n']],
        }
      }
      if (path.startsWith('/pam/sessions')) return RECORDINGS_FIXTURE
      if (path === '/itsm/incidents') return { items: [] }
      return { items: [] }
    })

    const postSpy = vi
      .spyOn(api, 'post')
      .mockResolvedValueOnce({
        ok: true,
        error: '',
        archive_sha256: 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
        files_checked: 6,
      })
      .mockResolvedValueOnce({
        ok: false,
        error: 'payload sha256 mismatch: data/audit_logs.json',
        archive_sha256: 'deadbeef',
      })

    const wrapper = mount(ComplianceAuditWorkbench, { global: { plugins: [pinia] } })
    await flushPromises()

    // Recordings list renders real asset_name & size/client_ip without undefined
    expect(wrapper.text()).toContain('ops_li')
    expect(wrapper.text()).toContain('core-db-prod-01')
    expect(wrapper.text()).not.toContain('undefined')

    // Click replay -> MUST call /pam/sessions/ssh-sess-real-987654/replay (NEVER /undefined/replay)
    await wrapper.get('[data-testid="ssh-replay-btn-ssh-sess-real-987654"]').trigger('click')
    await flushPromises()
    expect(getSpy).toHaveBeenCalledWith(
      '/pam/sessions/ssh-sess-real-987654/replay',
      expect.objectContaining({ timeoutMs: 8000 }),
    )
    expect(getSpy.mock.calls.every(([url]) => !String(url).includes('undefined'))).toBe(true)
    expect(wrapper.text()).toContain('ops_li')

    // Active sessions render actual DTO fields (username, role, asset_id, connected_at) without empty () or undefined
    expect(wrapper.text()).toContain('ops_wang')
    expect(wrapper.text()).toContain('资产 #7')
    expect(wrapper.text()).toContain('2026-12-24T04:10:00Z')
    expect(wrapper.text()).not.toContain('()')

    // WORM verify success shows real archive_sha256
    await wrapper.get('[data-testid="worm-archive-input"]').setValue('compliance-bundle-2026.zip')
    await wrapper.get('[data-testid="worm-verify-btn"]').trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenNthCalledWith(1, '/compliance/bundles/compliance-bundle-2026.zip/verify', {})
    expect(wrapper.get('[data-testid="worm-verify-result"]').text()).toContain(
      'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    )

    // WORM verify failure shows real error message
    await wrapper.get('[data-testid="worm-verify-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="worm-verify-result"]').text()).toContain(
      'payload sha256 mismatch: data/audit_logs.json',
    )
    wrapper.unmount()
  })
})
