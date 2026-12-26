<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import ChartPanel from '@/components/ChartPanel.vue'
import { fetchFinOpsOverview, type FinOpsOverviewResponse } from '@/api/finops'
import type { EChartsOption } from 'echarts'

const loading = ref(false)
const data = ref<FinOpsOverviewResponse>({
  capacity_points: [],
  scaling_suggestions: [],
  idle_assets: [],
  cost_allocation: [],
  cost_by_application: [],
  currency: 'CNY',
  cost_pricing_complete: false,
  sections: {
    forecast: { status: 'unavailable' },
    zombies: { status: 'unavailable' },
    cost: { status: 'unavailable' },
  },
  source: 'unavailable',
})

async function loadData(): Promise<void> {
  loading.value = true
  try {
    data.value = await fetchFinOpsOverview()
  } finally {
    loading.value = false
  }
}

const forecastHasError = computed(
  () =>
    data.value.sections.forecast.status === 'unavailable' || data.value.sections.forecast.status === 'mapping_error',
)
const zombieHasError = computed(
  () => data.value.sections.zombies.status === 'unavailable' || data.value.sections.zombies.status === 'mapping_error',
)
const costHasError = computed(
  () => data.value.sections.cost.status === 'unavailable' || data.value.sections.cost.status === 'mapping_error',
)

const forecastOption = computed<EChartsOption>(() => ({
  tooltip: { trigger: 'axis' },
  legend: { data: ['当前 CPU', '当前内存', '预测峰值'] },
  xAxis: { type: 'category', data: data.value.capacity_points.map((p) => p.hostname) },
  yAxis: { type: 'value', max: 100, axisLabel: { formatter: '{value}%' } },
  series: [
    { name: '当前 CPU', type: 'bar', data: data.value.capacity_points.map((p) => p.cpu_pct) },
    { name: '当前内存', type: 'bar', data: data.value.capacity_points.map((p) => p.mem_pct) },
    {
      name: '预测峰值',
      type: 'line',
      smooth: true,
      lineStyle: { type: 'dashed' },
      data: data.value.capacity_points.map((p) => p.forecast_pct),
    },
  ],
}))

function formatCost(amount: number | null, currency: string): string {
  if (typeof amount !== 'number' || !Number.isFinite(amount)) return '未配置单价 / 未估算'
  const symbol = currency === 'CNY' ? '¥' : `${currency} `
  return `${symbol}${amount.toLocaleString()}`
}

function formatApps(apps: Array<{ code: string; name: string }>): string {
  if (apps.length === 0) return '未绑定应用'
  return apps.map((app) => (app.name && app.code ? `${app.name} (${app.code})` : app.name || app.code)).join('、')
}

onMounted(() => {
  void loadData()
})
</script>

