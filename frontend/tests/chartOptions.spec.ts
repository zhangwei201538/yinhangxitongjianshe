import { describe, expect, it } from 'vitest'
import { flowLineOption, heatmapOption, nodeMetricsOption, topologyOption } from '@/charts/options'

type AxisLike = { data?: string[] }
type TooltipLike = { formatter?: (params: unknown) => string }

describe('chart options', () => {
  it('disables animations for polling refreshes and formats fresh timestamps locally', () => {
    const option = flowLineOption({
      timestamps: ['2026-12-03T09:00:00Z'],
      avg_cpu: [42],
      avg_mem: [55],
      total_net_mbps: [10],
    })
    expect(option.animation).toBe(false)
    const labels = (option.xAxis as AxisLike).data ?? []
    expect(labels[0]).toMatch(/^\d{2}:\d{2}:\d{2}$/)
  })

  it('uses the escaped topology tooltip', () => {
    const option = topologyOption({
      nodes: [
        {
          id: 'NODE_1',
          name: '<img src=x onerror=alert(1)>',
          category: 2,
          symbolSize: 22,
          status: 'online',
          ip: '"><svg onload=alert(1)>',
          value: '<b>x</b>',
        },
      ],
      links: [],
    })
    expect(option.animation).toBe(false)
    const formatter = (option.tooltip as TooltipLike).formatter
    expect(formatter).toBeTypeOf('function')
    const html = formatter?.({
      dataType: 'node',
      data: { name: '<img src=x onerror=alert(1)>', status: '<script>', ip: '<svg>', value: '<b>x</b>', category: 2 },
    })
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<svg')
    expect(html).not.toContain('<script')
  })

  it('builds empty-data options without throwing', () => {
    expect(() => topologyOption({ nodes: [], links: [] })).not.toThrow()
    expect(() => heatmapOption({ hosts: [], metrics: [], data: [] })).not.toThrow()
    const metricsOption = nodeMetricsOption([])
    expect(metricsOption.animation).toBe(false)
    expect((metricsOption.xAxis as AxisLike).data).toEqual([])
  })

  it('uses the escaped heatmap tooltip', () => {
    const option = heatmapOption({
      hosts: ['<img src=x onerror=alert(1)>'],
      metrics: ['<svg onload=alert(1)>'],
      data: [[0, 0, 7]],
    })
    const formatter = (option.tooltip as TooltipLike).formatter
    const html = formatter?.({ value: [0, 0, 7] })
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<svg')
    expect(html).toContain('7%')
  })
})
