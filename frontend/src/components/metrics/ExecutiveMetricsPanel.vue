<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import type { EChartsOption } from 'echarts'
import { fetchExecutiveMetrics, type ExecutiveMetricsResponse } from '@/api/metrics'
import ChartPanel from '@/components/ChartPanel.vue'

const loading = ref(false)
const data = ref<ExecutiveMetricsResponse | null>(null)

const doraCards = computed(() => {
  const d = data.value?.dora
  return [
    {
      key: 'freq',
      label: '部署频率（Deployment Frequency）',
      value:
        d?.deploy_frequency_per_week === null || d?.deploy_frequency_per_week === undefined
          ? '未采集'
          : `${d.deploy_frequency_per_week} 次/周`,
      hint: '衡量发布吞吐效率',
    },
    {
      key: 'lead',
      label: '变更前置时间（Lead Time）',
      value: d?.lead_time_hours === null || d?.lead_time_hours === undefined ? '未采集' : `${d.lead_time_hours} 小时`,
      hint: '提交到生产就绪耗时',
    },
    {
      key: 'cfr',
      label: '变更失败率（Change Failure Rate）',
      value:
        d?.change_failure_rate_pct === null || d?.change_failure_rate_pct === undefined
          ? '未采集'
          : `${d.change_failure_rate_pct}%`,
      hint: '回滚或引发故障的变更占比',
    },
    {
      key: 'mttr',
      label: '平均恢复时间（MTTR）',
      value: d?.mttr_minutes === null || d?.mttr_minutes === undefined ? '未采集' : `${d.mttr_minutes} 分钟`,
      hint: 'P1/P2 故障恢复中位数',
    },
  ]
})

const hasTrend = computed(() => (data.value?.dora.trend?.length ?? 0) > 0)

const trendOption = computed<EChartsOption>(() => {
  const trend = data.value?.dora.trend || []
  return {
    animation: false,
    tooltip: { trigger: 'axis' },
    legend: { top: 0, data: ['部署次数', '变更失败率(%)', 'MTTR(分钟)'] },
    grid: { left: 44, right: 44, top: 38, bottom: 26 },
    xAxis: { type: 'category', data: trend.map((p) => p.period) },
    yAxis: [
      { type: 'value', name: '次数 / 分钟' },
      { type: 'value', name: '%', max: 100 },
    ],
    series: [
      {
        name: '部署次数',
        type: 'bar',
        data: trend.map((p) => p.deploy_frequency ?? 0),
        itemStyle: { color: '#16528e' },
      },
      {
        name: '变更失败率(%)',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        data: trend.map((p) => p.change_failure_rate ?? 0),
        itemStyle: { color: '#dc4446' },
      },
      {
        name: 'MTTR(分钟)',
        type: 'line',
        smooth: true,
        data: trend.map((p) => p.mttr_minutes ?? 0),
        itemStyle: { color: '#b45309' },
      },
    ],
  }
})

function auditLabel(ok: boolean | null | undefined): { text: string; tone: string } {
  if (ok === true) return { text: '完整', tone: 'is-ok' }
  if (ok === false) return { text: '发现断点', tone: 'is-bad' }
  return { text: '待校验', tone: 'is-warn' }
}

async function loadMetrics() {
  loading.value = true
  try {
    data.value = await fetchExecutiveMetrics()
  } finally {
    loading.value = false
  }
}

onMounted(() => void loadMetrics())
</script>

