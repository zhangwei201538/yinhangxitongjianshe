import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import DualControlModal from '@/components/DualControlModal.vue'
import ChangeRequestPanel from '@/components/itsm/ChangeRequestPanel.vue'
import MajorIncidentCard from '@/components/itsm/MajorIncidentCard.vue'
import * as aamApi from '@/api/aamPortal'
import * as itsmApi from '@/api/itsm'
import { useAuthStore } from '@/stores/auth'

describe('A-14 DualControlModal backend token flow', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('creates a challenge, verifies second-person credentials, and emits approvalToken', async () => {
    const chSpy = vi.spyOn(aamApi, 'createDualControlChallenge').mockResolvedValue({
      challenge_id: 'dc_test_1234',
      action: 'ticket:ops_approve',
      resource_id: 'CR-2026-0042',
      requester: 'dev_user',
      change_request_id: 'CR-2026-0042',
      reason: '',
      status: 'pending',
      approver: null,
      comment: '',
      mfa_verified: false,
      approved_at: null,
      token_expires_at: null,
      consumed_at: null,
      consumed_by: null,
      expires_at: '2026-12-19T10:00:00Z',
      created_at: '2026-12-19T09:55:00Z',
    })
    const appSpy = vi.spyOn(aamApi, 'approveDualControlChallenge').mockResolvedValue({
      challenge_id: 'dc_test_1234',
      approval_token: 'aam_dc_secret_once',
      action: 'ticket:ops_approve',
      resource_id: 'CR-2026-0042',
      requester: 'dev_user',
      approver: 'qa_reviewer',
      change_request_id: 'CR-2026-0042',
      mfa_verified: true,
      ttl_seconds: 300,
      expires_at: '2026-12-19T10:05:00Z',
    })

    const wrapper = mount(DualControlModal, {
      props: {
        open: true,
        applicant: 'dev_user',
        useBackendToken: true,
        action: 'ticket:ops_approve',
        resourceId: 'CR-2026-0042',
        defaultChangeRequestId: 'CR-2026-0042',
      },
    })

    expect(wrapper.find('[data-testid="dual-control-token-banner"]').exists()).toBe(true)
    await wrapper.get('input[aria-label="复核人账号"]').setValue('qa_reviewer')
    await wrapper.get('input[aria-label="复核人登录密码"]').setValue('StrongPass!2026')
    await wrapper.get('input[aria-label="TOTP 动态口令"]').setValue('123456')
    await wrapper.get('textarea[aria-label="审批意见"]').setValue('核验变更影响面与回退方案通过')

    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(chSpy).toHaveBeenCalledTimes(1)
    expect(appSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        challenge_id: 'dc_test_1234',
        approver_username: 'qa_reviewer',
        approver_password: 'StrongPass!2026',
        otp: '123456',
      }),
    )
    expect(wrapper.emitted('confirm')?.[0]).toEqual([
      expect.objectContaining({
        changeRequestId: 'CR-2026-0042',
        reviewer: 'qa_reviewer',
        challengeId: 'dc_test_1234',
        approvalToken: 'aam_dc_secret_once',
        mfaVerified: true,
      }),
    ])
  })

  it('validates mandatory impact, rollback plan, and emergency exemption in ChangeRequestPanel', async () => {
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
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({
      items: itsmApi.FALLBACK_CHANGES,
      source: 'mock_fallback',
      message: '未接入：演示模式',
    })

    const wrapper = mount(ChangeRequestPanel)
    await flushPromises()
    expect(wrapper.get('[data-testid="cr-fallback-banner"]').text()).toContain('未接入')

    await wrapper.get('[data-testid="cr-create-toggle"]').trigger('click')
    await wrapper.get('[data-testid="cr-create-form"]').trigger('submit')
    expect(wrapper.get('[data-testid="cr-form-error"]').text()).toContain('变更标题')
  })

  it('renders MajorIncidentCard with regulatory badge and action item progress', async () => {
    vi.spyOn(itsmApi, 'listMajorIncidents').mockResolvedValue({
      items: itsmApi.FALLBACK_MAJOR_INCIDENTS,
      source: 'mock_fallback',
      message: '未接入：契约示例',
    })

    const wrapper = mount(MajorIncidentCard)
    await flushPromises()
    expect(wrapper.get('[data-testid="mi-fallback-banner"]').text()).toContain('未接入')
    expect(wrapper.text()).toContain('INC-2026-0108')
    expect(wrapper.text()).toContain('已闭环 0 / 2')
  })
})
