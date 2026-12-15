import { graphic } from '@/charts/echarts'
import type { EChartsOption } from 'echarts'
import type { TopologyLink, TopologyNode } from '@/api/types'
import { heatmapTooltip, topologyTooltip } from '@/charts/tooltips'
import { fmtTimeShort } from '@/utils/time'

// Restrained operations palette: graphite base, copper accent, semantic status colors.
const AXIS_COLOR = '#9aa7b6'
const GRID_COLOR = 'rgba(148, 163, 184, 0.1)'
const TOOLTIP_BG = 'rgba(13, 18, 24, 0.97)'
const TOOLTIP_BORDER = '#3b4758'
const COPPER = '#d08a52'
const STEEL = '#7b9bb3'
const SAGE = '#8f9f89'

const STATUS_COLORS: Record<string, string> = {
  online: '#5f9e99',
  warning: '#d99a4a',
  critical: '#d96b73',
  offline: '#64748b',
  unknown: '#8b9bb4',
}

function tooltipBase(trigger: 'axis' | 'item' = 'axis') {
  return {
    trigger,
    backgroundColor: TOOLTIP_BG,
    borderColor: TOOLTIP_BORDER,
    textStyle: { color: '#e6ebf1', fontSize: 12 },
  }
}

export function flowLineOption(series: {
  timestamps: string[]
  avg_cpu: number[]
  avg_mem: number[]
  total_net_mbps: number[]
}): EChartsOption {
  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: tooltipBase('axis'),
    legend: {
      top: 0,
      right: 10,
      textStyle: { color: AXIS_COLOR, fontSize: 12 },
      data: ['集群平均 CPU %', '集群平均内存 %', '总网络吞吐 MB/s'],
    },
    grid: { left: 46, right: 50, top: 38, bottom: 26 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: series.timestamps.map((timestamp) => fmtTimeShort(timestamp)),
      axisLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.25)' } },
      axisLabel: { color: AXIS_COLOR, fontSize: 11 },
    },
    yAxis: [
      {
        type: 'value',
        name: '%',
        max: 100,
        nameTextStyle: { color: '#738193' },
        splitLine: { lineStyle: { color: GRID_COLOR, type: 'dashed' } },
        axisLabel: { color: AXIS_COLOR, fontSize: 11 },
      },
      {
        type: 'value',
        name: 'MB/s',
        nameTextStyle: { color: '#738193' },
        splitLine: { show: false },
        axisLabel: { color: AXIS_COLOR, fontSize: 11 },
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
        itemStyle: { color: COPPER },
        lineStyle: { width: 2 },
        areaStyle: {
          color: new graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: 'rgba(208, 138, 82, 0.18)' },
            { offset: 1, color: 'rgba(208, 138, 82, 0.01)' },
          ]),
        },
      },
      {
        name: '集群平均内存 %',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: series.avg_mem,
        itemStyle: { color: STEEL },
        lineStyle: { width: 2 },
      },
      {
        name: '总网络吞吐 MB/s',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'none',
        data: series.total_net_mbps,
        itemStyle: { color: SAGE },
        lineStyle: { width: 1.6, type: 'dashed' },
      },
    ],
  }
}

export function topologyOption(topology: { nodes: TopologyNode[]; links: TopologyLink[] }): EChartsOption {
  const nodes = topology.nodes.map((node) => {
    const color = node.category === 0 ? COPPER : STATUS_COLORS[node.status] ?? '#8b9bb4'
    return {
      ...node,
      itemStyle: {
        color,
        borderColor: '#c9d4e0',
        borderWidth: node.category === 0 ? 2 : 1,
      },
      label: {
        show: true,
        position: 'bottom' as const,
        color: '#c3cedb',
        fontSize: node.category === 0 ? 12 : 11,
      },
    }
  })

  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: {
      ...tooltipBase('item'),
      formatter: (params: unknown) => topologyTooltip(params as Parameters<typeof topologyTooltip>[0]),
    },
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        force: {
          repulsion: 220,
          edgeLength: [55, 95],
          gravity: 0.14,
          layoutAnimation: false,
        },
        data: nodes,
        links: topology.links.map((link) => ({
          ...link,
          lineStyle: {
            color: 'rgba(148, 163, 184, 0.3)',
            width: 1.2,
            curveness: 0.12,
          },
        })),
        emphasis: { focus: 'adjacency' },
      },
    ],
  }
}

