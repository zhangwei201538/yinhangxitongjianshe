<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { acknowledgeHandover, createHandover, listHandovers, type HandoverItem } from '@/api/handover'
import { useFormDraft } from '@/composables/useFormDraft'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()
const loading = ref(false)
const submitting = ref(false)
const ackingId = ref<number | null>(null)
const ackComment = reactive<Record<number, string>>({})
const items = ref<HandoverItem[]>([])
const notice = ref('')

const todayDate = new Date().toISOString().slice(0, 10)
const formDefaults = {
  shift_date: todayDate,
  incoming_operator: '',
  notes: '',
}
const form = reactive({ ...formDefaults })
const { restored: draftRestored, clearDraft } = useFormDraft({
  username: () => auth.user?.username || 'anonymous',
  routePath: () => (typeof window !== 'undefined' ? window.location.pathname : '/handover'),
  formId: 'shift-handover-create',
  form,
  defaults: formDefaults,
})

function canAcknowledge(item: HandoverItem): boolean {
  const current = (auth.user?.username || '').trim()
  return Boolean(current) && item.status === 'pending_ack' && item.incoming_operator === current
}

async function loadHandovers(): Promise<void> {
  loading.value = true
  try {
    const res = await listHandovers()
    items.value = res.items
    notice.value = res.source === 'unavailable' ? res.message || '未配置 / 待采集' : ''
  } finally {
    loading.value = false
  }
}

async function handleCreate(): Promise<void> {
  if (!form.incoming_operator.trim()) {
    ui.notify('请填写接班人账号', 'warning')
    return
  }
  submitting.value = true
  try {
    await createHandover({
      incoming_operator: form.incoming_operator.trim(),
      notes: form.notes.trim(),
      shift_date: form.shift_date.trim() || undefined,
    })
    clearDraft(true)
    ui.notify('交接班记录已提交，等待指定接班人签收', 'success')
    await loadHandovers()
  } catch (err) {
    ui.notify((err as Error).message || '提交交接班记录失败', 'error')
  } finally {
    submitting.value = false
  }
}

async function handleAck(item: HandoverItem): Promise<void> {
  ackingId.value = item.id
  try {
    await acknowledgeHandover(item.id, ackComment[item.id] || '')
    ackComment[item.id] = ''
    ui.notify('已完成接班签收', 'success')
    await loadHandovers()
  } catch (err) {
    ui.notify((err as Error).message || '签收失败', 'error')
  } finally {
    ackingId.value = null
  }
}

onMounted(() => {
  void loadHandovers()
})
</script>

