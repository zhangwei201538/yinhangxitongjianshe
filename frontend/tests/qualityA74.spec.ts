// @vitest-environment happy-dom
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as aamApi from '@/api/aamPortal'
import { api } from '@/api/client'
import * as metricsApi from '@/api/metrics'
import AamSsoTab from '@/components/aam/AamSsoTab.vue'
import AuthImage from '@/components/AuthImage.vue'
import InfraHostModal from '@/components/infra/InfraHostModal.vue'
import ObsShiftModal from '@/components/observability/ObsShiftModal.vue'

describe('A-74 quality, accessibility, copy, dead exports, and domain module split', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('reuses BaseModal in InfraHostModal and ObsShiftModal with Escape close and focus restoration', async () => {
    const trigger = document.createElement('button')
    trigger.textContent = 'open'
    document.body.appendChild(trigger)
    trigger.focus()

    const hostWrapper = mount(InfraHostModal, {
      attachTo: document.body,
      props: {
        open: true,
        editingHostId: null,
        clusters: [{ id: 1, name: '核心集群', env: '生产', idc: 'bj-1', owner: 'ops', status: 'online' } as never],
        error: '',
        hostForm: {
          cluster_id: 1,
          hostname: 'node-01',
          role: 'app',
          ip: '10.0.0.1',
          port: 22,
          ssh_user: 'ops',
          conn_timeout: 10,
          tofu_policy: 'reject',
          idc: 'bj-1',
          env: '生产',
          spec: '8C/16G',
          os_info: 'Kylin',
          key_state: 'pending',
          fingerprint: '',
          status: 'online',
        },
      },
    })
    await flushPromises()

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).not.toBeNull()
    expect(dialog?.getAttribute('aria-labelledby')).toMatch(/^modal-title-/)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(hostWrapper.emitted('close')).toHaveLength(1)
    hostWrapper.unmount()
    expect(document.activeElement).toBe(trigger)

    const shiftWrapper = mount(ObsShiftModal, {
      attachTo: document.body,
      props: {
        open: true,
        error: '',
        shiftForm: {
          shift_date: '2026-12-24',
          primary_name: 'alice',
          secondary_name: 'bob',
          phone_masked: '138****0000',
          change_note: '',
        },
      },
    })
    await flushPromises()
    const shiftDialog = document.body.querySelector('[role="dialog"]')
    expect(shiftDialog?.getAttribute('aria-labelledby')).toMatch(/^modal-title-/)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(shiftWrapper.emitted('close')).toHaveLength(1)
    shiftWrapper.unmount()
    expect(document.activeElement).toBe(trigger)
  })

  it('removes dead exports from aamPortal.ts', () => {
    expect('deleteAamClient' in aamApi).toBe(false)
    expect('listDualControlChallenges' in aamApi).toBe(false)
    expect('verifyDualControlToken' in aamApi).toBe(false)
  })

  it('shows accurate enforced password rotation status in AamSsoTab and honest empty copy in metrics.ts', async () => {
    const wrapper = mount(AamSsoTab, {
      props: {
        overview: null,
        mfaStatus: {
          username: 'admin',
          enrolled: true,
          confirmed: true,
          confirmed_at: '2026-12-24T00:00:00Z',
          created_at: '2026-12-24T00:00:00Z',
        },
        mfaEnrollData: null,
        clients: [],
        sessions: [],
        sessionsRestricted: false,
        rbacEnforcementNote: 'RBAC 参考矩阵不直接参与鉴权',
        isAdmin: true,
        testTokenResult: null,
        mfaCodeInput: '',
        mfaResetPassword: '',
        mfaRotateOtp: '',
        policy: {
          mfa_required: true,
          mfa_methods: ['totp'],
          pkce_s256_required: true,
          session_timeout_minutes: 30,
          idle_lock_minutes: 15,
          max_concurrent_sessions: 3,
          password_rotation_days: 90,
          password_rotation_enforced: true,
        },
        testTokenForm: { client_id: '', username: 'admin', role: 'admin', ttl_minutes: 15 },
      },
    })
    const statusText = wrapper.get('[data-testid="aam-password-policy-status"]').text()
    expect(statusText).toContain('已强制执行')
    expect(statusText).not.toContain('后续需在共享用户模型新增')
    wrapper.unmount()

    vi.spyOn(api, 'get').mockRejectedValueOnce(new Error('503'))
    const journey = await metricsApi.fetchReleaseJourneys()
    expect(journey.source).toBe('unconfigured')
    expect(journey.message).not.toContain('占位')
  })

  it('uses refresh-aware api.fetchBlob in AuthImage instead of bare fetch', async () => {
    const blob = new Blob(['png-bytes'], { type: 'image/png' })
    const fetchBlobSpy = vi.spyOn(api, 'fetchBlob').mockResolvedValueOnce(blob)
    const createUrlSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-url')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})

    const wrapper = mount(AuthImage, { props: { src: '/api/v1/wiki/images/1.png', alt: '架构图' } })
    await flushPromises()
    expect(fetchBlobSpy).toHaveBeenCalledWith('/api/v1/wiki/images/1.png')
    expect(createUrlSpy).toHaveBeenCalledWith(blob)
    expect(wrapper.get('img').attributes('src')).toBe('blob:mock-url')
    wrapper.unmount()
  })

  it('splits round3Subsystems.ts into formal domain API modules and removes external tool IDs from UI_DESIGN_V3.md', () => {
    const apiDir = resolve(__dirname, '..', 'src', 'api')
    expect(existsSync(resolve(apiDir, 'round3Subsystems.ts'))).toBe(false)
    for (const mod of [
      'servicePortal.ts',
      'drBcm.ts',
      'pamCompliance.ts',
      'handover.ts',
      'topology.ts',
      'aiops.ts',
      'finops.ts',
    ]) {
      expect(existsSync(resolve(apiDir, mod))).toBe(true)
    }

    const designDoc = readFileSync(resolve(__dirname, '..', '..', 'docs', 'UI_DESIGN_V3.md'), 'utf8')
    expect(designDoc).not.toContain('Bank Ledger Pro')
    expect(designDoc).not.toContain('7684ae4d-8f45-4e57-b891-1d2b3039a9e6')
  })
})
