// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import DataTable from '@/components/shared/DataTable.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import SubTabs from '@/components/shared/SubTabs.vue'

describe('Shared UI Primitives', () => {
  it('SubTabs renders active tab and emits update:modelValue', async () => {
    const wrapper = mount(SubTabs, {
      props: {
        modelValue: 'first',
        tabs: [
          { key: 'first', label: '第一项', count: 2, testid: 'tab-first' },
          { key: 'second', label: '第二项', testid: 'tab-second' },
        ],
      },
    })

    expect(wrapper.get('[data-testid="tab-first"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.text()).toContain('(2)')

    await wrapper.get('[data-testid="tab-second"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['second'])
    wrapper.unmount()
  })

  it('ErrorBanner renders message and emits retry', async () => {
    const wrapper = mount(ErrorBanner, {
      props: {
        message: '加载失败',
        showRetry: true,
        retryLabel: '重新加载',
      },
    })

    expect(wrapper.get('[role="alert"]').text()).toContain('加载失败')
    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
    wrapper.unmount()
  })

  it('DataTable handles loading, empty, and row states', () => {
    const loadingWrapper = mount(DataTable, {
      props: { loading: true, loadingText: '加载中...' },
    })
    expect(loadingWrapper.text()).toContain('加载中...')
    loadingWrapper.unmount()

    const emptyWrapper = mount(DataTable, {
      props: { empty: true, emptyText: '暂无记录' },
    })
    expect(emptyWrapper.text()).toContain('暂无记录')
    emptyWrapper.unmount()

    const dataWrapper = mount(DataTable, {
      props: { empty: false },
      slots: {
        header: '<th>名称</th>',
        default: '<tr><td>core-ledger</td></tr>',
      },
    })
    expect(dataWrapper.text()).toContain('名称')
    expect(dataWrapper.text()).toContain('core-ledger')
    dataWrapper.unmount()
  })
})
