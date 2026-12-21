// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/api/client'
import type { ChangeRequestItem } from '@/api/itsm'
import ChangeCalendarView from '@/components/itsm/ChangeCalendarView.vue'
import ChangeWorkflowExtras from '@/components/itsm/ChangeWorkflowExtras.vue'

function sampleChange(overrides: Partial<ChangeRequestItem> = {}): ChangeRequestItem {
  return {
    id: 42,
    cr_number: 'CR-2026-0042',
    title: '核心支付网关升级',
    app_code: 'CBS',
    app_tier: 'A',
    change_level: 'major',
    status: 'pending_cab',
    impact_summary: '影响交易网关双活切换',
    rollback_plan: '回退至上一个镜像版本',
    planned_window_start: '2026-12-22T01:00:00Z',
    planned_window_end: '2026-12-22T02:00:00Z',
    requester: 'alice',
    cab_approvers: ['bob'],
    dual_approval_required: true,
    required_approvals: 2,
    cab_approvals: [
      {
        id: 1,
        stage: 'tech_review',
        required_role: 'operator',
        approver: '',
        reviewer: '',
        decision: 'pending',
        comment: '',
        decided_at: null,
      },
      {
        id: 2,
        stage: 'cab_final',
        required_role: 'admin',
        approver: 'carol',
        reviewer: 'carol',
        decision: 'approved',
        comment: '同意',
        decided_at: '2026-12-21T00:00:00Z',
      },
    ],
    created_at: '2026-12-20T00:00:00Z',
    ...overrides,
  }
}

describe('A-46 ITSM approval chain, calendar, post-review, and exemption UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('disables self-approval when current user is the requester', async () => {
    const wrapper = mount(ChangeWorkflowExtras, {
      props: {
        selected: sampleChange({ requester: 'alice' }),
        currentUsername: 'alice',
        isAdmin: true,
        canWrite: true,
      },
    })
    expect(wrapper.find('[data-testid="sod-self-disabled-note"]').exists()).toBe(true)
    expect((wrapper.get('[data-testid="stage-approve-tech_review"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.get('[data-testid="stage-reject-tech_review"]').element as HTMLButtonElement).disabled).toBe(true)
    wrapper.unmount()
  })

  it('handles 409 conflict and 403 SoD errors when deciding an approval stage', async () => {
    const postSpy = vi.spyOn(api, 'post').mockRejectedValueOnce(new ApiError('conflict', 409))
    const wrapper = mount(ChangeWorkflowExtras, {
      props: { selected: sampleChange({ requester: 'alice' }), currentUsername: 'bob', isAdmin: true, canWrite: true },
    })
    await wrapper.get('[data-testid="stage-comment-tech_review"]').setValue('复核通过')
    await wrapper.get('[data-testid="stage-approve-tech_review"]').trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith('/itsm/changes/42/approvals/tech_review/decide', {
      decision: 'approved',
      comment: '复核通过',
    })
    expect(wrapper.get('[data-testid="stage-decide-error"]').text()).toContain('409')

    postSpy.mockRejectedValueOnce(new ApiError('forbidden', 403))
    await wrapper.get('[data-testid="stage-approve-tech_review"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="stage-decide-error"]').text()).toContain('403')
    wrapper.unmount()
  })

  it('renders calendar aggregation and degrades honestly on 404', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      freeze_windows: [
        { id: 1, title: '年终封网', application: 'CBS', start: '2026-12-30T00:00:00Z', end: '2027-01-02T00:00:00Z' },
      ],
      changes: [
        { id: 9, change_no: 'CR-9', title: '灰度扩容', application: 'CBS', planned_start: '2026-12-23T01:00:00Z' },
      ],
      capacity_conflicts: [{ application: 'CBS', window: '2026-12-23 01:00', detail: '与批处理窗口重叠' }],
    })
    const wrapper = mount(ChangeCalendarView)
    await flushPromises()
    expect(wrapper.get('[data-testid="cal-freeze-list"]').text()).toContain('年终封网')
    expect(wrapper.get('[data-testid="cal-change-list"]').text()).toContain('CR-9')
    expect(wrapper.get('[data-testid="cal-conflict-list"]').text()).toContain('与批处理窗口重叠')
    wrapper.unmount()

    vi.spyOn(api, 'get').mockRejectedValueOnce(new ApiError('Not Found', 404))
    const unavail = mount(ChangeCalendarView)
    await flushPromises()
    expect(unavail.get('[data-testid="cal-unavailable"]').text()).toContain('404')
    unavail.unmount()
  })

  it('validates mandatory post-review after rollback and emergency exemption fields', async () => {
    const wrapper = mount(ChangeWorkflowExtras, {
      props: {
        selected: sampleChange({ status: 'rolled_back', pvt_result: 'failed' }),
        currentUsername: 'admin',
        isAdmin: true,
        canWrite: true,
      },
    })
    expect(wrapper.find('[data-testid="post-review-mandatory-banner"]').exists()).toBe(true)

    await wrapper.get('[data-testid="itsm-post-review-form"]').trigger('submit')
    expect(wrapper.get('[data-testid="review-error"]').text()).toContain('必填')

    await wrapper.get('[data-testid="itsm-exemption-form"]').trigger('submit')
    expect(wrapper.get('[data-testid="exemption-error"]').text()).toContain('必填')
    wrapper.unmount()
  })
})
