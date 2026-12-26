// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/api/client'
import * as itsmApi from '@/api/itsm'
import * as itsmPortalApi from '@/api/itsmPortal'
import * as qaApi from '@/api/qaGate'
import ChangeRequestPanel from '@/components/itsm/ChangeRequestPanel.vue'
import ChangeWorkflowExtras from '@/components/itsm/ChangeWorkflowExtras.vue'
import QualityGatePanel from '@/components/qa/QualityGatePanel.vue'
import { useAuthStore } from '@/stores/auth'

const VALID_SHA256 = `sha256:${'b'.repeat(64)}`
const OTHER_SHA256 = `sha256:${'c'.repeat(64)}`

function makeChange(overrides: Partial<itsmApi.ChangeRequestItem> = {}): itsmApi.ChangeRequestItem {
  return {
    id: 42,
    cr_number: 'CR-2026-0042',
    title: '紧急安全补丁发布',
    app_code: 'CBS',
    app_tier: 'A',
    change_level: 'emergency',
    status: 'executing',
    impact_summary: '核心交易节点滚动重启',
    rollback_plan: '回切上一稳定版本镜像',
    planned_window_start: '2026-12-24T01:00:00Z',
    planned_window_end: '2026-12-24T02:00:00Z',
    freeze_exemption_ref: '',
    requester: 'alice',
    cab_approvers: ['bob', 'carol'],
    dual_approval_required: true,
    required_approvals: 2,
    cab_approvals: [],
    created_at: '2026-12-24T00:00:00Z',
    ...overrides,
  }
}

