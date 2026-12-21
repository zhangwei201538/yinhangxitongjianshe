// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/api/client'
import type { SecretAssetItem } from '@/api/secrets'
import AamSecretsTab from '@/components/aam/AamSecretsTab.vue'
import AamPortalView from '@/views/subsystems/AamPortalView.vue'
import { useAuthStore } from '@/stores/auth'

vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/', query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

function asset(overrides: Partial<SecretAssetItem>): SecretAssetItem {
  return {
    id: 1,
    name: 'gateway-tls-prod',
    kind: 'tls_cert',
    environment: 'prod',
    owner: 'secops',
    provider: 'vault',
    provider_ref: 'pki/gateway',
    version: 'v3',
    fingerprint: 'sha256:abcdef0123456789',
    not_before: '2026-01-01T00:00:00Z',
    not_after: '2026-12-25T00:00:00Z',
    expires_at: '2026-12-25T00:00:00Z',
    rotation_days: 90,
    status: 'active',
    last_rotated_at: null,
    last_verified_at: null,
    labels: {},
    source_table_ref: 'secret_assets:1',
    ...overrides,
  }
}

describe('A-45 AAM secrets and certs ledger UI', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    vi.setSystemTime(new Date('2026-12-21T00:00:00Z'))
  })

  it('hides secrets tab from operator/viewer and shows it to admin/sec_admin/auditor', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], total: 0, kpis: {}, recent_audits: [] })

    for (const user of [
      { role: 'operator' as const, triad_role: 'operator' as const, expected: false },
      { role: 'viewer' as const, triad_role: 'viewer' as const, expected: false },
      { role: 'admin' as const, triad_role: 'sys_admin' as const, expected: true },
      { role: 'viewer' as const, triad_role: 'sec_admin' as const, expected: true },
      { role: 'viewer' as const, triad_role: 'auditor' as const, expected: true },
    ]) {
      const pinia = createPinia()
      setActivePinia(pinia)
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'u',
        full_name: 'U',
        role: user.role,
        triad_role: user.triad_role,
        email: 'u@bank.local',
        is_active: true,
        last_login_at: null,
      }
      const wrapper = mount(AamPortalView, {
        global: {
          plugins: [pinia],
          stubs: {
            BankSubsystemShell: {
              props: ['tabs'],
              template: '<div data-testid="shell-tabs">{{ tabs.map(t => t.id).join(",") }}<slot /></div>',
            },
          },
        },
      })
      await flushPromises()
      expect(wrapper.get('[data-testid="shell-tabs"]').text().includes('secrets')).toBe(user.expected)
      wrapper.unmount()
    }
  })

  it('renders expiry badge thresholds (expired / T-1 / T-7 / T-30 / normal) and never renders secret material', async () => {
    const items = [
      asset({ id: 1, name: 'expired', expires_at: '2026-12-20T00:00:00Z' }),
      asset({ id: 2, name: 't1', expires_at: '2026-12-21T12:00:00Z' }),
      asset({ id: 3, name: 't7', expires_at: '2026-12-26T00:00:00Z' }),
      asset({ id: 4, name: 't30', expires_at: '2027-01-10T00:00:00Z' }),
      asset({
        id: 5,
        name: 'ok',
        expires_at: '2027-06-01T00:00:00Z',
        ...({ plaintext: 'SUPER_SECRET_LEAK', private_key: '-----BEGIN PRIVATE KEY-----' } as object),
      }),
    ]
    vi.spyOn(api, 'get').mockResolvedValueOnce({ items, total: 5 })

    const wrapper = mount(AamSecretsTab, { props: { canVerify: true, isAuditorOnly: false } })
    await flushPromises()

    expect(wrapper.get('[data-testid="secret-expiry-1"]').text()).toBe('已过期')
    expect(wrapper.get('[data-testid="secret-expiry-2"]').text()).toBe('T-1')
    expect(wrapper.get('[data-testid="secret-expiry-3"]').text()).toBe('T-7')
    expect(wrapper.get('[data-testid="secret-expiry-4"]').text()).toBe('T-30')
    expect(wrapper.get('[data-testid="secret-expiry-5"]').text()).toBe('正常')

    await wrapper.get('[data-testid="secret-detail-btn-5"]').trigger('click')
    expect(wrapper.find('[data-testid="secrets-detail-drawer"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('SUPER_SECRET_LEAK')
    expect(wrapper.text()).not.toContain('BEGIN PRIVATE KEY')
    wrapper.unmount()
  })

  it('renders ok, failed, and unconfigured verify outcomes honestly; hides verify button for auditor', async () => {
    const items = [
      asset({ id: 10, name: 'a-ok' }),
      asset({ id: 11, name: 'a-fail' }),
      asset({ id: 12, name: 'a-unconf' }),
    ]
    vi.spyOn(api, 'get').mockResolvedValue({ items, total: 3 })
    vi.spyOn(api, 'post').mockImplementation(async (path: string) => {
      if (path.includes('/10/verify'))
        return { result: 'ok', reason: 'TLS 握手正常', checked_at: '2026-12-21T00:00:00Z' }
      if (path.includes('/11/verify')) {
        return { result: 'failed', reason: '证书链校验失败', checked_at: '2026-12-21T00:00:00Z' }
      }
      return { result: 'unconfigured', reason: '未配置验活探针', checked_at: '2026-12-21T00:00:00Z' }
    })

    const auditor = mount(AamSecretsTab, { props: { canVerify: false, isAuditorOnly: true } })
    await flushPromises()
    expect(auditor.find('[data-testid="secret-verify-btn-10"]').exists()).toBe(false)
    auditor.unmount()

    const admin = mount(AamSecretsTab, { props: { canVerify: true, isAuditorOnly: false } })
    await flushPromises()
    await admin.get('[data-testid="secret-verify-btn-10"]').trigger('click')
    await admin.get('[data-testid="secret-verify-btn-11"]').trigger('click')
    await admin.get('[data-testid="secret-verify-btn-12"]').trigger('click')
    await flushPromises()

    expect(admin.get('[data-testid="secret-verify-result-10"]').text()).toContain('验活通过')
    expect(admin.get('[data-testid="secret-verify-result-10"]').text()).toContain('TLS 握手正常')
    expect(admin.get('[data-testid="secret-verify-result-11"]').text()).toContain('验活失败')
    expect(admin.get('[data-testid="secret-verify-result-11"]').text()).toContain('证书链校验失败')
    expect(admin.get('[data-testid="secret-verify-result-12"]').text()).toContain('未配置探针')
    expect(admin.get('[data-testid="secret-verify-result-12"]').text()).toContain('未配置验活探针')
    admin.unmount()
  })

  it('shows honest empty state and honest 404 degradation without fabricating data', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce({ items: [], total: 0 })
    const empty = mount(AamSecretsTab, { props: { canVerify: true, isAuditorOnly: false } })
    await flushPromises()
    expect(empty.get('[data-testid="secrets-empty"]').text()).toContain('未登记')
    empty.unmount()

    vi.spyOn(api, 'get').mockRejectedValueOnce(new ApiError('Not Found', 404))
    const unavail = mount(AamSecretsTab, { props: { canVerify: true, isAuditorOnly: false } })
    await flushPromises()
    expect(unavail.get('[data-testid="secrets-unavailable"]').text()).toContain('404')
    expect(unavail.get('[data-testid="secrets-unavailable"]').text()).toContain('未展示任何模拟数据')
    unavail.unmount()
  })
})
