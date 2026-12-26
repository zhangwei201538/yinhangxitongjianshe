import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AamIgaTab from '@/components/aam/AamIgaTab.vue'
import { aamIgaApi } from '@/api/aamIga'

vi.mock('@/api/aamIga', () => ({
  aamIgaApi: {
    getOverview: vi.fn(),
    listServiceAccounts: vi.fn(),
    listJml: vi.fn(),
    listRecertifications: vi.fn(),
    listThirdPartyOrgs: vi.fn(),
    listThirdPartyAccess: vi.fn(),
    createServiceAccount: vi.fn(),
    startRotation: vi.fn(),
    confirmRotation: vi.fn(),
    cancelRotation: vi.fn(),
    revokeServiceAccount: vi.fn(),
    createJml: vi.fn(),
    decideJml: vi.fn(),
    applyJml: vi.fn(),
    createThirdPartyOrg: vi.fn(),
    createThirdPartyAccess: vi.fn(),
    revokeThirdPartyAccess: vi.fn(),
    sweepExpiredThirdParty: vi.fn(),
  },
}))

describe('AamIgaTab', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders unconfigured provider chips and service accounts without replayable secrets', async () => {
    vi.mocked(aamIgaApi.getOverview).mockResolvedValue({
      counts: {
        service_accounts_active: 1,
        service_accounts_revoked: 0,
        jml_pending: 0,
        recert_open: 0,
        recert_overdue: 0,
        third_party_orgs: 0,
        third_party_active: 0,
        third_party_expired: 0,
      },
      providers: {
        vault: { status: 'unconfigured', note: 'no vault' },
        hr_feed: { status: 'unconfigured', note: 'no hr' },
      },
    } as never)
    vi.mocked(aamIgaApi.listServiceAccounts).mockResolvedValue({
      items: [
        {
          id: 1,
          service_account_id: 'svc-sync-01',
          name: 'Sync Bot',
          description: '',
          owner: 'sec_admin',
          audiences: ['itsm_hub'],
          scopes: ['itsm:read'],
          token_ttl_minutes: 15,
          secret_fingerprint: 'sha256:abcdef1234567890',
          secret_version: 1,
          rotation_pending: false,
          pending_secret_fingerprint: null,
          pending_secret_version: null,
          pending_created_at: null,
          revocation_epoch: 1,
          status: 'active',
          last_used_at: null,
          expires_at: null,
          created_by: 'sec_admin',
          created_at: '2026-12-26T00:00:00Z',
          updated_at: '2026-12-26T00:00:00Z',
          revoked_at: null,
          revoked_by: null,
        },
      ],
    } as never)
    vi.mocked(aamIgaApi.listJml).mockResolvedValue({ items: [], hr_feed_status: 'unconfigured' } as never)
    vi.mocked(aamIgaApi.listRecertifications).mockResolvedValue({ items: [] } as never)
    vi.mocked(aamIgaApi.listThirdPartyOrgs).mockResolvedValue({ items: [] } as never)
    vi.mocked(aamIgaApi.listThirdPartyAccess).mockResolvedValue({ items: [] } as never)

    const wrapper = mount(AamIgaTab, { props: { isAdmin: true } })
    await flushPromises()

    expect(wrapper.find('[data-testid="iga-provider-strip"]').text()).toContain('vault: unconfigured')
    expect(wrapper.find('[data-testid="iga-provider-strip"]').text()).toContain('hr_feed: unconfigured')
    expect(wrapper.text()).toContain('svc-sync-01')
    expect(wrapper.text()).toContain('sha256:abcdef1234567890')
    expect(wrapper.text()).toContain('itsm_hub')
  })

  it('shows explicit forbidden state on 403 instead of empty list', async () => {
    vi.mocked(aamIgaApi.getOverview).mockRejectedValue({
      status: 403,
      message: 'iga_read_forbidden',
    })
    const wrapper = mount(AamIgaTab, { props: { isAdmin: false } })
    await flushPromises()

    expect(wrapper.find('[data-testid="iga-forbidden"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="iga-error"]').text()).toContain('服务端已拒绝')
  })
})