<template>
  <section class="ho-wrap" aria-label="值班交接班面板" data-testid="shift-handover-panel">
    <div class="ho-head">
      <div>
        <h2>一线值班交接班（Shift Handover）</h2>
        <p class="ho-sub">汇总上一班未闭环告警、进行中变更单与重点关注事项，支持接班人一键签收。</p>
      </div>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadHandovers">刷新</button>
    </div>

    <div v-if="notice" class="ho-notice">{{ notice }}</div>

    <div class="ho-grid">
      <form
        v-if="auth.can('operator')"
        class="ho-panel ho-form"
        data-testid="handover-create-form"
        @submit.prevent="handleCreate"
      >
        <h3>发起交接班</h3>
        <div v-if="draftRestored" class="ho-notice ho-draft-bar" role="status" data-testid="handover-draft-banner">
          <span>已恢复上次未提交草稿</span>
          <button type="button" class="bank-btn" data-testid="handover-draft-clear-btn" @click="clearDraft(true)">
            一键清空
          </button>
        </div>
        <label class="ho-field">
          <span>值班日期</span>
          <input v-model="form.shift_date" type="date" data-testid="handover-shift-date" />
        </label>
        <label class="ho-field">
          <span>指定接班人账号 *</span>
          <input
            v-model="form.incoming_operator"
            required
            placeholder="输入接班 SRE username（须为 operator 及以上且不可为本人）"
            data-testid="handover-incoming-input"
          />
        </label>
        <label class="ho-field">
          <span>交接说明与关注事项</span>
          <textarea
            v-model="form.notes"
            rows="3"
            placeholder="记录未闭环告警、待跟进变更 CR 与风险提示"
            data-testid="handover-notes-input"
          />
        </label>
        <button
          type="submit"
          class="bank-btn bank-btn-primary"
          :disabled="submitting"
          data-testid="handover-submit-btn"
        >
          {{ submitting ? '提交中…' : '提交交接单' }}
        </button>
      </form>

      <div class="ho-panel">
        <h3>交接记录</h3>
        <div v-if="loading" class="ho-empty">正在加载交接记录…</div>
        <div v-else-if="items.length === 0" class="ho-empty">暂无交接班记录。</div>
        <ul v-else class="ho-list">
          <li v-for="item in items" :key="item.id" class="ho-item" :data-testid="`handover-item-${item.id}`">
            <div class="ho-item-top">
              <strong>
                <span class="mono">{{ item.handover_no }}</span>
                <span v-if="item.shift_date"> · {{ item.shift_date }}</span>
                · {{ item.outgoing_operator }} → {{ item.incoming_operator }}
              </strong>
              <span class="bank-badge" :class="item.status === 'acknowledged' ? 'is-ok' : 'is-warn'">
                {{ item.status === 'acknowledged' ? '已签收' : '待签收' }}
              </span>
            </div>
            <div class="ho-meta">
              未闭环告警 {{ item.counts.unresolved_alerts }} 条 · 未闭环故障 {{ item.counts.open_incidents }} 起 ·
              进行中变更 {{ item.counts.in_progress_changes }} 单
            </div>
            <p v-if="item.notes" class="ho-summary">{{ item.notes }}</p>
            <div
              v-if="
                item.summary.unresolved_alerts.items.length ||
                item.summary.open_incidents.items.length ||
                item.summary.in_progress_changes.items.length
              "
              class="ho-snapshot"
            >
              <div v-for="(inc, idx) in item.summary.open_incidents.items" :key="`inc-${idx}`" class="ho-snap-line">
                [故障 {{ inc.severity || '' }}] {{ inc.code || '' }} {{ inc.title || '' }}
              </div>
              <div v-for="(al, idx) in item.summary.unresolved_alerts.items" :key="`al-${idx}`" class="ho-snap-line">
                [告警 {{ al.severity || '' }}] {{ al.rule_name || '' }} {{ al.message || '' }}
              </div>
              <div v-for="(ch, idx) in item.summary.in_progress_changes.items" :key="`ch-${idx}`" class="ho-snap-line">
                [变更 {{ ch.status || '' }}] {{ ch.change_no || '' }} {{ ch.title || '' }}
              </div>
            </div>
            <div v-if="item.status === 'acknowledged'" class="ho-meta">
              签收人：{{ item.acknowledged_by || item.incoming_operator }}
              <span v-if="item.acknowledged_at"> · {{ item.acknowledged_at }}</span>
              <span v-if="item.ack_comment"> · 意见：{{ item.ack_comment }}</span>
            </div>
            <div class="ho-item-foot">
              <span class="mono">{{ item.created_at }}</span>
              <div v-if="canAcknowledge(item)" class="ho-ack-controls">
                <input
                  v-model="ackComment[item.id]"
                  placeholder="签收意见（选填）"
                  class="ho-ack-input"
                  :data-testid="`handover-ack-comment-${item.id}`"
                />
                <button
                  type="button"
                  class="bank-btn bank-btn-primary"
                  :disabled="ackingId === item.id"
                  :data-testid="`handover-ack-btn-${item.id}`"
                  @click="handleAck(item)"
                >
                  {{ ackingId === item.id ? '签收中…' : '确认签收' }}
                </button>
              </div>
            </div>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ho-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 100%;
  overflow-x: hidden;
}

.ho-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ho-head h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.ho-sub {
  margin: 2px 0 0;
  font-size: 12px;
  color: #4b5563;
}

.ho-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));
  gap: 12px;
}

.ho-panel {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 12px;
  min-width: 0;
}

.ho-draft-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ho-panel h3 {
  margin: 0 0 10px;
  font-size: 13px;
  font-weight: 800;
}

.ho-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ho-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.ho-field input,
.ho-field select,
.ho-field textarea {
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 12px;
}

.ho-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}

.ho-empty {
  font-size: 12px;
  color: #6b7280;
  padding: 12px 0;
}

.ho-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ho-item {
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 10px;
}

.ho-item-top,
.ho-item-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 12px;
}

.ho-meta {
  font-size: 11px;
  color: #4b5563;
  margin-top: 4px;
}

.ho-summary {
  font-size: 12px;
  margin: 6px 0;
}

.ho-snapshot {
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 6px 8px;
  margin: 6px 0;
  font-size: 11px;
  color: #374151;
}

.ho-snap-line + .ho-snap-line {
  margin-top: 3px;
}

.ho-ack-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.ho-ack-input {
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 4px 8px;
  font-size: 12px;
}
</style>