export function heatmapOption(heatmap: { hosts: string[]; metrics: string[]; data: [number, number, number][] }): EChartsOption {
  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: {
      ...tooltipBase('item'),
      position: 'top',
      formatter: (params: unknown) => heatmapTooltip(params as Parameters<typeof heatmapTooltip>[0], heatmap),
    },
    grid: { left: 132, right: 20, top: 14, bottom: 42 },
    xAxis: {
      type: 'category',
      data: heatmap.metrics,
      splitArea: { show: true, areaStyle: { color: ['rgba(23, 30, 40, 0.5)', 'rgba(18, 23, 31, 0.35)'] } },
      axisLabel: { color: AXIS_COLOR, fontSize: 11 },
      axisLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.25)' } },
    },
    yAxis: {
      type: 'category',
      data: heatmap.hosts,
      axisLabel: { color: '#c3cedb', fontSize: 11 },
      axisLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.25)' } },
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
      textStyle: { color: AXIS_COLOR, fontSize: 10 },
      inRange: {
        color: ['#161d26', '#2c4354', '#4e7385', '#b06a3f', '#d65f62'],
      },
    },
    series: [
      {
        name: '利用率',
        type: 'heatmap',
        data: heatmap.data,
        label: {
          show: true,
          color: '#f1f5f9',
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

export function nodeMetricsOption(rows: {
  recorded_at: string
  cpu_usage: number
  mem_usage: number
  disk_usage: number
  disk_io_mbps: number
}[]): EChartsOption {
  return {
    animation: false,
    backgroundColor: 'transparent',
    tooltip: tooltipBase('axis'),
    legend: {
      top: 0,
      textStyle: { color: AXIS_COLOR, fontSize: 12 },
      data: ['CPU %', '内存 %', '磁盘 %', '磁盘 IO MB/s'],
    },
    grid: { left: 44, right: 44, top: 36, bottom: 26 },
    xAxis: {
      type: 'category',
      data: rows.map((row) => fmtTimeShort(row.recorded_at)),
      axisLabel: { color: AXIS_COLOR, fontSize: 11 },
      axisLine: { lineStyle: { color: 'rgba(148, 163, 184, 0.25)' } },
    },
    yAxis: [
      {
        type: 'value',
        max: 100,
        splitLine: { lineStyle: { color: GRID_COLOR, type: 'dashed' } },
        axisLabel: { color: AXIS_COLOR, fontSize: 11 },
      },
      {
        type: 'value',
        splitLine: { show: false },
        axisLabel: { color: AXIS_COLOR, fontSize: 11 },
      },
    ],
    series: [
      { name: 'CPU %', type: 'line', smooth: true, symbol: 'none', data: rows.map((row) => row.cpu_usage), itemStyle: { color: COPPER }, lineStyle: { width: 2 } },
      { name: '内存 %', type: 'line', smooth: true, symbol: 'none', data: rows.map((row) => row.mem_usage), itemStyle: { color: STEEL }, lineStyle: { width: 2 } },
      { name: '磁盘 %', type: 'line', smooth: true, symbol: 'none', data: rows.map((row) => row.disk_usage), itemStyle: { color: SAGE }, lineStyle: { width: 2 } },
      {
        name: '磁盘 IO MB/s',
        type: 'bar',
        yAxisIndex: 1,
        barMaxWidth: 14,
        data: rows.map((row) => row.disk_io_mbps),
        itemStyle: { color: 'rgba(208, 138, 82, 0.45)' },
      },
    ],
  }
}
