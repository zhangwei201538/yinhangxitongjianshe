<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { listMajorIncidents, type ActionItemRecord, type MajorIncidentReportItem } from '@/api/itsm'

const loading = ref(false)
const source = ref<'live' | 'mock_fallback'>('live')
const statusNote = ref('')
const incidents = ref<MajorIncidentReportItem[]>([])

const REGULATORY_LABEL: Record<string, { label: string; tone: string }> = {
  submitted: { label: '已上报监管', tone: 'is-ok' },
  pending: { label: '待报送', tone: 'is-bad' },
  not_required: { label: '无需报送', tone: 'is-neutral' },
  unconfigured: { label: '未接入', tone: 'is-warn' },
}

const ACTION_STATUS_LABEL: Record<ActionItemRecord['status'], string> = {
  open: '待启动',
  in_progress: '整改中',
  done: '已闭环',
}

function doneCount(items: ActionItemRecord[]): number {
  return items.filter((a) => a.status === 'done').length
}

const hasActiveMajor = computed(() => incidents.value.some((i) => i.severity === 'P1'))

async function loadIncidents() {
  loading.value = true
  try {
    const res = await listMajorIncidents()
    incidents.value = res.items
    source.value = res.source
    statusNote.value = res.message || ''
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void loadIncidents()
})
</script>

<template>
  <section class="mi-card" data-testid="major-incident-card">
    <div class="bank-card-head">
      <div>
        <h2>重大故障（P1）快报与 RCA 整改追踪</h2>
        <span class="bank-card-meta">监管报送倒计时、根因分析（RCA）摘要与 Action Item 闭环进度</span>
      </div>
      <span class="bank-badge" :class="hasActiveMajor ? 'is-bad' : 'is-neutral'">
        {{ loading ? '加载中' : `共 ${incidents.length} 起` }}
      </span>
    </div>

    <div v-if="source === 'mock_fallback'" class="mi-banner" role="status" data-testid="mi-fallback-banner">
      {{ statusNote || '未接入：/api/v1/itsm/incidents 不可用，展示契约示例。' }}
    </div>

    <div v-if="incidents.length === 0 && !loading" class="bank-empty">当前暂无重大故障报告。</div>

    <article v-for="inc in incidents" :key="inc.id" class="mi-item">
      <div class="mi-top">
        <div class="mi-title-wrap">
          <span class="bank-badge is-bad">{{ inc.severity }}</span>
          <strong class="bank-mono">{{ inc.incident_code }}</strong>
          <span class="mi-title">{{ inc.title }}</span>
        </div>
        <span class="bank-badge" :class="REGULATORY_LABEL[inc.regulatory_report_status]?.tone || 'is-warn'">
          {{ REGULATORY_LABEL[inc.regulatory_report_status]?.label || '待校验' }}
        </span>
      </div>

      <dl class="bank-kv-grid bank-mt-8">
        <div class="bank-kv">
          <span>指挥长</span>
          <b>{{ inc.commander || '—' }}</b>
        </div>
        <div class="bank-kv">
          <span>受影响系统</span>
          <b>{{ inc.affected_systems.join(' / ') || '—' }}</b>
        </div>
        <div class="bank-kv">
          <span>发生时间</span>
          <b class="bank-mono">{{ inc.started_at }}</b>
        </div>
        <div class="bank-kv">
          <span>报送时限</span>
          <b class="bank-mono">{{ inc.regulatory_deadline || '未设定' }}</b>
        </div>
      </dl>

      <div class="mi-rca bank-mt-10">
        <strong>根因分析（RCA）：</strong>
        <span>{{ inc.rca_summary || '待补充' }}</span>
      </div>

      <div class="mi-actions-wrap bank-mt-10">
        <div class="mi-actions-head">
          <span>整改项（Action Items）</span>
          <span class="bank-mono">已闭环 {{ doneCount(inc.action_items) }} / {{ inc.action_items.length }}</span>
        </div>
        <progress
          class="mi-progress"
          :value="doneCount(inc.action_items)"
          :max="Math.max(1, inc.action_items.length)"
        />
        <ul class="mi-action-list">
          <li v-for="act in inc.action_items" :key="act.id" class="mi-action-row">
            <span class="bank-mono">{{ act.id }}</span>
            <span class="mi-action-title">{{ act.title }}</span>
            <span class="bank-muted">{{ act.owner }} · {{ act.due_date }}</span>
            <span
              class="bank-badge"
              :class="act.status === 'done' ? 'is-ok' : act.status === 'in_progress' ? 'is-warn' : 'is-neutral'"
            >
              {{ ACTION_STATUS_LABEL[act.status] }}
            </span>
          </li>
        </ul>
      </div>
    </article>
  </section>
</template>

<style scoped>
.mi-card {
  border: 1px solid #d1d5db;
  border-top: 3px solid #b91c1c;
  background: #ffffff;
}

.mi-banner {
  padding: 8px 14px;
  background: #fffbeb;
  border-bottom: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.mi-item {
  padding: 14px;
  border-bottom: 1px solid #e5e7eb;
}

.mi-item:last-child {
  border-bottom: 0;
}

.mi-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.mi-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mi-title {
  font-size: 14px;
  font-weight: 700;
  color: #111111;
}

.mi-rca {
  padding: 8px 10px;
  background: #f9fafb;
  border-left: 3px solid #111111;
  font-size: 12px;
}

.mi-actions-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 700;
  margin-bottom: 4px;
}

.mi-progress {
  width: 100%;
  height: 8px;
  accent-color: #1f6b2e;
}

.mi-action-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: grid;
  gap: 6px;
}

.mi-action-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  padding: 6px 8px;
  border: 1px solid #e5e7eb;
}

.mi-action-title {
  flex: 1 1 200px;
  font-weight: 600;
}
</style>
