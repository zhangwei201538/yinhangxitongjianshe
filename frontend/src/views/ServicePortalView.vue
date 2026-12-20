<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import {
  fetchPortalMaintenance,
  fetchPortalStatus,
  listPortalRequests,
  submitPortalRequest,
  type PortalMaintenanceWindow,
  type PortalServiceHealth,
  type PortalServiceRequestItem,
} from '@/api/round3Subsystems'
import { useFormDraft } from '@/composables/useFormDraft'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()
const loading = ref(false)
const statusItems = ref<PortalServiceHealth[]>([])
const statusNotice = ref('')
const maintenance = ref<PortalMaintenanceWindow[]>([])
const maintenanceNotice = ref('')
const requests = ref<PortalServiceRequestItem[]>([])
const requestNotice = ref('')
const submitting = ref(false)

const formDefaults = {
  title: '',
  request_type: 'env',
  product_line: '',
  detail: '',
}
const form = reactive({ ...formDefaults })
const { restored: draftRestored, clearDraft } = useFormDraft({
  username: () => auth.user?.username || 'anonymous',
  routePath: () => (typeof window !== 'undefined' ? window.location.pathname : '/portal'),
  formId: 'service-portal-request',
  form,
  defaults: formDefaults,
})

function healthClass(status: string): string {
  if (status === 'healthy') return 'is-ok'
  if (status === 'degraded') return 'is-warn'
  if (status === 'outage') return 'is-bad'
  return 'is-muted'
}

function healthLabel(status: string): string {
  if (status === 'healthy') return '正常'
  if (status === 'degraded') return '降级'
  if (status === 'outage') return '故障'
  return '待采集'
}

async function loadAll(): Promise<void> {
  loading.value = true
  try {
    const [st, mw, rq] = await Promise.all([fetchPortalStatus(), fetchPortalMaintenance(), listPortalRequests()])
    statusItems.value = st.items
    statusNotice.value = st.source === 'unavailable' ? st.message || '未配置 / 待采集' : ''
    maintenance.value = mw.items
    maintenanceNotice.value = mw.source === 'unavailable' ? mw.message || '未配置 / 待采集' : ''
    requests.value = rq.items
    requestNotice.value = rq.source === 'unavailable' ? rq.message || '未配置 / 待采集' : ''
  } finally {
    loading.value = false
  }
}

