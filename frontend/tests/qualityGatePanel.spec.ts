import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import QualityGatePanel from '@/components/qa/QualityGatePanel.vue'
import { ApiError, api } from '@/api/client'
import * as qaApi from '@/api/qaGate'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const VALID_SHA256 = `sha256:${'a'.repeat(64)}`

describe('A-21 QA gate DTO adapter', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('queries /qa/gates with application param, evaluates gate, and maps DTO + UAT signoff', async () => {
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/qa/gates?application=CBS') {
        return {
          total: 1,
          items: [
            {
              id: 10,
              application: 'CBS',
              version: 'v3.2.0',
              image_digest: VALID_SHA256,
              test_plan: '核心回归计划',
              automation_pass_rate: 98.5,
              coverage: 86.2,
              sast_status: 'warning',
              sast_summary: { tool: 'semgrep', high: 1 },
              sca_status: 'unconfigured',
              sca_summary: {},
              image_scan_status: 'failed',
              image_scan_summary: { tool: 'trivy', critical: 2, high: 3, medium: 4 },
              sbom_attachment: 'sbom-v3.2.0.cdx.json',
              sbom_digest: VALID_SHA256,
              signature_status: 'verified',
              updated_at: '2026-12-19T08:00:00Z',
            },
          ],
        }
      }
      if (
        path === `/qa/gates/evaluate?application=CBS&version=v3.2.0&image_digest=${encodeURIComponent(VALID_SHA256)}`
      ) {
        return {
          result: {
            application: 'CBS',
            classification: 'core',
            required: true,
            mode: 'strict',
            status: 'failed',
            allowed: false,
            checks: {
              image_scan: { status: 'failed', detail: '镜像存在 Critical 漏洞' },
              sca: { status: 'unconfigured', detail: 'SCA 未配置' },
            },
            failed_checks: ['image_scan'],
            unconfigured_checks: ['sca'],
          },
        }
      }
      if (path === `/qa/uat-signoffs?application=CBS&version=v3.2.0&image_digest=${encodeURIComponent(VALID_SHA256)}`) {
        return {
          items: [
            {
              id: 99,
              test_gate_id: 10,
              application: 'CBS',
              version: 'v3.2.0',
              image_digest: VALID_SHA256,
              business_owner: 'biz_tampered',
              qa_owner: 'qa_tampered',
              conclusion: 'passed',
              opinion: '篡改记录应忽略',
              signed_at: '2026-12-19T08:10:00Z',
              valid: false,
            },
            {
              id: 98,
              test_gate_id: 10,
              application: 'CBS',
              version: 'v3.2.0',
              image_digest: VALID_SHA256,
              business_owner: 'biz_zhang',
              qa_owner: 'qa_li',
              conclusion: 'approved',
              opinion: 'UAT 核心场景验证通过',
              signed_at: '2026-12-19T07:50:00Z',
              valid: true,
            },
          ],
        }
      }
      throw new Error(`Unexpected GET ${path}`)
    })

    const res = await qaApi.fetchQualityGates('CBS')
    expect(res.source).toBe('live')
    expect(getSpy).toHaveBeenCalledWith('/qa/gates?application=CBS', { timeoutMs: 6000 })
    expect(getSpy).toHaveBeenCalledWith(
      `/qa/gates/evaluate?application=CBS&version=v3.2.0&image_digest=${encodeURIComponent(VALID_SHA256)}`,
      { timeoutMs: 6000 },
    )
    expect(getSpy).toHaveBeenCalledWith(
      `/qa/uat-signoffs?application=CBS&version=v3.2.0&image_digest=${encodeURIComponent(VALID_SHA256)}`,
      { timeoutMs: 6000 },
    )
    expect(res.items).toHaveLength(1)
    expect(res.items[0]).toMatchObject({
      id: 10,
      app_code: 'CBS',
      version_ref: 'v3.2.0',
      test_plan_name: '核心回归计划',
      pass_rate: 98.5,
      coverage_percent: 86.2,
      sast_status: 'pending',
      sast_tool: 'semgrep',
      sca_vulns: { critical: null, high: null, medium: null, status: 'unconfigured' },
      image_vulns: { critical: 2, high: 3, medium: 4, status: 'failed', scanner: 'trivy' },
      sbom_status: 'passed',
      signature_status: 'passed',
      uat_signoff: {
        id: 98,
        status: 'approved',
        signer: 'biz_zhang / qa_li',
        signed_at: '2026-12-19T07:50:00Z',
        conclusion: 'UAT 核心场景验证通过',
      },
      release_allowed: false,
    })
    expect('unit_test_status' in res.items[0]).toBe(false)
    expect(res.items[0].blockers.some((b) => b.includes('镜像') || b.includes('image_scan'))).toBe(true)
    expect(res.items[0].blockers.some((b) => b.includes('SCA') || b.includes('sca'))).toBe(true)
  })

  it('never treats evaluation failure as allowed and maps missing SBOM honestly', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/qa/gates') {
        return {
          items: [
            {
              id: 11,
              application: 'PCC',
              version: 'v1.0.0',
              automation_pass_rate: 100,
              coverage: 90,
              sast_status: 'passed',
              sast_summary: {},
              sca_status: 'passed',
              sca_summary: { critical: 0, high: 0 },
              image_scan_status: 'passed',
              image_scan_summary: { critical: 0, high: 0 },
              sbom_attachment: '',
              sbom_digest: '',
              signature_status: 'unconfigured',
            },
          ],
        }
      }
      if (path.startsWith('/qa/gates/evaluate')) {
        throw new ApiError('evaluate unavailable', 503)
      }
      if (path.startsWith('/qa/uat-signoffs')) {
        return { items: [] }
      }
      throw new Error(`Unexpected GET ${path}`)
    })

    const res = await qaApi.fetchQualityGates()
    expect(res.items[0].release_allowed).toBe(false)
    expect(res.items[0].sbom_status).toBe('unconfigured')
    expect(res.items[0].signature_status).toBe('unconfigured')
    expect(res.items[0].uat_signoff.status).toBe('pending')
    expect(res.items[0].blockers.length).toBeGreaterThan(0)
  })

  it('queries /qa/environments?status=active and strips lock_token from frontend model', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      total: 1,
      items: [
        {
          id: 3,
          environment: 'UAT',
          application: 'CBS',
          baseline_version: 'v3.2.0',
          purpose: '双周回归',
          owner: 'zhoumin',
          lock_token: 'SECRET_MUST_NOT_LEAK',
          status: 'active',
          expires_at: '2026-12-20T12:00:00Z',
        },
      ],
    })

    const res = await qaApi.fetchTestEnvReservations()
    expect(getSpy).toHaveBeenCalledWith('/qa/environments?status=active', { timeoutMs: 6000 })
    expect(res.source).toBe('live')
    expect(res.items[0]).toMatchObject({
      id: 3,
      env_name: 'UAT',
      application: 'CBS',
      purpose: '双周回归',
      baseline_version: 'v3.2.0',
      owner: 'zhoumin',
      change_request_id: '—',
      locked: true,
      locked_until: '2026-12-20T12:00:00Z',
      status: 'occupied',
    })
    expect('lock_token' in res.items[0]).toBe(false)
    expect(JSON.stringify(res.items[0])).not.toContain('SECRET_MUST_NOT_LEAK')
  })

  it('posts UAT signoff to /qa/uat-signoffs with normalized backend payload', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      item: {
        id: 21,
        test_gate_id: 10,
        application: 'CBS',
        version: 'v3.2.0',
        business_owner: 'biz_owner',
        qa_owner: 'qa_owner',
        conclusion: 'passed',
        opinion: '验收全部通过',
        signed_at: '2026-12-19T09:00:00Z',
      },
    })

    const saved = await qaApi.submitUatSignoff(10, {
      application: 'CBS',
      version: 'v3.2.0',
      business_owner: 'biz_owner',
      qa_owner: 'qa_owner',
      status: 'approved',
      opinion: '验收全部通过',
    })

    expect(postSpy).toHaveBeenCalledWith('/qa/uat-signoffs', {
      test_gate_id: 10,
      application: 'CBS',
      version: 'v3.2.0',
      business_owner: 'biz_owner',
      qa_owner: 'qa_owner',
      conclusion: 'passed',
      opinion: '验收全部通过',
    })
    expect(saved.status).toBe('approved')
    expect(saved.signer).toBe('biz_owner / qa_owner')
    expect(saved.conclusion).toBe('验收全部通过')
  })
})

