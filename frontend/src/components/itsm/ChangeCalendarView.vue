<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchChangeCalendar, type ChangeCalendarResponse } from '@/api/itsm'
import { fmtTime } from '@/utils/time'

const loading = ref(false)
const appFilter = ref('')
const fromDate = ref('')
const toDate = ref('')
const calendar = ref<ChangeCalendarResponse>({
  freeze_windows: [],
  changes: [],
  capacity_conflicts: [],
  source: 'live',
})

async function loadCalendar(): Promise<void> {
  loading.value = true
  try {
    calendar.value = await fetchChangeCalendar({
      application: appFilter.value.trim() || undefined,
      from: fromDate.value || undefined,
      to: toDate.value || undefined,
    })
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void loadCalendar()
})
</script>

<template>
  <section class="cal-wrap" data-testid="itsm-calendar-view" aria-label="变更日历">
    <div class="cal-filters">
      <label class="cal-field">
        <span>应用</span>
        <input v-model.trim="appFilter" class="bank-input" placeholder="如 CBS" data-testid="cal-filter-app" />
      </label>
      <label class="cal-field">
        <span>开始日期</span>
        <input v-model="fromDate" type="date" class="bank-input" data-testid="cal-filter-from" />
      </label>
      <label class="cal-field">
        <span>结束日期</span>
        <input v-model="toDate" type="date" class="bank-input" data-testid="cal-filter-to" />
      </label>
      <button type="button" class="bank-btn is-sm" data-testid="cal-refresh-btn" @click="loadCalendar">查询</button>
    </div>

    <div
      v-if="calendar.source === 'unavailable'"
      class="cal-banner is-warn"
      role="status"
      data-testid="cal-unavailable"
    >
      {{ calendar.message || '未接入：/api/v1/itsm/calendar 暂不可用。' }}
    </div>

    <div v-else-if="loading" class="bank-empty">正在加载变更日历…</div>

    <div v-else class="cal-grid">
      <article class="cal-card is-freeze" data-testid="cal-freeze-list">
        <h3>冻结窗口（{{ calendar.freeze_windows.length }}）</h3>
        <div v-if="calendar.freeze_windows.length === 0" class="bank-muted">暂无冻结窗口。</div>
        <ul v-else class="cal-list">
          <li v-for="(fw, idx) in calendar.freeze_windows" :key="fw.id ?? idx" class="cal-item is-freeze-item">
            <strong>{{ fw.title || fw.name || '冻结窗口' }}</strong>
            <span class="bank-mono">{{ fw.application || '全局' }}</span>
            <div class="cal-meta">
              {{ fmtTime(fw.start || fw.starts_at || null) }} ~ {{ fmtTime(fw.end || fw.ends_at || null) }}
            </div>
            <div v-if="fw.reason" class="bank-muted">{{ fw.reason }}</div>
          </li>
        </ul>
      </article>

      <article class="cal-card is-conflict" data-testid="cal-conflict-list">
        <h3>容量冲突（{{ calendar.capacity_conflicts.length }}）</h3>
        <div v-if="calendar.capacity_conflicts.length === 0" class="bank-muted">暂无容量冲突。</div>
        <ul v-else class="cal-list">
          <li v-for="(cf, idx) in calendar.capacity_conflicts" :key="idx" class="cal-item is-conflict-item">
            <strong>{{ cf.application || '未标注应用' }}</strong>
            <span v-if="cf.window" class="bank-mono">{{ cf.window }}</span>
            <div class="cal-meta">{{ cf.detail || cf.reason || '检测到计划窗口冲突' }}</div>
          </li>
        </ul>
      </article>

      <article class="cal-card is-change" data-testid="cal-change-list">
        <h3>计划变更单（{{ calendar.changes.length }}）</h3>
        <div v-if="calendar.changes.length === 0" class="bank-muted">当前区间暂无计划变更单。</div>
        <ul v-else class="cal-list">
          <li v-for="ch in calendar.changes" :key="ch.id" class="cal-item is-change-item">
            <strong class="bank-mono">{{ ch.cr_number }}</strong>
            <span>{{ ch.title }}</span>
            <div class="cal-meta">
              {{ ch.app_code || '—' }} · {{ fmtTime(ch.planned_window_start || null) }} ~
              {{ fmtTime(ch.planned_window_end || null) }}
            </div>
          </li>
        </ul>
      </article>
    </div>
  </section>
</template>

<style scoped>
.cal-wrap {
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.cal-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
}

.cal-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.cal-banner.is-warn {
  padding: 8px 12px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.cal-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.cal-card {
  border: 1px solid #d1d5db;
  padding: 12px;
  background: #ffffff;
}

.cal-card h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 700;
}

.cal-card.is-freeze {
  border-top: 3px solid #dc4446;
}

.cal-card.is-conflict {
  border-top: 3px solid #d97706;
}

.cal-card.is-change {
  border-top: 3px solid #2563eb;
}

.cal-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cal-item {
  padding: 8px;
  border-radius: 4px;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.is-freeze-item {
  background: #fef2f2;
  border: 1px solid #fecaca;
}

.is-conflict-item {
  background: #fffbeb;
  border: 1px solid #fde68a;
}

.is-change-item {
  background: #eff6ff;
  border: 1px solid #bfdbfe;
}

.cal-meta {
  color: #4b5563;
  font-size: 11px;
}

@media (max-width: 900px) {
  .cal-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