async function handleSubmit(): Promise<void> {
  if (!form.title.trim() || !form.product_line.trim()) {
    ui.notify('请填写申请标题和所属金融产品线', 'warning')
    return
  }
  submitting.value = true
  try {
    await submitPortalRequest({
      title: form.title.trim(),
      request_type: form.request_type,
      product_line: form.product_line.trim(),
      detail: form.detail.trim(),
    })
    clearDraft(true)
    ui.notify('自助服务申请已提交', 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '自助服务接口暂未接入', 'error')
  } finally {
    submitting.value = false
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <section class="portal-page" aria-label="业务服务门户与状态页" data-testid="service-portal-view">
    <div class="portal-head">
      <div>
        <p class="portal-kicker">业务方与客服专属门户</p>
        <h1>金融产品线状态与自助服务</h1>
      </div>
      <button type="button" class="bank-btn" :disabled="loading" @click="loadAll">刷新状态</button>
    </div>

    <div class="portal-panel">
      <h2>产品线健康状态板与 30 天 SLA</h2>
      <div v-if="statusNotice" class="portal-notice">{{ statusNotice }}</div>
      <div v-else-if="statusItems.length === 0" class="portal-empty">未配置 / 待采集：暂无产品线状态数据。</div>
      <div v-else class="portal-grid">
        <article v-for="item in statusItems" :key="item.id" class="portal-card">
          <div class="portal-card-top">
            <strong class="portal-card-title">{{ item.service_name }}</strong>
            <span class="portal-pill" :class="healthClass(item.status)">{{ healthLabel(item.status) }}</span>
          </div>
          <div class="portal-card-meta">{{ item.product_line }}</div>
          <div class="portal-sla">
            30 天 SLA：
            <strong>{{ typeof item.sla_30d_pct === 'number' ? `${item.sla_30d_pct.toFixed(3)}%` : '待采集' }}</strong>
          </div>
          <p class="portal-desc">{{ item.summary || '暂无异常通告' }}</p>
        </article>
      </div>
    </div>

    <div class="portal-two-col">
      <div class="portal-panel">
        <h2>计划维护窗口日历</h2>
        <div v-if="maintenanceNotice" class="portal-notice">{{ maintenanceNotice }}</div>
        <div v-else-if="maintenance.length === 0" class="portal-empty">当前无计划维护窗口。</div>
        <ul v-else class="portal-list">
          <li v-for="mw in maintenance" :key="mw.id" class="portal-list-item">
            <div class="portal-item-title">{{ mw.title }}</div>
            <div class="portal-item-sub">{{ mw.product_line }} · 影响级别：{{ mw.impact_level }}</div>
            <div class="portal-item-time">{{ mw.starts_at }} → {{ mw.ends_at }}</div>
          </li>
        </ul>
      </div>

      <form class="portal-panel portal-form" @submit.prevent="handleSubmit">
        <h2>自助服务申请向导</h2>
        <div
          v-if="draftRestored"
          class="portal-notice portal-draft-bar"
          role="status"
          data-testid="portal-draft-banner"
        >
          <span>已恢复上次未提交草稿</span>
          <button type="button" class="bank-btn" data-testid="portal-draft-clear-btn" @click="clearDraft(true)">
            一键清空
          </button>
        </div>
        <label class="portal-field">
          <span>申请类型</span>
          <select v-model="form.request_type">
            <option value="env">测试/预发环境申请</option>
            <option value="permission">访问权限申请</option>
            <option value="release_window">生产发布窗口申请</option>
          </select>
        </label>
        <label class="portal-field">
          <span>金融产品线</span>
          <input v-model="form.product_line" required placeholder="例如：手机银行 / 核心支付" />
        </label>
        <label class="portal-field">
          <span>申请标题</span>
          <input v-model="form.title" required placeholder="简要描述申请事项" />
        </label>
        <label class="portal-field">
          <span>详细说明</span>
          <textarea v-model="form.detail" rows="3" placeholder="填写预期时间、范围与业务影响" />
        </label>
        <button type="submit" class="bank-btn bank-btn-primary" :disabled="submitting">
          {{ submitting ? '提交中…' : '提交自助申请' }}
        </button>
      </form>
    </div>

    <div class="portal-panel">
      <h2>端到端发布与审批进度追踪</h2>
      <div v-if="requestNotice" class="portal-notice">{{ requestNotice }}</div>
      <div v-else-if="requests.length === 0" class="portal-empty">暂无进行中的申请单。</div>
      <div v-else class="portal-tracker-list">
        <div v-for="req in requests" :key="req.id" class="portal-tracker-card">
          <div class="portal-card-top">
            <strong>{{ req.title }}</strong>
            <span class="portal-item-sub">{{ req.product_line }} · {{ req.status }}</span>
          </div>
          <ol class="portal-steps">
            <li
              v-for="(st, idx) in req.stages"
              :key="st"
              class="portal-step"
              :class="{ 'is-done': idx < req.current_stage_index, 'is-current': idx === req.current_stage_index }"
            >
              <span class="portal-step-dot">{{ idx + 1 }}</span>
              <span class="portal-step-label">{{ st }}</span>
            </li>
          </ol>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.portal-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 100%;
  overflow-x: hidden;
}
.portal-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.portal-kicker {
  margin: 0;
  font-size: 11px;
  font-weight: 700;
  color: #8e1b1d;
}
.portal-head h1 {
  margin: 2px 0 0;
  font-size: 20px;
  font-weight: 800;
}
.portal-panel {
  background: #fff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 14px;
  min-width: 0;
}
.portal-panel h2 {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 800;
}
.portal-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.portal-two-col {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));
  gap: 14px;
}
.portal-draft-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.portal-card,
.portal-list-item,
.portal-tracker-card {
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 10px;
}
.portal-card-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.portal-card-title,
.portal-item-title {
  font-size: 13px;
  font-weight: 700;
}
.portal-card-meta,
.portal-item-sub,
.portal-desc {
  font-size: 12px;
  color: #4b5563;
  margin-top: 4px;
}
.portal-sla {
  font-size: 12px;
  margin-top: 6px;
}
.portal-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
}
.portal-pill.is-ok {
  background: #dcfce7;
  color: #166534;
}
.portal-pill.is-warn {
  background: #fef3c7;
  color: #92400e;
}
.portal-pill.is-bad {
  background: #fee2e2;
  color: #991b1b;
}
.portal-pill.is-muted {
  background: #f3f4f6;
  color: #4b5563;
}
.portal-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}
.portal-empty {
  color: #6b7280;
  font-size: 12px;
  padding: 14px 0;
}
.portal-list,
.portal-tracker-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.portal-item-time {
  font-size: 11px;
  font-family: ui-monospace, monospace;
  color: #6b7280;
  margin-top: 4px;
}
.portal-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.portal-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}
.portal-field input,
.portal-field select,
.portal-field textarea {
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 12px;
  width: 100%;
  box-sizing: border-box;
}
.portal-steps {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.portal-step {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #6b7280;
}
.portal-step-dot {
  width: 20px;
  height: 20px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: #e5e7eb;
  color: #374151;
  font-size: 11px;
  font-weight: 700;
}
.portal-step.is-done .portal-step-dot {
  background: #16a34a;
  color: #fff;
}
.portal-step.is-current .portal-step-dot {
  background: #dc4446;
  color: #fff;
}
.portal-step.is-current .portal-step-label {
  color: #111;
  font-weight: 700;
}
</style>
