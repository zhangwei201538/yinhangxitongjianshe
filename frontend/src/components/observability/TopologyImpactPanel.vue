<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import ChartPanel from '@/components/ChartPanel.vue'
import { fetchTopologyImpact, type TopologyImpactLink, type TopologyImpactNode } from '@/api/topology'
import { escapeHtml } from '@/utils/escapeHtml'
import type { EChartsOption } from 'echarts'

const CATEGORY_ORDER = ['application', 'middleware', 'host', 'cluster'] as const
const CATEGORY_LABELS: Record<string, string> = {
  application: '业务应用',
  middleware: '中间件',
  host: '主机',
  cluster: '集群',
}

function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category
}

const loading = ref(false)
const notice = ref('')
const nodes = ref<TopologyImpactNode[]>([])
const links = ref<TopologyImpactLink[]>([])
const focusNodeId = ref('')
const impactedIds = ref<string[]>([])
const impactedLines = ref<string[]>([])

const activeCategories = computed(() => {
  const seen = new Set<string>(CATEGORY_ORDER)
  for (const node of nodes.value) {
    if (node.category) seen.add(node.category)
  }
  return Array.from(seen)
})

const categoryIndexMap = computed(() => {
  const map: Record<string, number> = {}
  activeCategories.value.forEach((cat, idx) => {
    map[cat] = idx
  })
  return map
})

async function loadTopology(nodeId = ''): Promise<void> {
  loading.value = true
  try {
    const res = await fetchTopologyImpact(nodeId)
    nodes.value = res.nodes
    links.value = res.links
    impactedIds.value = res.impacted_node_ids ?? []
    impactedLines.value = res.impacted_business_lines ?? []
    notice.value = res.source === 'unavailable' ? res.message || '未配置 / 待采集' : ''
  } finally {
    loading.value = false
  }
}

const chartOption = computed<EChartsOption>(() => {
  const impactedSet = new Set(impactedIds.value)
  const legendNames = activeCategories.value.map(categoryLabel)
  const indexMap = categoryIndexMap.value
  return {
    tooltip: {
      trigger: 'item',
      formatter: (params: unknown) => {
        const p = params as {
          dataType?: string
          name?: unknown
          data?: { name?: unknown; source?: unknown; target?: unknown; categoryLabel?: unknown }
        }
        if (p.dataType === 'edge' && p.data) {
          return `${escapeHtml(p.data.source)} → ${escapeHtml(p.data.target)}`
        }
        const label = p.data?.name ?? p.name ?? ''
        const cat = p.data?.categoryLabel ? `（${escapeHtml(p.data.categoryLabel)}）` : ''
        return `<b>${escapeHtml(label)}</b>${cat}`
      },
    },
    legend: [{ data: legendNames }],
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        label: { show: true, position: 'right', fontSize: 11 },
        categories: legendNames.map((name) => ({ name })),
        force: { repulsion: 260, edgeLength: 90 },
        data: nodes.value.map((n) => ({
          id: n.id,
          name: n.name,
          category: indexMap[n.category] ?? 0,
          categoryLabel: categoryLabel(n.category),
          symbolSize: impactedSet.has(n.id) || n.id === focusNodeId.value ? 34 : 24,
          itemStyle: impactedSet.has(n.id) ? { borderColor: '#b91c1c', borderWidth: 3 } : undefined,
        })),
        links: links.value.map((link) => ({
          source: link.source,
          target: link.target,
        })),
      },
    ],
  }
})

function onFocusChange(): void {
  void loadTopology(focusNodeId.value)
}

onMounted(() => {
  void loadTopology()
})
</script>

<template>
  <section class="topo-wrap" aria-label="业务-应用-主机依赖拓扑影响面" data-testid="topology-impact-panel">
    <div class="topo-head">
      <div>
        <h2>业务-应用-主机依赖拓扑与影响面分析</h2>
        <p class="topo-sub">业务应用 → 中间件 → 主机 → 集群；选中告警节点后自动高亮上游受影响业务线。</p>
      </div>
      <div class="topo-controls">
        <select v-model="focusNodeId" class="topo-select" aria-label="选择告警影响分析节点" @change="onFocusChange">
          <option value="">全部节点</option>
          <option v-for="n in nodes" :key="n.id" :value="n.id">{{ n.name }}（{{ categoryLabel(n.category) }}）</option>
        </select>
        <button type="button" class="bank-btn" :disabled="loading" @click="loadTopology(focusNodeId)">刷新</button>
      </div>
    </div>

    <div v-if="notice" class="topo-notice">{{ notice }}</div>
    <div v-else-if="nodes.length === 0" class="topo-empty">暂无 CMDB 依赖数据。</div>
    <template v-else>
      <div v-if="impactedLines.length" class="topo-impact-banner">
        受影响上游业务线：<strong>{{ impactedLines.join('、') }}</strong>
      </div>
      <div class="topo-chart-box">
        <ChartPanel :option="chartOption" height-class="h-96" />
      </div>
    </template>
  </section>
</template>

<style scoped>
.topo-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.topo-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.topo-head h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.topo-sub {
  margin: 2px 0 0;
  font-size: 12px;
  color: #4b5563;
}

.topo-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.topo-select {
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 5px 8px;
  font-size: 12px;
}

.topo-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}

.topo-impact-banner {
  background: #fef2f2;
  border: 1px solid #dc4446;
  color: #991b1b;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}

.topo-empty {
  color: #6b7280;
  font-size: 12px;
  padding: 20px 0;
}

.topo-chart-box {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 10px;
}
</style>