<template>
  <section class="exec-root" data-testid="executive-metrics-panel">
    <div class="bank-card-head exec-head">
      <div>
        <h2>管理层度量与合规健康度大盘</h2>
        <span class="bank-card-meta">DORA 四大研发效能指标、A/B/C 系统分级 SLA 与错误预算、银行合规健康基线</span>
      </div>
      <button type="button" class="bank-btn is-sm" :disabled="loading" @click="loadMetrics">刷新度量</button>
    </div>

    <div v-if="data && data.source !== 'live'" class="exec-notice" role="status" data-testid="exec-unconfigured-notice">
      {{ data.message || '部分度量接口尚未接入，缺失字段严格展示“未采集 / 待校验”。' }}
    </div>

    <div class="exec-dora-grid">
      <article v-for="card in doraCards" :key="card.key" class="exec-kpi-card">
        <span class="exec-kpi-label">{{ card.label }}</span>
        <strong class="exec-kpi-value">{{ card.value }}</strong>
        <span class="bank-muted bank-text-xs">{{ card.hint }}</span>
      </article>
    </div>

    <div class="exec-panel">
      <h3>DORA 效能趋势</h3>
      <ChartPanel
        :option="trendOption"
        height-class="h-64"
        :loading="loading"
        :empty="!hasTrend"
        empty-text="未采集：后端尚未返回 DORA 历史趋势序列"
      />
    </div>

    <div class="exec-two-col">
      <div class="exec-panel">
        <h3>系统分级 SLA 与错误预算消耗</h3>
        <div class="exec-sla-list">
          <div v-for="item in data?.tier_sla || []" :key="item.tier" class="exec-sla-row">
            <div class="bank-card-row">
              <strong>{{ item.label }}</strong>
              <span class="bank-mono">
                目标 {{ item.target_sla_pct }}% · 实际
                {{ item.actual_sla_pct === null ? '未采集' : `${item.actual_sla_pct}%` }}
              </span>
            </div>
            <div class="exec-sla-bar-row">
              <span class="bank-text-xs bank-muted">错误预算消耗</span>
              <progress class="exec-progress" :value="item.error_budget_used_pct ?? 0" max="100" />
              <span class="bank-mono bank-text-xs">
                {{ item.error_budget_used_pct === null ? '未采集' : `${item.error_budget_used_pct}%` }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="exec-panel">
        <h3>银行合规健康度基线</h3>
        <div class="exec-compliance-grid">
          <div class="exec-comp-item">
            <span>未确认 SSH 指纹主机</span>
            <strong>
              {{
                data?.compliance.unconfirmed_ssh_hosts === null || data?.compliance.unconfirmed_ssh_hosts === undefined
                  ? '未采集'
                  : `${data.compliance.unconfirmed_ssh_hosts} 台`
              }}
            </strong>
          </div>
          <div class="exec-comp-item">
            <span>超期未改密账号</span>
            <strong>
              {{
                data?.compliance.overdue_password_users === null ||
                data?.compliance.overdue_password_users === undefined
                  ? '未采集'
                  : `${data.compliance.overdue_password_users} 个`
              }}
            </strong>
          </div>
          <div class="exec-comp-item">
            <span>封网期状态</span>
            <span
              class="bank-badge"
              :class="
                data?.compliance.freeze_window_active === true
                  ? 'is-bad'
                  : data?.compliance.freeze_window_active === false
                    ? 'is-ok'
                    : 'is-warn'
              "
            >
              {{
                data?.compliance.freeze_window_active === true
                  ? `封网中（${data.compliance.freeze_window_name || '生效'}）`
                  : data?.compliance.freeze_window_active === false
                    ? '正常开放'
                    : '未接入'
              }}
            </span>
          </div>
          <div class="exec-comp-item">
            <span>AAM 审计哈希链</span>
            <span class="bank-badge" :class="auditLabel(data?.compliance.aam_audit_chain_ok).tone">
              {{ auditLabel(data?.compliance.aam_audit_chain_ok).text }}
            </span>
          </div>
          <div class="exec-comp-item">
            <span>业务审计哈希链</span>
            <span class="bank-badge" :class="auditLabel(data?.compliance.business_audit_chain_ok).tone">
              {{ auditLabel(data?.compliance.business_audit_chain_ok).text }}
            </span>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.exec-root {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.exec-head {
  border: 1px solid #d1d5db;
  background: #ffffff;
}

.exec-notice {
  padding: 8px 14px;
  border: 1px solid #f59e0b;
  background: #fffbeb;
  color: #92400e;
  font-size: 12px;
}

.exec-dora-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.exec-kpi-card {
  border: 1px solid #d1d5db;
  border-top: 3px solid #111111;
  background: #ffffff;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.exec-kpi-label {
  font-size: 11px;
  color: #4b5563;
  font-weight: 600;
}

.exec-kpi-value {
  font-size: 20px;
  font-weight: 800;
  color: #111111;
}

.exec-panel {
  border: 1px solid #d1d5db;
  background: #ffffff;
  padding: 14px;
}

.exec-panel h3 {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 700;
}

.exec-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.exec-sla-list {
  display: grid;
  gap: 12px;
}

.exec-sla-row {
  padding: 8px 10px;
  border: 1px solid #e5e7eb;
  background: #fafafa;
}

.exec-sla-bar-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.exec-progress {
  flex: 1;
  height: 8px;
  accent-color: #dc4446;
}

.exec-compliance-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.exec-comp-item {
  border: 1px solid #e5e7eb;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

@media (max-width: 1024px) {
  .exec-dora-grid,
  .exec-two-col {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .exec-dora-grid,
  .exec-two-col,
  .exec-compliance-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
