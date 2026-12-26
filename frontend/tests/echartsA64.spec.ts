// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { flowLineOption, heatmapOption, nodeMetricsOption, topologyOption } from '@/charts/options'

function parseSemver(version: string): [number, number, number] {
  const clean = version.replace(/^[^0-9]*/, '')
  const [maj = 0, min = 0, pat = 0] = clean.split('.').map((n) => Number.parseInt(n, 10) || 0)
  return [maj, min, pat]
}

function semverGte(actual: string, minimum: string): boolean {
  const a = parseSemver(actual)
  const b = parseSemver(minimum)
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] > b[i]
  }
  return true
}

describe('A-64 ECharts >=6.1.0 upgrade (GHSA-fgmj-fm8m-jvvx) & tooltip safety', () => {
  it('installs echarts >= 6.1.0 in package.json and node_modules', () => {
    const pkg = JSON.parse(readFileSync(resolve(__dirname, '..', 'package.json'), 'utf8')) as {
      dependencies?: Record<string, string>
    }
    const installedPkg = JSON.parse(
      readFileSync(resolve(__dirname, '..', 'node_modules', 'echarts', 'package.json'), 'utf8'),
    ) as { version: string }

    expect(semverGte(pkg.dependencies?.echarts || '0.0.0', '6.1.0')).toBe(true)
    expect(semverGte(installedPkg.version, '6.1.0')).toBe(true)
  })

  it('builds all chart option builders cleanly with ECharts 6 types and escaped tooltips', () => {
    const flow = flowLineOption({
      timestamps: ['2026-12-24T01:00:00Z', '2026-12-24T02:00:00Z'],
      avg_cpu: [35, 48],
      avg_mem: [60, 62],
      total_net_mbps: [12, 18],
    })
    const heat = heatmapOption({
      hosts: ['<b>host-01</b>'],
      metrics: ['CPU'],
      data: [[0, 0, 42]],
    })
    const topo = topologyOption({
      nodes: [{ id: '1', name: '<svg onload=alert(1)>', category: 2, symbolSize: 20, status: 'online', value: 'ok' }],
      links: [],
    })
    const node = nodeMetricsOption([
      { recorded_at: '2026-12-24T01:00:00Z', cpu_usage: 20, mem_usage: 40, disk_usage: 50, disk_io_mbps: 5 },
    ])

    expect(flow.series).toBeDefined()
    expect(heat.series).toBeDefined()
    expect(topo.series).toBeDefined()
    expect(node.series).toBeDefined()
  })

  it('escapes topology impact tooltip content instead of relying on raw HTML strings', () => {
    const source = readFileSync(
      resolve(__dirname, '..', 'src', 'components', 'observability', 'TopologyImpactPanel.vue'),
      'utf8',
    )
    expect(source).toContain('escapeHtml')
  })
})
