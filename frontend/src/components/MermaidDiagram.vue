<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Maximize2, Minimize2, RotateCcw, ZoomIn, ZoomOut } from '@lucide/vue'
import { useAppContextStore } from '@/stores/appContext'

const props = withDefaults(
  defineProps<{
    code: string
    compact?: boolean
  }>(),
  {
    compact: false,
  },
)

const appContext = useAppContextStore()
const containerRef = ref<HTMLDivElement | null>(null)
const loading = ref(false)
const renderError = ref('')
const rendered = ref(false)
const scale = ref(1)
const fullscreen = ref(false)

const renderId = `mmd-${Math.random().toString(36).slice(2, 10)}`
const hasCode = computed(() => Boolean((props.code || '').trim()))
let disposed = false
let renderSeq = 0

function readCssToken(name: string, fallback: string): string {
  if (typeof window === 'undefined' || typeof getComputedStyle === 'undefined') return fallback
  const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return val || fallback
}

function buildThemeVariables(): Record<string, string | boolean> {
  const isDark = appContext.theme === 'dark'
  return {
    darkMode: isDark,
    background: readCssToken('--color-surface', isDark ? '#0f172a' : '#ffffff'),
    primaryColor: readCssToken('--color-surface-raised', isDark ? '#1e293b' : '#f8fafc'),
    primaryTextColor: readCssToken('--color-text-strong', isDark ? '#f8fafc' : '#0b1220'),
    primaryBorderColor: readCssToken('--color-brand', isDark ? '#38bdf8' : '#16528e'),
    lineColor: readCssToken('--color-muted', isDark ? '#94a3b8' : '#4b5565'),
    secondaryColor: readCssToken('--color-brand-soft', isDark ? 'rgba(56,189,248,0.12)' : 'rgba(22,82,142,0.08)'),
    tertiaryColor: readCssToken('--color-bg-soft', isDark ? '#0b1220' : '#eaeff5'),
    mainBkg: readCssToken('--color-surface-raised', isDark ? '#1e293b' : '#f8fafc'),
    nodeBorder: readCssToken('--color-border-strong', isDark ? '#475569' : '#b8c4d4'),
    clusterBkg: readCssToken('--color-surface', isDark ? '#0f172a' : '#ffffff'),
    clusterBorder: readCssToken('--color-border', isDark ? '#334155' : '#d8e0ea'),
    titleColor: readCssToken('--color-text-strong', isDark ? '#f8fafc' : '#0b1220'),
    edgeLabelBackground: readCssToken('--color-surface', isDark ? '#0f172a' : '#ffffff'),
    fontFamily: readCssToken('--font-sans', 'sans-serif'),
  }
}

function clearHost(): void {
  if (containerRef.value) {
    containerRef.value.replaceChildren()
  }
}

async function renderDiagram(): Promise<void> {
  const src = (props.code || '').trim()
  const seq = ++renderSeq
  renderError.value = ''
  rendered.value = false
  if (!src) {
    clearHost()
    return
  }

  loading.value = true
  try {
    // Lazy-load bundled offline Mermaid with strict security mode (zero CDN).
    const { default: mermaid } = await import('mermaid')
    if (disposed || seq !== renderSeq) return
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      theme: 'base',
      themeVariables: buildThemeVariables(),
      fontFamily: readCssToken('--font-sans', 'sans-serif'),
    })
    const { svg } = await mermaid.render(`${renderId}-${Date.now()}`, src)
    if (disposed || seq !== renderSeq) return
    const host = containerRef.value
    if (!host) return

    // Strict mode renders sanitized SVG; parse via DOMParser to avoid raw HTML sinks.
    const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
    const svgEl = doc.documentElement
    if (svgEl && svgEl.nodeName.toLowerCase() === 'svg') {
      svgEl.style.maxWidth = '100%'
      svgEl.style.height = 'auto'
      svgEl.style.display = 'block'
      svgEl.style.margin = '0 auto'
      host.replaceChildren(document.importNode(svgEl, true))
      rendered.value = true
    } else {
      renderError.value = 'Mermaid 渲染输出无效 SVG'
      clearHost()
    }
  } catch (err) {
    if (disposed || seq !== renderSeq) return
    renderError.value = (err as Error).message || 'Mermaid 语法解析失败'
    clearHost()
  } finally {
    if (!disposed && seq === renderSeq) {
      loading.value = false
    }
  }
}

function zoomIn(): void {
  scale.value = Math.min(2.2, Number((scale.value + 0.2).toFixed(2)))
}

function zoomOut(): void {
  scale.value = Math.max(0.6, Number((scale.value - 0.2).toFixed(2)))
}

function resetZoom(): void {
  scale.value = 1
}

function toggleFullscreen(): void {
  fullscreen.value = !fullscreen.value
}

function handleEscapeKey(event: KeyboardEvent): void {
  if (event.key === 'Escape' && fullscreen.value) {
    fullscreen.value = false
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleEscapeKey)
  void renderDiagram()
})

onBeforeUnmount(() => {
  disposed = true
  window.removeEventListener('keydown', handleEscapeKey)
})

watch(
  () => [props.code, appContext.theme],
  () => {
    void renderDiagram()
  },
)
</script>

<template>
  <div
    :class="
      fullscreen
        ? 'fixed inset-0 z-50 flex flex-col bg-surface p-5 shadow-overlay'
        : 'rounded-card border border-line bg-surface p-3'
    "
    data-testid="mermaid-diagram"
  >
    <div v-if="!compact && hasCode" class="mb-2 flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
      <span>Mermaid 架构视图（离线严格模式 · securityLevel: strict）</span>
      <div class="flex items-center gap-1">
        <button type="button" class="btn btn-ghost btn-sm" title="缩小" aria-label="缩小架构图" @click="zoomOut">
          <ZoomOut class="h-3.5 w-3.5" />
        </button>
        <span class="tabular-mono px-1">{{ Math.round(scale * 100) }}%</span>
        <button type="button" class="btn btn-ghost btn-sm" title="放大" aria-label="放大架构图" @click="zoomIn">
          <ZoomIn class="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          title="重置缩放"
          aria-label="重置架构图缩放"
          @click="resetZoom"
        >
          <RotateCcw class="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          data-testid="mermaid-fullscreen-btn"
          class="btn btn-ghost btn-sm"
          :title="fullscreen ? '退出全屏' : '全屏查看'"
          :aria-label="fullscreen ? '退出全屏查看架构图' : '全屏查看架构图'"
          @click="toggleFullscreen"
        >
          <Minimize2 v-if="fullscreen" class="h-3.5 w-3.5" />
          <Maximize2 v-else class="h-3.5 w-3.5" />
        </button>
      </div>
    </div>

    <div v-if="!hasCode" class="py-8 text-center text-xs text-ink-subtle">暂未配置 Mermaid 架构图定义。</div>
    <div v-else-if="loading && !rendered" class="py-8 text-center text-xs text-ink-muted">
      正在渲染 Mermaid 拓扑图...
    </div>
    <div
      v-if="renderError"
      role="alert"
      class="space-y-2 rounded-control border border-status-warning/40 bg-amber-500/10 p-3 text-xs text-status-warning"
    >
      <div class="font-semibold">架构图渲染提示：{{ renderError }}</div>
      <pre class="code-block max-h-40 overflow-auto text-[11px] text-ink">{{ code }}</pre>
    </div>

    <div class="flex flex-1 justify-center overflow-auto">
      <div ref="containerRef" class="origin-top transition-transform" :style="{ transform: `scale(${scale})` }"></div>
    </div>
  </div>
</template>