describe('A-69 ITSM exemption, post-review, failed status, and approval stages', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }
  })

  it('preserves backend failed status instead of falling back to draft', () => {
    const mapped = itsmApi.mapBackendChange({
      id: 77,
      change_no: 'CR-2026-0077',
      title: '失败变更单',
      change_type: 'major',
      application: 'CBS',
      system_tier: 'A',
      status: 'failed',
      applicant: 'alice',
      approvals: [],
    })
    expect(mapped.status).toBe('failed')
  })

  it('shows failed state and mandatory post-review without draft submit button in ChangeRequestPanel', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'ops_user',
      full_name: '运维员',
      role: 'operator',
      email: 'ops@bank.internal',
      is_active: true,
      last_login_at: null,
    }
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/itsm/changes') {
        return {
          items: [
            {
              id: 77,
              change_no: 'CR-2026-0077',
              title: '核心升级失败',
              change_type: 'major',
              application: 'CBS',
              system_tier: 'A',
              status: 'failed',
              applicant: 'alice',
              approvals: [],
            },
          ],
        }
      }
      if (path === '/itsm/changes/metrics') {
        return {
          active_freeze_windows: 0,
          avg_approval_hours: 1.5,
          change_success_rate: 80,
          rollback_rate: 10,
          unreviewed_count: 1,
        }
      }
      throw new Error(`Unexpected GET ${path}`)
    })

    const wrapper = mount(ChangeRequestPanel)
    await flushPromises()

    expect(wrapper.find('[data-testid="cr-submit-cab-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="post-review-mandatory-banner"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('执行失败')
    wrapper.unmount()
  })

  it('submits numeric selected.id for emergency exemption and resets form when switching CR', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      item: {
        id: 5,
        exemption_no: 'EX-20261224-ABCD1234',
        ticket_id: 99,
        reason: '封网紧急止血',
        expires_at: '2026-12-25T12:00:00Z',
        reviewer: 'sec_lead',
        status: 'active',
        active: true,
      },
    })

    const wrapper = mount(ChangeWorkflowExtras, {
      props: {
        selected: makeChange({ id: 42, cr_number: 'CR-2026-0042', change_level: 'emergency', status: 'draft' }),
        currentUsername: 'admin',
        isAdmin: true,
        canWrite: true,
      },
    })

    await wrapper.get('[data-testid="exemption-reason"]').setValue('旧工单草稿原因')
    await wrapper.setProps({
      selected: makeChange({ id: 99, cr_number: 'CR-2026-0099', change_level: 'emergency', status: 'draft' }),
    })
    await flushPromises()

    expect((wrapper.get('[data-testid="exemption-reason"]').element as HTMLInputElement).value).toBe('')
    await wrapper.get('[data-testid="exemption-reason"]').setValue('封网紧急止血')
    await wrapper.get('[data-testid="exemption-expires"]').setValue('2026-12-25T12:00')
    await wrapper.get('[data-testid="exemption-reviewer"]').setValue('sec_lead')
    await wrapper.get('[data-testid="itsm-exemption-form"]').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenCalledTimes(1)
    const [path, body] = postSpy.mock.calls[0]
    expect(path).toBe('/itsm/emergency-exemptions')
    expect((body as Record<string, unknown>).ticket_id).toBe(99)
    expect(typeof (body as Record<string, unknown>).ticket_id).toBe('number')
    expect(wrapper.text()).toContain('EX-20261224-ABCD1234')
    wrapper.unmount()
  })

  it('uses backend-allowed default post-review outcome instead of resolved and updates on CR switch', async () => {
    const allowedOutcomes = new Set([
      'success',
      'succeeded',
      'successful',
      'passed',
      'failed',
      'failure',
      'rolled_back',
      'rollback',
      'partial',
    ])
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: { id: 1 } })

    const wrapper = mount(ChangeWorkflowExtras, {
      props: {
        selected: makeChange({ id: 50, status: 'failed' }),
        currentUsername: 'ops',
        isAdmin: false,
        canWrite: true,
      },
    })

    await wrapper.get('[data-testid="review-lesson"]').setValue('补充发布前探活校验')
    await wrapper.get('[data-testid="itsm-post-review-form"]').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenCalledWith(
      '/itsm/changes/50/post-review',
      expect.objectContaining({ outcome: 'failed', lesson: '补充发布前探活校验' }),
    )
    const sentOutcome = String((postSpy.mock.calls[0][1] as Record<string, unknown>).outcome)
    expect(allowedOutcomes.has(sentOutcome)).toBe(true)
    expect(sentOutcome).not.toBe('resolved')

    await wrapper.setProps({ selected: makeChange({ id: 51, status: 'executing', pvt_result: undefined }) })
    await flushPromises()
    await wrapper.get('[data-testid="review-lesson"]').setValue('常规复盘归档')
    await wrapper.get('[data-testid="itsm-post-review-form"]').trigger('submit')
    await flushPromises()
    expect(postSpy).toHaveBeenLastCalledWith(
      '/itsm/changes/51/post-review',
      expect.objectContaining({ outcome: 'succeeded', lesson: '常规复盘归档' }),
    )
    wrapper.unmount()
  })

  it('sends { stages } envelope in configureChangeApprovals and wires stage config UI for admin', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: { id: 42 } })

    await itsmPortalApi.configureChangeApprovals(42, [
      { stage: 'tech_review', required_role: 'operator' },
      { stage: 'cab_final', required_role: 'admin' },
    ])
    expect(postSpy).toHaveBeenCalledWith('/itsm/changes/42/approvals', {
      stages: [
        { stage: 'tech_review', required_role: 'operator' },
        { stage: 'cab_final', required_role: 'admin' },
      ],
    })

    postSpy.mockClear()
    const wrapper = mount(ChangeWorkflowExtras, {
      props: {
        selected: makeChange({ id: 42, status: 'draft', cab_approvals: [] }),
        currentUsername: 'admin',
        isAdmin: true,
        canWrite: true,
      },
    })
    await wrapper.get('[data-testid="itsm-stage-config-form"]').trigger('submit')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith(
      '/itsm/changes/42/approvals',
      expect.objectContaining({
        stages: expect.arrayContaining([
          expect.objectContaining({
            stage: expect.any(String),
            required_role: expect.stringMatching(/^(operator|admin)$/),
          }),
        ]),
      }),
    )
    wrapper.unmount()
  })

  it('C3: creates emergency draft without free-text exemption bypass and surfaces real backend 409 freeze block', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'ops_user',
      full_name: '运维员',
      role: 'operator',
      email: 'ops@bank.internal',
      is_active: true,
      last_login_at: null,
    }
    const createdRow = {
      id: 88,
      change_no: 'CR-2026-0088',
      title: '封网紧急修复',
      change_type: 'emergency',
      application: 'CBS',
      system_tier: 'A',
      status: 'draft',
      applicant: 'ops_user',
      emergency_exemption_no: '',
      approvals: [],
    }
    let listCalled = 0
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/itsm/changes') {
        listCalled += 1
        return { items: listCalled === 1 ? [] : [createdRow] }
      }
      if (path === '/itsm/changes/metrics') return { active_freeze_windows: 1 }
      throw new Error(`Unexpected GET ${path}`)
    })
    const postSpy = vi.spyOn(api, 'post').mockImplementation(async (path: string) => {
      if (path === '/itsm/changes') return { item: createdRow }
      if (path === '/itsm/changes/88/submit') {
        throw new ApiError('当前处于封网期，未匹配到有效且未过期的正式紧急豁免（ticket_id=88）', 409)
      }
      throw new Error(`Unexpected POST ${path}`)
    })

    const wrapper = mount(ChangeRequestPanel)
    await flushPromises()
    await wrapper.get('[data-testid="cr-create-toggle"]').trigger('click')
    await wrapper.get('input[placeholder*="核心账务"]').setValue('封网紧急修复')
    await wrapper.get('select[aria-label="变更分级"]').setValue('emergency')
    await wrapper.get('textarea[aria-label="影响面说明"]').setValue('影响交易网关内存泄漏紧急热修')
    await wrapper.get('textarea[aria-label="回退方案"]').setValue('回退至修复前镜像版本并重启实例')
    await wrapper.get('input[aria-label="CAB 会签人"]').setValue('bob, carol')
    await wrapper.get('[data-testid="cr-create-form"]').trigger('submit')
    await flushPromises()

    expect(postSpy).toHaveBeenCalledWith(
      '/itsm/changes',
      expect.objectContaining({ change_type: 'emergency', emergency_exemption_no: '' }),
    )

    await wrapper.get('[data-testid="cr-submit-cab-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="cr-action-error"]').text()).toContain('正式紧急豁免')
    wrapper.unmount()
  })
})

