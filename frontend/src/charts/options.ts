import { graphic } from '@/charts/echarts'
import type { EChartsOption } from 'echarts'
import type { TopologyLink, TopologyNode } from '@/api/types'
import { heatmapTooltip, topologyTooltip } from '@/charts/tooltips'
import { fmtTimeShort } from '@/utils/time'

export type ChartTheme = 'light' | 'dark'

interface Palette {
  axis: string
  muted: string
  inkStrong: string
  axisLine: string
  grid: string
  surface: string
  tooltipBg: string
  tooltipBorder: string
  tooltipText: string
  cpu: string
  cpuAreaTop: string
  cpuAreaBottom: string
  mem: string
  net: string
  nodeBorder: string
  linkLine: string
  splitAreas: [string, string]
  heatmapRange: string[]
  heatmapLabel: string
  statusColors: Record<string, string>
}

function resolveTheme(theme?: ChartTheme): ChartTheme {
  if (theme === 'light' || theme === 'dark') return theme
  if (typeof document !== 'undefined') {
    const attr = document.documentElement.getAttribute('data-theme')
    if (attr === 'dark') return 'dark'
    if (attr === 'light') return 'light'
    if (document.documentElement.classList.contains('dark')) return 'dark'
  }
  return 'light'
}

function readCssVar(name: string, fallback: string): string {
  if (typeof document === 'undefined' || typeof getComputedStyle !== 'function') return fallback
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value || fallback
}

function getPalette(theme?: ChartTheme): Palette {
  const resolved = resolveTheme(theme)
  if (resolved === 'dark') {
    return {
      axis: readCssVar('--color-muted', '#9aa7b6'),
      muted: readCssVar('--color-subtle', '#738193'),
      inkStrong: readCssVar('--color-text-strong', '#dbe3ed'),
      axisLine: readCssVar('--color-border-strong', 'rgba(148, 163, 184, 0.25)'),
      grid: readCssVar('--color-border-subtle', 'rgba(148, 163, 184, 0.1)'),
      surface: readCssVar('--color-surface', '#12171f'),
      tooltipBg: readCssVar('--color-header-bg', 'rgba(13, 18, 24, 0.97)'),
      tooltipBorder: readCssVar('--color-border-strong', '#3b4758'),
      tooltipText: readCssVar('--color-text', '#e6ebf1'),
      cpu: readCssVar('--color-accent', '#d08a52'),
      cpuAreaTop: 'rgba(208, 138, 82, 0.18)',
      cpuAreaBottom: 'rgba(208, 138, 82, 0.01)',
      mem: readCssVar('--color-brand', '#4b89cc'),
      net: readCssVar('--color-success', '#5fbf8f'),
      nodeBorder: readCssVar('--color-border-strong', '#c9d4e0'),
      linkLine: readCssVar('--color-border-strong', 'rgba(148, 163, 184, 0.35)'),
      splitAreas: ['rgba(23, 30, 40, 0.5)', 'rgba(18, 23, 31, 0.35)'],
      heatmapRange: ['#161d26', '#2c4354', '#4e7385', '#b06a3f', '#d65f62'],
      heatmapLabel: readCssVar('--color-text-strong', '#f1f5f9'),
      statusColors: {
        online: readCssVar('--color-success', '#5fbf8f'),
        warning: readCssVar('--color-warning', '#e2a03f'),
        critical: readCssVar('--color-danger', '#e06c75'),
        offline: readCssVar('--color-subtle', '#64748b'),
        unknown: readCssVar('--color-muted', '#8b9bb4'),
      },
    }
  }
  return {
    axis: readCssVar('--color-muted', '#4b5565'),
    muted: readCssVar('--color-subtle', '#6b7280'),
    inkStrong: readCssVar('--color-text-strong', '#0b1220'),
    axisLine: readCssVar('--color-input-border', '#cbd5e1'),
    grid: readCssVar('--color-border-subtle', 'rgba(15, 23, 42, 0.08)'),
    surface: readCssVar('--color-surface', '#ffffff'),
    tooltipBg: readCssVar('--color-surface', 'rgba(255, 255, 255, 0.98)'),
    tooltipBorder: readCssVar('--color-border-strong', '#b8c4d4'),
    tooltipText: readCssVar('--color-text', '#111827'),
    cpu: readCssVar('--color-brand', '#16528e'),
    cpuAreaTop: 'rgba(22, 82, 142, 0.16)',
    cpuAreaBottom: 'rgba(22, 82, 142, 0.01)',
    mem: readCssVar('--color-accent', '#9a6332'),
    net: readCssVar('--color-success', '#15803d'),
    nodeBorder: readCssVar('--color-surface', '#ffffff'),
    linkLine: readCssVar('--color-border-strong', 'rgba(71, 85, 105, 0.32)'),
    splitAreas: [readCssVar('--color-surface-raised', '#f8fafc'), readCssVar('--color-surface-hover', '#f1f5f9')],
    heatmapRange: ['#f1f5f9', '#dbeafe', '#93c5fd', '#fcd34d', '#fca5a5'],
    heatmapLabel: readCssVar('--color-text-strong', '#0b1220'),
    statusColors: {
      online: readCssVar('--color-success', '#15803d'),
      warning: readCssVar('--color-warning', '#b45309'),
      critical: readCssVar('--color-danger', '#be123c'),
      offline: readCssVar('--color-subtle', '#64748b'),
      unknown: readCssVar('--color-placeholder', '#94a3b8'),
    },
  }
}

