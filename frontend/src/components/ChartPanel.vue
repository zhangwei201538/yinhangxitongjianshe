<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init } from '@/charts/echarts'
import type { EChartsType } from 'echarts/core'
import type { EChartsOption } from 'echarts'

const props = withDefaults(
  defineProps<{
    option: EChartsOption
    heightClass?: string
    loading?: boolean
    empty?: boolean
    emptyText?: string
  }>(),
  {
    heightClass: 'h-72',
    loading: false,
    empty: false,
    emptyText: '暂无图表数据',
  },
)

const emit = defineEmits<{ (event: 'ready', chart: EChartsType): void }>()

const host = ref<HTMLDivElement | null>(null)
let chart: EChartsType | null = null
let observer: ResizeObserver | null = null
let resizeTimer: number | null = null

function render(): void {
  if (!chart) return
  chart.setOption(props.option, { notMerge: false, lazyUpdate: true })
}

function scheduleResize(): void {
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  resizeTimer = window.setTimeout(() => {
    resizeTimer = null
    chart?.resize()
  }, 200)
}

onMounted(() => {
  if (!host.value) return
  chart = init(host.value, undefined, { renderer: 'canvas' })
  render()
  emit('ready', chart)
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(scheduleResize)
    observer.observe(host.value)
  }
})

// 不用 deep watch：Dashboard 的 option 都是 computed，引用随数据更新，
// deep 遍历大数组（热力图 data 最多几百格）纯属浪费。
watch(() => props.option, render)

onBeforeUnmount(() => {
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  observer?.disconnect()
  observer = null
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div class="relative w-full" :class="heightClass">
    <div ref="host" class="h-full w-full"></div>
    <div v-if="loading" class="absolute inset-0 flex items-center justify-center bg-slate-950/40 text-xs text-slate-400">
      <span class="animate-pulse">正在加载遥测图表...</span>
    </div>
    <!-- 空态用不透明底色盖住残留的旧图帧，避免“空态+旧图”叠影。 -->
    <div v-else-if="empty" class="absolute inset-0 flex items-center justify-center bg-slate-950 text-xs text-slate-400">
      {{ emptyText }}
    </div>
  </div>
</template>
