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
} from '@/api/servicePortal'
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
  request_type: 'environment' as 'environment' | 'permission' | 'release_window',
  application_code: '',
  environment: 'preprod',
  permission_name: '',
  planned_start: '',
  planned_end: '',
  priority: 'medium' as 'low' | 'medium' | 'high',
  title: '',
  reason: '',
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
  if (status === 'green') return 'is-ok'
  if (status === 'yellow') return 'is-warn'
  if (status === 'red') return 'is-bad'
  return 'is-muted'
}

function healthLabel(item: PortalServiceHealth): string {
  if (item.health_label) return item.health_label
  if (item.status === 'green') return '正常'
  if (item.status === 'yellow') return '关注'
  if (item.status === 'red') return '故障'
  return '待采集'
}

function requestStatusLabel(status: string): string {
  const map: Record<string, string> = {
    pending: '待处理',
    in_progress: '处理中',
    completed: '已完成',
    rejected: '已驳回',
  }
  return map[status] || status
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
  if (form.reason.trim().length < 2) {
    ui.notify('请填写申请理由（至少 2 个字符）', 'warning')
    return
  }
  if (form.request_type === 'environment' && !form.environment.trim()) {
    ui.notify('环境申请必须填写目标环境', 'warning')
    return
  }
  if (form.request_type === 'permission' && !form.permission_name.trim()) {
    ui.notify('权限申请必须填写目标权限名称', 'warning')
    return
  }
  if (form.request_type === 'release_window') {
    if (!form.environment.trim() || !form.planned_start.trim() || !form.planned_end.trim()) {
      ui.notify('发布窗口申请必须填写目标环境与计划起止时间', 'warning')
      return
    }
  }
  submitting.value = true
  try {
    await submitPortalRequest({
      request_type: form.request_type,
      title: form.title.trim(),
      reason: form.reason.trim(),
      application_code: form.application_code.trim() || undefined,
      environment: form.environment.trim() || undefined,
      permission_name: form.request_type === 'permission' ? form.permission_name.trim() : undefined,
      planned_start: form.request_type === 'release_window' ? form.planned_start.trim() : undefined,
      planned_end: form.request_type === 'release_window' ? form.planned_end.trim() : undefined,
      priority: form.priority,
    })
    clearDraft(true)
    ui.notify('自助服务申请已提交', 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '自助服务申请提交失败', 'error')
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
            <span class="portal-pill" :class="healthClass(item.status)">{{ healthLabel(item) }}</span>
          </div>
          <div class="portal-card-meta">
            {{ item.product_line }}
            <span v-if="item.code"> · {{ item.code }}</span>
            <span v-if="item.tier_label"> · {{ item.tier_label }}</span>
          </div>
          <div class="portal-sla">
            30 天 SLA：
            <strong v-if="typeof item.sla_30d_pct === 'number'">{{ item.sla_30d_pct.toFixed(3) }}%</strong>
            <strong v-else-if="typeof item.sla_target_pct === 'number'">
              目标 {{ item.sla_target_pct }}%（{{ item.sla_reason || '实测待采集' }}）
            </strong>
            <strong v-else>{{ item.sla_reason || '待采集' }}</strong>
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
            <div class="portal-item-sub">
              渠道：{{ mw.affected_channels.join(' / ') || '未指定' }}
              <span v-if="mw.affected_applications.length"> · 应用：{{ mw.affected_applications.join(', ') }}</span>
              · 影响级别：{{ mw.impact_level }}
            </div>
            <div class="portal-item-time">{{ mw.starts_at }} → {{ mw.ends_at }}</div>
          </li>
        </ul>
      </div>

      <form class="portal-panel portal-form" data-testid="portal-req-form" @submit.prevent="handleSubmit">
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
          <span>申请类型 *</span>
          <select v-model="form.request_type" data-testid="portal-req-type">
            <option value="environment">环境申请 (environment)</option>
            <option value="permission">访问权限申请 (permission)</option>
            <option value="release_window">生产发布窗口申请 (release_window)</option>
          </select>
        </label>
        <label class="portal-field">
          <span>关联应用编号（选填）</span>
          <input
            v-model="form.application_code"
            list="portal-app-codes"
            placeholder="例如：CBS-CORE"
            data-testid="portal-req-app-code"
          />
          <datalist id="portal-app-codes">
            <option v-for="item in statusItems" :key="item.id" :value="item.code">{{ item.service_name }}</option>
          </datalist>
        </label>
        <label class="portal-field">
          <span>目标环境{{ form.request_type === 'permission' ? '（选填）' : ' *' }}</span>
          <select v-model="form.environment" data-testid="portal-req-env">
            <option value="dev">dev</option>
            <option value="preprod">preprod</option>
            <option value="prod">prod</option>
          </select>
        </label>
        <label v-if="form.request_type === 'permission'" class="portal-field">
          <span>申请权限名称 *</span>
          <input
            v-model="form.permission_name"
            required
            placeholder="例如：deploy:preprod / db:readonly"
            data-testid="portal-req-permission"
          />
        </label>
        <template v-if="form.request_type === 'release_window'">
          <label class="portal-field">
            <span>计划开始时间 *</span>
            <input v-model="form.planned_start" type="datetime-local" required data-testid="portal-req-planned-start" />
          </label>
          <label class="portal-field">
            <span>计划结束时间 *</span>
            <input v-model="form.planned_end" type="datetime-local" required data-testid="portal-req-planned-end" />
          </label>
        </template>
        <label class="portal-field">
          <span>优先级</span>
          <select v-model="form.priority" data-testid="portal-req-priority">
            <option value="low">低 (low)</option>
            <option value="medium">中 (medium)</option>
            <option value="high">高 (high)</option>
          </select>
        </label>
        <label class="portal-field">
          <span>申请标题</span>
          <input v-model="form.title" placeholder="简要描述申请事项（留空自动生成）" data-testid="portal-req-title" />
        </label>
        <label class="portal-field">
          <span>申请理由 *</span>
          <textarea
            v-model="form.reason"
            rows="3"
            required
            placeholder="填写预期时间、范围与业务影响（至少 2 字）"
            data-testid="portal-req-reason"
          />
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
            <span class="portal-item-sub">
              <span v-if="req.request_no" class="mono">{{ req.request_no }} · </span>
              {{ req.application_name || req.application_code || req.environment || req.request_type_label }}
              <span v-if="req.requester"> · 申请人 {{ req.requester }}</span>
              · {{ requestStatusLabel(req.status) }}
            </span>
          </div>
          <ol class="portal-steps">
            <li
              v-for="node in req.progress"
              :key="node.id"
              class="portal-step"
              :class="{
                'is-done': node.status === 'completed',
                'is-current': node.status === 'in_progress',
                'is-rejected': node.status === 'rejected',
              }"
            >
              <span class="portal-step-dot">{{ node.sequence }}</span>
              <span class="portal-step-label">{{ node.name }}</span>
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