function tooltipBase(p: Palette, trigger: 'axis' | 'item' = 'axis') {
  return {
    trigger,
    backgroundColor: p.tooltipBg,
    borderColor: p.tooltipBorder,
    borderWidth: 1,
    textStyle: { color: p.tooltipText, fontSize: 12 },
  }
}

export function flowLineOption(
  series: {
    timestamps: string[]
    avg_cpu: number[]
    avg_mem: number[]
    total_net_mbps: number[]
  },
  theme?: ChartTheme,
): EChartsOption {
  const p = getPalette(theme)
  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: tooltipBase(p, 'axis'),
    legend: {
      top: 0,
      left: 'center',
      itemGap: 16,
      textStyle: { color: p.axis, fontSize: 12 },
      data: ['集群平均 CPU %', '集群平均内存 %', '总网络吞吐 MB/s'],
    },
    grid: { left: 48, right: 56, top: 48, bottom: 26 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: series.timestamps.map((timestamp) => fmtTimeShort(timestamp)),
      axisLine: { lineStyle: { color: p.axisLine } },
      axisLabel: { color: p.axis, fontSize: 11 },
    },
    yAxis: [
      {
        type: 'value',
        name: '%',
        max: 100,
        nameGap: 10,
        nameTextStyle: { color: p.muted },
        splitLine: { lineStyle: { color: p.grid, type: 'dashed' } },
        axisLabel: { color: p.axis, fontSize: 11 },
      },
      {
        type: 'value',
        name: 'MB/s',
        nameGap: 10,
        nameTextStyle: { color: p.muted },
        splitLine: { show: false },
        axisLabel: { color: p.axis, fontSize: 11 },
      },
    ],
    series: [
      {
        name: '集群平均 CPU %',
        type: 'line',
        smooth: true,
        symbol: 'circle',
        symbolSize: 5,
        data: series.avg_cpu,
        itemStyle: { color: p.cpu },
        lineStyle: { width: 2 },
        areaStyle: {
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: p.cpuAreaTop },
            { offset: 1, color: p.cpuAreaBottom },
          ]),
        },
      },
      {
        name: '集群平均内存 %',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: series.avg_mem,
        itemStyle: { color: p.mem },
        lineStyle: { width: 2 },
      },
      {
        name: '总网络吞吐 MB/s',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'none',
        data: series.total_net_mbps,
        itemStyle: { color: p.net },
        lineStyle: { width: 1.6, type: 'dashed' },
      },
    ],
  }
}

export function topologyOption(
  topology: { nodes: TopologyNode[]; links: TopologyLink[] },
  theme?: ChartTheme,
): EChartsOption {
  const p = getPalette(theme)
  const nodes = topology.nodes.map((node) => {
    const color = node.category === 0 ? p.cpu : (p.statusColors[node.status] ?? p.statusColors.unknown)
    return {
      ...node,
      itemStyle: {
        color,
        borderColor: p.nodeBorder,
        borderWidth: node.category === 0 ? 2 : 1.5,
      },
      label: {
        show: true,
        position: 'bottom' as const,
        distance: 6,
        color: p.inkStrong,
        fontSize: node.category === 0 ? 12 : 11,
      },
    }
  })

  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: {
      ...tooltipBase(p, 'item'),
      formatter: (params: unknown) =>
        topologyTooltip(params as Parameters<typeof topologyTooltip>[0], resolveTheme(theme)),
    },
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        top: 36,
        bottom: 48,
        left: 72,
        right: 72,
        force: {
          repulsion: 185,
          edgeLength: [55, 88],
          gravity: 0.28,
          layoutAnimation: false,
        },
        data: nodes,
        links: topology.links.map((link) => ({
          ...link,
          lineStyle: {
            color: p.linkLine,
            width: 1.3,
            curveness: 0.12,
          },
        })),
        emphasis: { focus: 'adjacency' },
      },
    ],
  }
}

