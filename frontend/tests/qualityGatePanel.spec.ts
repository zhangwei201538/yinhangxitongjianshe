import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import QualityGatePanel from '@/components/qa/QualityGatePanel.vue'
import * as qaApi from '@/api/qaGate'
import { useAuthStore } from '@/stores/auth'

describe('A-15 QualityGatePanel', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('honestly displays unconfigured state and blocks release when backend is unavailable', async () => {
    vi.spyOn(qaApi, 'fetchQualityGates').mockResolvedValue({
      items: [],
      source: 'unconfigured',
      message: '未配置 / 未采集：后端暂未接入',
    })
    vi.spyOn(qaApi, 'fetchTestEnvReservations').mockResolvedValue({
      items: [],
      source: 'unconfigured',
    })

    const wrapper = mount(QualityGatePanel, { props: { appCode: 'CBS' } })
    await flushPromises()

    expect(wrapper.get('[data-testid="qa-unconfigured-banner"]').text()).toContain('未配置')
    expect(wrapper.text()).toContain('未采集')
    expect(wrapper.get('[data-testid="qa-release-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="test-env-board"]').text()).toContain('SIT')
  })

  it('blocks release when Critical vulnerabilities exist or UAT signoff is pending', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'qa_lead',
      full_name: '质量负责人',
      role: 'operator',
      email: 'qa@bank.internal',
      is_active: true,
      last_login_at: null,
    }

    vi.spyOn(qaApi, 'fetchQualityGates').mockResolvedValue({
      source: 'live',
      items: [
        {
          id: 10,
          app_code: 'CBS',
          version_ref: 'v3.2.0',
          image_digest: 'sha256:abc',
          test_plan_name: '核心回归计划',
          pass_rate: 98.5,
          coverage_percent: 76,
          unit_test_status: 'passed',
          sast_status: 'unconfigured',
          sca_vulns: { critical: 0, high: 1, medium: 2, status: 'passed' },
          image_vulns: { critical: 2, high: 3, medium: 5, status: 'failed' },
          sbom_status: 'passed',
          signature_status: 'unconfigured',
          uat_signoff: { status: 'pending', signer: '', signed_at: null, conclusion: '' },
          release_allowed: false,
          blockers: ['镜像存在 2 个 Critical 漏洞', 'UAT 尚未签字'],
        },
      ],
    })
    vi.spyOn(qaApi, 'fetchTestEnvReservations').mockResolvedValue({
      source: 'live',
      items: [
        {
          id: 1,
          env_name: 'UAT',
          baseline_version: 'v3.2.0',
          owner: 'zhoumin',
          change_request_id: 'CR-2026-0042',
          locked: true,
          locked_until: '2026-12-20',
          status: 'occupied',
        },
      ],
    })

    const wrapper = mount(QualityGatePanel, { props: { appCode: 'CBS' } })
    await flushPromises()

    expect(wrapper.get('[data-testid="qa-blocker-list"]').text()).toContain('Critical')
    expect(wrapper.get('[data-testid="qa-release-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="test-env-board"]').text()).toContain('已锁定')
    expect(wrapper.get('[data-testid="test-env-board"]').text()).toContain('CR-2026-0042')
  })
})
