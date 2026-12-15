// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import PaginationBar from '@/components/PaginationBar.vue'

describe('zero-data empty states', () => {
  it('renders a zero-total paginator without dividing by zero', () => {
    const wrapper = mount(PaginationBar, { props: { page: 1, pageSize: 20, total: 0 } })
    expect(wrapper.text()).toContain('第 0-0 条 / 共 0 条')
    expect(wrapper.text()).toContain('1 / 1')
    const prev = wrapper.get('button[aria-label="上一页"]')
    const next = wrapper.get('button[aria-label="下一页"]')
    expect(prev.attributes('disabled')).toBeDefined()
    expect(next.attributes('disabled')).toBeDefined()
  })

  it('keeps page controls usable when rows exist', () => {
    const wrapper = mount(PaginationBar, { props: { page: 1, pageSize: 10, total: 25 } })
    expect(wrapper.text()).toContain('第 1-10 条 / 共 25 条')
    expect(wrapper.text()).toContain('1 / 3')
    expect(wrapper.get('button[aria-label="下一页"]').attributes('disabled')).toBeUndefined()
  })
})