describe('A-15 / A-21 QualityGatePanel', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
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

  it('blocks release when Critical vulnerabilities exist and renders updated env board without CR spoofing', async () => {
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
          image_digest: VALID_SHA256,
          test_plan_name: '核心回归计划',
          pass_rate: 98.5,
          coverage_percent: 76,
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
          application: 'CBS',
          purpose: '版本回归',
          baseline_version: 'v3.2.0',
          owner: 'zhoumin',
          change_request_id: '—',
          locked: true,
          locked_until: '2026-12-20T00:00:00Z',
          status: 'occupied',
        },
      ],
    })

    const wrapper = mount(QualityGatePanel, { props: { appCode: 'CBS' } })
    await flushPromises()

    expect(wrapper.get('[data-testid="qa-blocker-list"]').text()).toContain('Critical')
    expect(wrapper.get('[data-testid="qa-release-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="test-env-board"]').text()).toContain('已锁定')
    expect(wrapper.get('[data-testid="test-env-board"]').text()).toContain('CBS')
    expect(wrapper.get('[data-testid="test-env-board"]').text()).toContain('版本回归')
  })

  it('submits UAT signoff with business_owner, qa_owner, opinion and surfaces backend detail errors', async () => {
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
    const ui = useUiStore()
    const notifySpy = vi.spyOn(ui, 'notify')
    const fetchSpy = vi.spyOn(qaApi, 'fetchQualityGates').mockResolvedValue({
      source: 'live',
      items: [
        {
          id: 10,
          app_code: 'CBS',
          version_ref: 'v3.2.0',
          image_digest: VALID_SHA256,
          test_plan_name: '核心回归计划',
          pass_rate: 99,
          coverage_percent: 88,
          sast_status: 'passed',
          sca_vulns: { critical: 0, high: 0, medium: 0, status: 'passed' },
          image_vulns: { critical: 0, high: 0, medium: 0, status: 'passed' },
          sbom_status: 'passed',
          signature_status: 'passed',
          uat_signoff: { status: 'pending', signer: '', signed_at: null, conclusion: '' },
          release_allowed: false,
          blockers: ['缺少 UAT 业务/测试负责人签字单'],
        },
      ],
    })
    vi.spyOn(qaApi, 'fetchTestEnvReservations').mockResolvedValue({ source: 'live', items: [] })
    const signSpy = vi.spyOn(qaApi, 'submitUatSignoff').mockResolvedValue({
      id: 21,
      status: 'approved',
      signer: 'biz_wang / qa_lead',
      signed_at: '2026-12-19T09:00:00Z',
      conclusion: '业务验证通过',
    })

    const wrapper = mount(QualityGatePanel, { props: { appCode: 'CBS' } })
    await flushPromises()

    await wrapper.get('[data-testid="qa-uat-business-owner"]').setValue('biz_wang')
    await wrapper.get('[data-testid="qa-uat-qa-owner"]').setValue('qa_lead')
    await wrapper.get('[data-testid="qa-uat-opinion"]').setValue('业务验证通过')
    await wrapper.get('[data-testid="qa-uat-form"]').trigger('submit')
    await flushPromises()

    expect(signSpy).toHaveBeenCalledWith(10, {
      application: 'CBS',
      version: 'v3.2.0',
      image_digest: VALID_SHA256,
      business_owner: 'biz_wang',
      qa_owner: 'qa_lead',
      status: 'approved',
      opinion: '业务验证通过',
    })
    expect(fetchSpy.mock.calls.length).toBeGreaterThanOrEqual(2)

    signSpy.mockRejectedValueOnce(new ApiError('UAT 签字单的应用/版本与关联门禁记录不一致', 400))
    await wrapper.get('[data-testid="qa-uat-opinion"]').setValue('再次提交测试错误提示')
    await wrapper.get('[data-testid="qa-uat-form"]').trigger('submit')
    await flushPromises()
    expect(notifySpy).toHaveBeenCalledWith('UAT 签字单的应用/版本与关联门禁记录不一致', 'error')
  })
})