<template>
  <section class="finops-wrap" aria-label="FinOps 容量与成本看板" data-testid="finops-dashboard-panel">
    <div class="finops-head">
      <div>
        <h2>FinOps 容量预测与成本分摊看板</h2>
        <p class="finops-sub">资源水位预测、高水位预警建议、闲置疑似僵尸资产与部门/应用成本分摊（只读分析）。</p>
      </div>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadData">刷新</button>
    </div>

    <div v-if="data.source === 'unavailable'" class="finops-notice" role="status">
      {{ data.message || '未配置 / 待采集：后端 FinOps 接口尚未接入。' }}
    </div>

    <template v-else>
      <div class="finops-panel">
        <h3>资源水位与预测峰值</h3>
        <div v-if="forecastHasError" class="finops-error" role="alert" data-testid="finops-forecast-error">
          {{ data.sections.forecast.message || '容量预测数据加载或结构映射异常' }}
        </div>
        <div
          v-else-if="data.sections.forecast.status === 'insufficient_data' && data.capacity_points.length === 0"
          class="finops-empty"
        >
          {{ data.sections.forecast.message || '历史样本不足，暂无法生成预测' }}
        </div>
        <div v-else-if="data.capacity_points.length === 0" class="finops-empty">待采集：暂无资产容量预测记录</div>
        <template v-else>
          <ChartPanel :option="forecastOption" height="260px" />
          <ul class="finops-list finops-mt-8" data-testid="finops-capacity-list">
            <li v-for="pt in data.capacity_points" :key="pt.asset_id">
              <strong class="mono">{{ pt.hostname }}</strong>
              <span>（#{{ pt.asset_id }}）</span>
              · CPU {{ pt.cpu_pct ?? '—' }}% → {{ pt.cpu_projected_pct ?? '—' }}% · 内存 {{ pt.mem_pct ?? '—' }}% →
              {{ pt.mem_projected_pct ?? '—' }}% · 预测峰值 {{ pt.forecast_pct ?? '—' }}%
              <span v-if="pt.applications.length > 0" class="finops-muted">
                · 应用：{{ formatApps(pt.applications) }}
              </span>
            </li>
          </ul>
        </template>
      </div>

      <div class="finops-grid">
        <div class="finops-panel">
          <h3>高水位预警与扩容建议</h3>
          <div v-if="forecastHasError" class="finops-error" role="alert">
            {{ data.sections.forecast.message || '容量预测接口异常，无法判定高水位预警' }}
          </div>
          <div v-else-if="data.scaling_suggestions.length === 0" class="finops-empty">暂无高水位预警</div>
          <ul v-else class="finops-list" data-testid="finops-alert-list">
            <li v-for="sg in data.scaling_suggestions" :key="sg.id">
              <span class="bank-badge" :class="sg.alert_level === 'critical' ? 'is-bad' : 'is-warn'">
                {{ sg.alert_level }}
              </span>
              <strong class="mono">{{ sg.hostname }}</strong>
              <span>[{{ sg.resource }}]</span>：{{ sg.reason || `预测峰值 ${sg.projected_peak_pct ?? '—'}%` }}
            </li>
          </ul>
        </div>

        <div class="finops-panel">
          <h3>疑似闲置僵尸资产</h3>
          <div v-if="zombieHasError" class="finops-error" role="alert" data-testid="finops-zombie-error">
            {{ data.sections.zombies.message || '僵尸资产数据加载或结构映射异常' }}
          </div>
          <div
            v-else-if="data.sections.zombies.status === 'insufficient_data' && data.idle_assets.length === 0"
            class="finops-empty"
          >
            {{ data.sections.zombies.message || '观测样本不足，暂无法判定' }}
          </div>
          <div v-else-if="data.idle_assets.length === 0" class="finops-empty">当前窗口未检出低负载闲置资产</div>
          <ul v-else class="finops-list" data-testid="finops-zombie-list">
            <li v-for="a in data.idle_assets" :key="a.asset_id">
              <div>
                <strong class="mono">{{ a.hostname }}</strong>
                <span>（资产 #{{ a.asset_id }}）</span> · 平均 CPU {{ a.avg_cpu_pct ?? '—' }}%（峰值
                {{ a.max_cpu_pct ?? '—' }}%）· 内存 {{ a.avg_memory_pct ?? '—' }}%
              </div>
              <div class="finops-muted">绑定应用：{{ formatApps(a.applications) }}</div>
              <div v-if="a.matched_rule" class="finops-muted">命中规则：{{ a.matched_rule }}</div>
            </li>
          </ul>
        </div>

        <div class="finops-panel">
          <h3>业务条线与部门成本分摊</h3>
          <div v-if="costHasError" class="finops-error" role="alert" data-testid="finops-cost-error">
            {{ data.sections.cost.message || '成本分摊数据加载或结构映射异常' }}
          </div>
          <template v-else>
            <div v-if="data.sections.cost.status === 'insufficient_data'" class="finops-notice finops-mb-8">
              {{ data.sections.cost.message }}
            </div>
            <div v-if="data.cost_allocation.length === 0" class="finops-empty">待采集：暂无部门成本分摊明细</div>
            <ul v-else class="finops-list" data-testid="finops-dept-cost-list">
              <li v-for="c in data.cost_allocation" :key="c.business_line">
                <strong>{{ c.business_line }}</strong>（{{ c.application_count }} 应用 / {{ c.asset_count }} 资产）：
                {{ formatCost(c.monthly_cost, data.currency) }}
                <span v-if="typeof c.share_pct === 'number'">（{{ c.share_pct.toFixed(1) }}%）</span>
                <div class="finops-muted">
                  资源：{{ c.allocated_resources.cpu_cores }}C / {{ c.allocated_resources.memory_gb }}GB /
                  {{ c.allocated_resources.disk_gb }}GB
                </div>
              </li>
            </ul>

            <template v-if="data.cost_by_application.length > 0">
              <h4 class="finops-subhead">按应用分摊</h4>
              <ul class="finops-list" data-testid="finops-app-cost-list">
                <li v-for="app in data.cost_by_application" :key="app.application_id || app.code">
                  <strong>{{ app.name }}</strong>
                  <span class="mono"> ({{ app.code }})</span> · {{ app.department }} ·
                  {{ formatCost(app.monthly_cost, data.currency) }}
                </li>
              </ul>
            </template>
          </template>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.finops-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 100%;
  overflow-x: hidden;
}

.finops-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.finops-head h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.finops-sub {
  margin: 2px 0 0;
  font-size: 12px;
  color: #4b5563;
}

.finops-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
  gap: 12px;
}

.finops-panel {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 12px;
  min-width: 0;
  overflow-x: auto;
}

.finops-panel h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 800;
}

.finops-subhead {
  margin: 10px 0 6px;
  font-size: 12px;
  font-weight: 700;
  color: #374151;
}

.finops-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.finops-muted {
  color: #4b5563;
  font-size: 11px;
}

.finops-mt-8 {
  margin-top: 8px;
}

.finops-mb-8 {
  margin-bottom: 8px;
}

.finops-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}

.finops-error {
  background: #fef2f2;
  border: 1px solid #dc4446;
  color: #991b1b;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}

.finops-empty {
  color: #6b7280;
  font-size: 12px;
  padding: 8px 0;
}
</style>
