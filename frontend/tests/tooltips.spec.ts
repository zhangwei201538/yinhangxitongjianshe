import { describe, expect, it } from 'vitest'
import { escapeHtml } from '@/utils/escapeHtml'
import { heatmapTooltip, topologyTooltip } from '@/charts/tooltips'

describe('escapeHtml', () => {
  it('escapes markup and attribute delimiters', () => {
    expect(escapeHtml('<img src=x onerror="alert(1)">')).toBe('&lt;img src&#61;x onerror&#61;&quot;alert(1)&quot;&gt;')
    expect(escapeHtml("'&<>`")).toBe('&#39;&amp;&lt;&gt;&#96;')
    expect(escapeHtml(null)).toBe('')
  })
})

describe('topology tooltip', () => {
  it('neutralizes hostile node fields', () => {
    const html = topologyTooltip({
      dataType: 'node',
      data: {
        name: '<img src=x onerror="alert(1)">',
        status: '<script>alert(1)</script>',
        ip: '"><svg onload=alert(1)>',
        value: '<b>pwn</b>',
        category: 2,
      },
    })
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('<svg')
    expect(html).not.toContain('<b>pwn</b>')
    expect(html).not.toContain('style=')
    expect(html).toContain('class="chart-tip-title is-light"')
    expect(html).toContain('class="chart-tip-hint is-light"')
    expect(html).toContain('&lt;img')
    expect(html.toLowerCase()).toContain('&lt;script&gt;')
    expect(html.toLowerCase()).not.toContain('<script>')
  })

  it('uses dark theme CSS class without inline styles', () => {
    const html = topologyTooltip({ dataType: 'node', data: { name: 'core-01', status: 'online', category: 2 } }, 'dark')
    expect(html).not.toContain('style=')
    expect(html).toContain('chart-tip-title is-dark')
    expect(html).toContain('chart-tip-hint is-dark')
  })

  it('returns empty for non-node params', () => {
    expect(topologyTooltip({ dataType: 'edge' })).toBe('')
  })
})

describe('heatmap tooltip', () => {
  it('escapes host/metric and coerces the numeric value', () => {
    const html = heatmapTooltip(
      { value: [0, 0, '<script>alert(1)</script>'] },
      { hosts: ['<img src=x onerror=alert(1)>'], metrics: ['<svg onload=alert(1)>'] },
    )
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<svg')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('style=')
    expect(html).toContain('class="chart-tip-value is-light"')
    expect(html).toContain('&lt;img')
    expect(html).toContain('&lt;svg')
    expect(html).toContain('0%')
  })
})