export function heatmapOption(
  heatmap: { hosts: string[]; metrics: string[]; data: [number, number, number][] },
  theme?: ChartTheme,
): EChartsOption {
  const p = getPalette(theme)
  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: {
      ...tooltipBase(p, 'item'),
      position: 'top',
      formatter: (params: unknown) =>
        heatmapTooltip(params as Parameters<typeof heatmapTooltip>[0], heatmap, resolveTheme(theme)),
    },
    grid: { left: 132, right: 20, top: 14, bottom: 42 },
    xAxis: {
      type: 'category',
      data: heatmap.metrics,
      splitArea: { show: true, areaStyle: { color: p.splitAreas } },
      axisLabel: { color: p.axis, fontSize: 11 },
      axisLine: { lineStyle: { color: p.axisLine } },
    },
    yAxis: {
      type: 'category',
      data: heatmap.hosts,
      axisLabel: { color: p.inkStrong, fontSize: 11 },
      axisLine: { lineStyle: { color: p.axisLine } },
    },
    visualMap: {
      min: 0,
      max: 100,
      calculable: false,
      orient: 'horizontal',
      left: 'center',
      bottom: 2,
      itemHeight: 140,
      itemWidth: 10,
      textStyle: { color: p.axis, fontSize: 10 },
      inRange: {
        color: p.heatmapRange,
      },
    },
    series: [
      {
        name: '利用率',
        type: 'heatmap',
        data: heatmap.data,
        label: {
          show: true,
          color: p.heatmapLabel,
          fontSize: 10,
          formatter: (params: unknown) => {
            const value = (params as { value?: [number, number, unknown] }).value?.[2]
            return `${Number.isFinite(Number(value)) ? Number(value) : 0}`
          },
        },
      },
    ],
  }
}

export function nodeMetricsOption(
  rows: {
    recorded_at: string
    cpu_usage: number
    mem_usage: number
    disk_usage: number
    disk_io_mbps: number
  }[],
  theme?: ChartTheme,
): EChartsOption {
  const p = getPalette(theme)
  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: tooltipBase(p, 'axis'),
    legend: {
      top: 0,
      left: 'center',
      textStyle: { color: p.axis, fontSize: 12 },
      data: ['CPU %', '内存 %', '磁盘 %', '磁盘 IO MB/s'],
    },
    grid: { left: 46, right: 48, top: 42, bottom: 26 },
    xAxis: {
      type: 'category',
      data: rows.map((row) => fmtTimeShort(row.recorded_at)),
      axisLabel: { color: p.axis, fontSize: 11 },
      axisLine: { lineStyle: { color: p.axisLine } },
    },
    yAxis: [
      {
        type: 'value',
        max: 100,
        splitLine: { lineStyle: { color: p.grid, type: 'dashed' } },
        axisLabel: { color: p.axis, fontSize: 11 },
      },
      {
        type: 'value',
        splitLine: { show: false },
        axisLabel: { color: p.axis, fontSize: 11 },
      },
    ],
    series: [
      {
        name: 'CPU %',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: rows.map((row) => row.cpu_usage),
        itemStyle: { color: p.cpu },
        lineStyle: { width: 2 },
      },
      {
        name: '内存 %',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: rows.map((row) => row.mem_usage),
        itemStyle: { color: p.mem },
        lineStyle: { width: 2 },
      },
      {
        name: '磁盘 %',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: rows.map((row) => row.disk_usage),
        itemStyle: { color: p.net },
        lineStyle: { width: 2 },
      },
      {
        name: '磁盘 IO MB/s',
        type: 'bar',
        yAxisIndex: 1,
        barMaxWidth: 14,
        data: rows.map((row) => row.disk_io_mbps),
        itemStyle: { color: p.cpuAreaTop },
      },
    ],
  }
}