describe('C2 QA gate finding-level waiver and exact digest binding', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('passes image_digest to evaluate/uat-signoffs, rejects empty-digest UAT wildcard, and surfaces unwaived findings', async () => {
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/qa/gates?application=CBS') {
        return {
          items: [
            {
              id: 25,
              application: 'CBS',
              version: 'v4.0.0',
              image_digest: VALID_SHA256,
              automation_pass_rate: 99,
              coverage: 90,
              sast_status: 'passed',
              sca_status: 'passed',
              image_scan_status: 'failed',
              image_scan_summary: {
                tool: 'trivy',
                critical: 2,
                high: 0,
                findings: [
                  { id: 'CVE-2026-1111', severity: 'CRITICAL' },
                  { id: 'CVE-2026-9999', severity: 'CRITICAL' },
                ],
              },
              sbom_attachment: 'sbom.cdx.json',
              sbom_digest: VALID_SHA256,
              signature_status: 'verified',
            },
          ],
        }
      }
      if (path.startsWith('/qa/gates/evaluate?')) {
        return {
          result: {
            allowed: false,
            status: 'failed',
            checks: {
              critical_vulnerabilities: {
                status: 'failed',
                total: 2,
                waived: 1,
                unwaived: 1,
                waiver_ids: ['CVE-2026-1111'],
                unwaived_findings: ['CVE-2026-9999'],
                detail: '存在未豁免 Critical 漏洞：CVE-2026-9999',
              },
              uat: {
                status: 'failed',
                detail: 'UAT 签字单未绑定目标 image_digest',
              },
            },
            failed_checks: ['critical_vulnerabilities', 'uat'],
            unconfigured_checks: [],
          },
        }
      }
      if (path.startsWith('/qa/uat-signoffs?')) {
        return {
          items: [
            {
              id: 101,
              test_gate_id: 25,
              application: 'CBS',
              version: 'v4.0.0',
              image_digest: '',
              business_owner: 'biz',
              qa_owner: 'qa',
              conclusion: 'passed',
              opinion: '旧空 digest 签字不应匹配',
              valid: true,
            },
            {
              id: 102,
              test_gate_id: 25,
              application: 'CBS',
              version: 'v4.0.0',
              image_digest: OTHER_SHA256,
              business_owner: 'biz',
              qa_owner: 'qa',
              conclusion: 'passed',
              opinion: '不同 digest 签字不应匹配',
              valid: true,
            },
          ],
        }
      }
      if (path === '/qa/environments?status=active') {
        return { items: [] }
      }
      throw new Error(`Unexpected GET ${path}`)
    })

    const res = await qaApi.fetchQualityGates('CBS')
    expect(getSpy).toHaveBeenCalledWith(
      `/qa/gates/evaluate?application=CBS&version=v4.0.0&image_digest=${encodeURIComponent(VALID_SHA256)}`,
      { timeoutMs: 6000 },
    )
    expect(res.items[0].uat_signoff.status).toBe('pending')
    expect(res.items[0].unwaived_findings).toContain('CVE-2026-9999')
    expect(res.items[0].release_allowed).toBe(false)

    const wrapper = mount(QualityGatePanel, { props: { appCode: 'CBS' } })
    await flushPromises()
    expect(wrapper.get('[data-testid="qa-blocker-list"]').text()).toContain('CVE-2026-9999')
    expect(wrapper.text()).toContain(VALID_SHA256)
    wrapper.unmount()
  })
})
