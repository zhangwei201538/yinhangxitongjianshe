// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import DrBcmPanel from '@/components/dr/DrBcmPanel.vue'
import { useUiStore } from '@/stores/ui'

const TARGETS_FIXTURE = {
  items: [
    {
      id: 10,
      code: 'DRT-CORE-01',
      application: 'core-ledger',
      application_name: '核心账务系统',
      system_tier: 'A',
      system_tier_label: '核心',
      rto_seconds: 900,
      rpo_seconds: 60,
      owner: 'sre-core',
      last_drill_status: 'passed',
      last_drill_passed: true,
      last_drill_at: '2026-12-20T02:00:00Z',
      last_drill_id: 42,
    },
  ],
  total: 1,
}

const RUNBOOKS_FIXTURE = {
  items: [
    {
      id: 20,
      code: 'DRB-CORE-SW',
      name: '核心账务同城双活切换手册',
      target_id: 10,
      mode: 'switchover',
      version: 'v2.1',
      steps: [
        { name: '冻结主库写入', action: 'freeze-primary', executor_role: 'dba', estimated_seconds: 120 },
        { name: '切换流量至灾备中心', action: 'cutover-dns', executor_role: 'netops', estimated_seconds: 180 },
      ],
      step_count: 2,
    },
  ],
  total: 1,
}

function makeExecution(id: number, status: string, step1Status = 'pending') {
  return {
    id,
    code: `DRE-20261224-00${id}`,
    name: `核心演练 #${id}`,
    target_id: 10,
    runbook_id: 20,
    mode: 'drill',
    status,
    is_terminal: ['completed', 'rolled_back', 'aborted'].includes(status),
    target_code: 'DRT-CORE-01',
    application: 'core-ledger',
    application_name: '核心账务系统',
    system_tier: 'A',
    target_rto_seconds: 900,
    target_rpo_seconds: 60,
    actual_rto_seconds: status === 'completed' ? 420 : null,
    actual_rpo_seconds: status === 'completed' ? 15 : null,
    rto_met: status === 'completed' ? true : null,
    rpo_met: status === 'completed' ? true : null,
    overall_passed: status === 'completed' ? true : null,
    steps: [
      { step_no: 1, name: '冻结主库写入', action: 'freeze-primary', executor_role: 'dba', status: step1Status },
      { step_no: 2, name: '切换流量至灾备中心', action: 'cutover-dns', executor_role: 'netops', status: 'pending' },
    ],
  }
}

describe('A-67 DR/BCM target->runbook->execution selection chain and execution 42 regression', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('maps real target fields and routes advance, report, and rollback strictly to execution 42 with 1-based step_index', async () => {
    const exec42Running = makeExecution(42, 'running', 'pending')
    const exec42Switched = makeExecution(42, 'switched', 'passed')
    let currentExecs = [makeExecution(41, 'planned', 'pending'), exec42Running]

    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/dr-bcm/targets') return TARGETS_FIXTURE
      if (path === '/dr-bcm/runbooks') return RUNBOOKS_FIXTURE
      if (path === '/dr-bcm/executions') return { items: currentExecs, total: currentExecs.length }
      return { items: [] }
    })
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ item: makeExecution(42, 'running', 'passed') })
    const downloadSpy = vi.spyOn(api, 'download').mockResolvedValue(undefined)
    const ui = useUiStore()
    vi.spyOn(ui, 'confirmDialog').mockResolvedValue(true)

    const wrapper = mount(DrBcmPanel)
    await flushPromises()

    // Real target fields rendered (application_name, code, system_tier, rto_seconds, rpo_seconds)
    expect(wrapper.text()).toContain('核心账务系统')
    expect(wrapper.text()).toContain('DRT-CORE-01')
    expect(wrapper.text()).toContain('core-ledger')
    expect(wrapper.text()).toContain('900 秒')
    expect(wrapper.text()).toContain('60 秒')

    // Select execution 42 (running)
    await wrapper.get('[data-testid="dr-execution-select"]').setValue('42')
    await flushPromises()

    // Advance step 1 -> must hit /dr-bcm/executions/42/steps/1/advance (NEVER 1 or undefined)
    await wrapper.get('[data-testid="dr-step-advance-1"]').trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith('/dr-bcm/executions/42/steps/1/advance', {})

    // Download report -> must hit /dr-bcm/executions/42/report
    await wrapper.get('[data-testid="dr-download-report-btn"]').trigger('click')
    await flushPromises()
    expect(downloadSpy).toHaveBeenCalledWith('/dr-bcm/executions/42/report', 'dr-bcm-report-42.json')

    // Rollback disabled while running; switch fixture to switched state for execution 42
    expect((wrapper.get('[data-testid="dr-rollback-btn"]').element as HTMLButtonElement).disabled).toBe(true)
    currentExecs = [exec42Switched]
    await wrapper.get('[data-testid="dr-refresh-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="dr-execution-select"]').setValue('42')
    await flushPromises()
    expect((wrapper.get('[data-testid="dr-rollback-btn"]').element as HTMLButtonElement).disabled).toBe(false)

    await wrapper.get('[data-testid="dr-rollback-btn"]').trigger('click')
    await flushPromises()
    expect(postSpy).toHaveBeenCalledWith(
      '/dr-bcm/executions/42/rollback',
      expect.objectContaining({ reason: expect.any(String) }),
    )

    // Zero calls ever hit execution 1 or undefined
    for (const [url] of [...postSpy.mock.calls, ...downloadSpy.mock.calls]) {
      expect(String(url)).not.toContain('/executions/1/')
      expect(String(url)).not.toContain('undefined')
    }
    wrapper.unmount()
  })

  it('blocks step advance and rollback for planned and completed executions', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/dr-bcm/targets') return TARGETS_FIXTURE
      if (path === '/dr-bcm/runbooks') return RUNBOOKS_FIXTURE
      if (path === '/dr-bcm/executions') {
        return {
          items: [makeExecution(51, 'planned', 'pending'), makeExecution(52, 'completed', 'passed')],
          total: 2,
        }
      }
      return { items: [] }
    })
    const postSpy = vi.spyOn(api, 'post')

    const wrapper = mount(DrBcmPanel)
    await flushPromises()

    // Planned execution 51: step advance & rollback disabled
    await wrapper.get('[data-testid="dr-execution-select"]').setValue('51')
    await flushPromises()
    expect((wrapper.get('[data-testid="dr-step-advance-1"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.get('[data-testid="dr-rollback-btn"]').element as HTMLButtonElement).disabled).toBe(true)

    // Completed execution 52: step advance & rollback disabled
    await wrapper.get('[data-testid="dr-execution-select"]').setValue('52')
    await flushPromises()
    expect((wrapper.get('[data-testid="dr-step-advance-1"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.get('[data-testid="dr-rollback-btn"]').element as HTMLButtonElement).disabled).toBe(true)
    expect(postSpy).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
