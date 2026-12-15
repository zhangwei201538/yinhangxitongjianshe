/**
 * On-demand ECharts 5 registration.
 *
 * Importing the full `echarts` entry pulls every chart type into the lazy
 * dashboard chunk (~1.04 MB pre-gzip). Register only what `@/charts/options`
 * and `ChartPanel.vue` actually build; a missing registration renders a blank
 * chart without any runtime error, so keep this list in sync with options.ts.
 */
import { graphic, init, use } from 'echarts/core'
import { BarChart, GraphChart, HeatmapChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
  VisualMapContinuousComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([
  LineChart, // flowLineOption / nodeMetricsOption line series
  BarChart, // nodeMetricsOption disk-IO bars
  HeatmapChart, // heatmapOption
  GraphChart, // topologyOption (force layout / roam / draggable nodes)
  GridComponent, // grid + xAxis / yAxis for line, bar and heatmap charts
  TooltipComponent, // axis-trigger and custom-formatter tooltips (brings axisPointer)
  LegendComponent, // flowLineOption / nodeMetricsOption legends
  VisualMapContinuousComponent, // heatmapOption continuous visualMap
  CanvasRenderer, // ChartPanel renders with { renderer: 'canvas' }
])

export { graphic, init }
