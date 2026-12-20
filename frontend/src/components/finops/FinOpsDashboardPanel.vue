<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import ChartPanel from '@/components/ChartPanel.vue'
import { fetchFinOpsOverview, type FinOpsOverviewResponse } from '@/api/round3Subsystems'
import type { EChartsOption } from 'echarts'

const loading = ref(false)
const data = ref<FinOpsOverviewResponse>({
  capacity_points: [],
  scaling_suggestions: [],
  idle_assets: [],
  cost_allocation: [],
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

const forecastOption = computed<EChartsOption>(() => ({
  tooltip: { trigger: 'axis' },
  legend: { data: ['CPU 水位', '内存水位', '预测曲线'] },
  xAxis: { type: 'category', data: data.value.capacity_points.map((p) => p.date) },
  yAxis: { type: 'value', max: 100, axisLabel: { formatter: '{value}%' } },
  series: [
    { name: 'CPU 水位', type: 'line', smooth: true, data: data.value.capacity_points.map((p) => p.cpu_pct) },
    { name: '内存水位', type: 'line', smooth: true, data: data.value.capacity_points.map((p) => p.mem_pct) },
    {
      name: '预测曲线',
      type: 'line',
      smooth: true,
      lineStyle: { type: 'dashed' },
      data: data.value.capacity_points.map((p) => p.forecast_pct),
    },
  ],
}))

onMounted(() => {
  void loadData()
})
</script>

<template>
  <section class="finops-wrap" aria-label="FinOps 容量与成本看板" data-testid="finops-dashboard-panel">
    <div class="finops-head">
      <div>
        <h2>FinOps 容量预测与成本分摊看板</h2>
        <p class="finops-sub">资源水位预测、月末/年末高峰扩容建议、闲置僵尸资产与业务条线成本分摊。</p>
      </div>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadData">刷新</button>
    </div>

    <div v-if="data.source === 'unavailable'" class="finops-notice">
      {{ data.message || '未配置 / 待采集：后端 FinOps 接口尚未接入。' }}
    </div>

    <template v-else>
      <div class="finops-panel">
        <h3>资源水位预测曲线</h3>
        <div v-if="data.capacity_points.length === 0" class="finops-empty">待采集：暂无容量时序样本</div>
        <ChartPanel v-else :option="forecastOption" height="280px" />
      </div>

      <div class="finops-grid">
        <div class="finops-panel">
          <h3>高峰扩容建议</h3>
          <div v-if="data.scaling_suggestions.length === 0" class="finops-empty">暂无扩容建议</div>
          <ul v-else class="finops-list">
            <li v-for="sg in data.scaling_suggestions" :key="sg.id">
              <strong>{{ sg.target }}</strong>（{{ sg.period }}）：{{ sg.recommendation }}
            </li>
          </ul>
        </div>

        <div class="finops-panel">
          <h3>闲置僵尸资产</h3>
          <div v-if="data.idle_assets.length === 0" class="finops-empty">未检出闲置资产</div>
          <ul v-else class="finops-list">
            <li v-for="a in data.idle_assets" :key="a.id">
              <span class="mono">{{ a.hostname }}</span> · CPU {{ a.avg_cpu_pct ?? '待采集' }}% · {{ a.owner }}
            </li>
          </ul>
        </div>

        <div class="finops-panel">
          <h3>业务条线成本分摊</h3>
          <div v-if="data.cost_allocation.length === 0" class="finops-empty">待采集：暂无成本分摊明细</div>
          <ul v-else class="finops-list">
            <li v-for="c in data.cost_allocation" :key="c.business_line">
              <strong>{{ c.business_line }}</strong>：
              {{ typeof c.monthly_cost === 'number' ? `¥${c.monthly_cost.toLocaleString()}` : '待采集' }}
              （{{ typeof c.share_pct === 'number' ? `${c.share_pct.toFixed(1)}%` : '—' }}）
            </li>
          </ul>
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

.finops-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.finops-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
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
