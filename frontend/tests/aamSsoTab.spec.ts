// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import AamSsoTab from '@/components/aam/AamSsoTab.vue'

describe('A-57 AamSsoTab session public reference and restriction', () => {
  const basePolicy = {
    mfa_required: true,
    mfa_methods: ['totp'],
    pkce_s256_required: true,
    session_timeout_minutes: 30,
    idle_lock_minutes: 15,
    max_concurrent_sessions: 3,
    password_rotation_days: 90,
    password_rotation_enforced: true,
  }

  it('displays session_ref and emits numeric id when admin revokes a session', async () => {
    const wrapper = mount(AamSsoTab, {
      props: {
        overview: null,
        mfaStatus: null,
        mfaEnrollData: null,
        clients: [],
        sessions: [
          {
            id: 42,
            session_ref: 'SESS-42',
            subject: 'aam-admin',
            username: 'admin',
            display_name: '系统管理员',
            role: 'admin',
            client_id: 'aam-sso',
            ip_address: '127.0.0.1',
            user_agent: 'Browser',
            mfa_verified: true,
            status: 'active',
            created_at: '2026-12-24T00:00:00Z',
            expires_at: '2026-12-24T01:00:00Z',
            revoked_at: null,
            revoked_by: null,
          },
        ],
        sessionsRestricted: false,
        rbacEnforcementNote: 'reference',
        isAdmin: true,
        testTokenResult: { access_token: 'jwt-abc', id: 99, session_ref: 'SESS-99', expires_in: 900 },
        policy: { ...basePolicy },
        testTokenForm: { client_id: 'bank-dev-release-hub', username: 'ops', role: 'ops', ttl_minutes: 15 },
        mfaCodeInput: '',
        mfaResetPassword: '',
      },
    })

    expect(wrapper.text()).toContain('SESS-42')
    expect(wrapper.text()).toContain('SESS-99')
    expect(wrapper.text()).not.toContain('sso-')

    const revokeBtn = wrapper.findAll('button').find((b) => b.text().includes('强制下线'))
    expect(revokeBtn).toBeDefined()
    await revokeBtn!.trigger('click')
    expect(wrapper.emitted('revokeSession')?.[0]).toEqual([42])
  })

  it('renders restricted notice when viewer/operator cannot view sessions', () => {
    const wrapper = mount(AamSsoTab, {
      props: {
        overview: null,
        mfaStatus: null,
        mfaEnrollData: null,
        clients: [],
        sessions: [],
        sessionsRestricted: true,
        rbacEnforcementNote: 'reference',
        isAdmin: false,
        testTokenResult: null,
        policy: { ...basePolicy },
        testTokenForm: { client_id: 'bank-dev-release-hub', username: 'ops', role: 'ops', ttl_minutes: 15 },
        mfaCodeInput: '',
        mfaResetPassword: '',
      },
    })

    expect(wrapper.find('[data-testid="aam-sessions-restricted"]').exists()).toBe(true)
    expect(wrapper.find('table').exists()).toBe(false)
  })
})
