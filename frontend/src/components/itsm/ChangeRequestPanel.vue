<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  approveChangeRequest,
  closeChangeRequestPvt,
  createChangeRequest,
  listChangeRequests,
  type ChangeLevel,
  type ChangeRequestItem,
  type ChangeStatus,
} from '@/api/itsm'
import DualControlModal, { type DualControlConfirmPayload } from '@/components/DualControlModal.vue'
import MobileActionBar, { type MobileActionItem } from '@/components/MobileActionBar.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()
const canWrite = computed(() => auth.can('operator'))

const loading = ref(false)
const source = ref<'live' | 'mock_fallback'>('live')
const statusNote = ref('')
const items = ref<ChangeRequestItem[]>([])
const selectedId = ref<number | null>(null)
const formOpen = ref(false)
const formError = ref('')
const pvtNote = ref('')
const dualModalOpen = ref(false)

const form = reactive({
  title: '',
  app_code: 'CBS',
  app_tier: 'A' as 'A' | 'B' | 'C',
  env: 'prod' as 'dev' | 'preprod' | 'prod',
  change_level: 'major' as ChangeLevel,
  impact_summary: '',
  rollback_plan: '',
  planned_window_start: '2026-12-20T01:00',
  planned_window_end: '2026-12-20T02:00',
  freeze_exemption_ref: '',
})

const STEPS: ChangeStatus[] = ['draft', 'pending_cab', 'approved', 'executing', 'pvt_pending', 'closed']
const STEP_LABELS: Record<ChangeStatus, string> = {
  draft: '草稿',
  pending_cab: 'CAB 会签',
  approved: '已批准',
  executing: '执行中',
  pvt_pending: '待 PVT 验证',
  closed: '已关闭',
  rolled_back: '已回退',
  rejected: '已驳回',
}
const LEVEL_LABELS: Record<ChangeLevel, string> = {
  standard: '常规变更',
  major: '重大变更',
  emergency: '紧急变更',
}

const selected = computed(() => items.value.find((i) => i.id === selectedId.value) ?? items.value[0] ?? null)

const mobileActions = computed<MobileActionItem[]>(() => {
  if (!canWrite.value || !selected.value) return []
  return [
    { id: 'approve', label: 'CAB 双人复核', tone: 'primary', disabled: selected.value.status === 'closed' },
    { id: 'pvt', label: 'PVT 关闭', disabled: selected.value.status !== 'pvt_pending' },
  ]
})

function stepIndex(status: ChangeStatus): number {
  return STEPS.indexOf(status)
}

async function loadChanges() {
  loading.value = true
  try {
    const res = await listChangeRequests()
    items.value = res.items
    source.value = res.source
    statusNote.value = res.message || ''
    if (selectedId.value === null && res.items.length > 0) {
      selectedId.value = res.items[0].id
    }
  } finally {
    loading.value = false
  }
}

function validateCreateForm(): string {
  if (!form.title.trim()) return '请填写变更标题。'
  if (!form.impact_summary.trim() || form.impact_summary.trim().length < 6) return '影响面说明必填（至少 6 字）。'
  if (!form.rollback_plan.trim() || form.rollback_plan.trim().length < 6) return '回退方案必填（至少 6 字）。'
  if (form.change_level === 'emergency' && !form.freeze_exemption_ref.trim()) {
    return '紧急变更（尤其封网期内）必须填写豁免批复单号。'
  }
  return ''
}

async function handleCreateSubmit() {
  formError.value = validateCreateForm()
  if (formError.value) return
  if (source.value === 'mock_fallback') {
    ui.notify('本地契约演示模式：表单校验已通过，待后端 /api/v1/itsm/changes 接入后持久化。', 'info')
    formOpen.value = false
    return
  }
  try {
    const created = await createChangeRequest({ ...form })
    ui.notify(`变更单 ${created.cr_number} 已提交`, 'success')
    formOpen.value = false
    await loadChanges()
    selectedId.value = created.id
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '提交变更单失败'
  }
}

async function handleDualControlApproved(payload: DualControlConfirmPayload) {
  dualModalOpen.value = false
  if (!selected.value) return
  if (source.value === 'mock_fallback') {
    ui.notify(`复核令牌 ${payload.challengeId || 'demo'} 已通过校验（本地契约演示模式，未写入后端变更单）。`, 'info')
    return
  }
  try {
    await approveChangeRequest(selected.value.id, {
      decision: 'approved',
      comment: payload.comment,
      approval_token: payload.approvalToken,
    })
    ui.notify(`变更单 ${selected.value.cr_number} CAB 会签通过`, 'success')
    await loadChanges()
  } catch (err) {
    ui.notify(err instanceof Error ? err.message : 'CAB 会签失败', 'error')
  }
}

async function handlePvtClose(result: 'passed' | 'failed') {
  if (!selected.value) return
  if (!pvtNote.value.trim()) {
    ui.notify('请填写 PVT 生产验证说明', 'error')
    return
  }
  if (source.value === 'mock_fallback') {
    ui.notify('本地契约演示模式：PVT 关闭操作需等待后端接口接入。', 'info')
    return
  }
  try {
    await closeChangeRequestPvt(selected.value.id, { pvt_result: result, pvt_note: pvtNote.value.trim() })
    pvtNote.value = ''
    ui.notify(`变更单 ${selected.value.cr_number} 已完成 PVT 核验`, 'success')
    await loadChanges()
  } catch (err) {
    ui.notify(err instanceof Error ? err.message : 'PVT 关闭失败', 'error')
  }
}

function handleMobileAction(id: string) {
  if (id === 'approve') dualModalOpen.value = true
  if (id === 'pvt') void handlePvtClose('passed')
}

onMounted(() => {
  void loadChanges()
})
</script>

<template>
  <section class="cr-panel" data-testid="change-request-panel">
    <div class="bank-card-head">
      <div>
        <h2>ITSM 变更单管理（CR / CAB / PVT）</h2>
        <span class="bank-card-meta">分级管控（常规/重大/紧急）、影响面与回退方案强校验、双人复核令牌会签</span>
      </div>
      <div class="cr-head-actions">
        <button type="button" class="bank-btn is-sm" @click="loadChanges">刷新</button>
        <button
          v-if="canWrite"
          type="button"
          class="bank-btn is-sm is-red"
          data-testid="cr-create-toggle"
          @click="formOpen = !formOpen"
        >
          {{ formOpen ? '收起表单' : '＋ 新建变更单' }}
        </button>
      </div>
    </div>

    <div v-if="source === 'mock_fallback'" class="cr-fallback-banner" role="status" data-testid="cr-fallback-banner">
      {{ statusNote || '未接入：/api/v1/itsm/changes 暂不可用，当前仅展示契约示例。' }}
    </div>

    <form v-if="formOpen && canWrite" class="cr-form" data-testid="cr-create-form" @submit.prevent="handleCreateSubmit">
      <div class="bank-form-grid">
        <label class="bank-field span-2">
          <span>变更标题 *</span>
          <input v-model="form.title" class="bank-input" placeholder="例如：核心账务 v3.2.0 生产配置升级" />
        </label>
        <label class="bank-field">
          <span>变更分级</span>
          <select v-model="form.change_level" class="bank-select">
            <option value="standard">常规变更</option>
            <option value="major">重大变更</option>
            <option value="emergency">紧急变更</option>
          </select>
        </label>
        <label class="bank-field">
          <span>应用编号</span>
          <input v-model="form.app_code" class="bank-input bank-mono" />
        </label>
        <label class="bank-field">
          <span>系统等级</span>
          <select v-model="form.app_tier" class="bank-select">
            <option value="A">A 类（核心）</option>
            <option value="B">B 类（重要）</option>
            <option value="C">C 类（一般）</option>
          </select>
        </label>
        <label class="bank-field">
          <span>豁免批复单号（紧急/封网必填）</span>
          <input v-model="form.freeze_exemption_ref" class="bank-input bank-mono" placeholder="EX-2026-..." />
        </label>
        <label class="bank-field span-3">
          <span>影响面说明 *</span>
          <textarea v-model="form.impact_summary" class="bank-textarea" rows="2" aria-label="影响面说明" />
        </label>
        <label class="bank-field span-3">
          <span>回退方案 *</span>
          <textarea v-model="form.rollback_plan" class="bank-textarea" rows="2" aria-label="回退方案" />
        </label>
      </div>
      <p v-if="formError" class="bank-error-box" role="alert" data-testid="cr-form-error">{{ formError }}</p>
      <div class="bank-form-actions">
        <button type="submit" class="bank-btn is-primary" data-testid="cr-submit-btn">提交变更单</button>
        <button type="button" class="bank-btn" @click="formOpen = false">取消</button>
      </div>
    </form>

    <div class="cr-grid">
      <div class="cr-list">
        <div v-if="loading" class="bank-empty">正在加载变更单…</div>
        <div v-else-if="items.length === 0" class="bank-empty">暂无变更单记录。</div>
        <button
          v-for="item in items"
          :key="item.id"
          type="button"
          class="bank-list-item"
          :class="{ 'is-active': selected?.id === item.id }"
          @click="selectedId = item.id"
        >
          <span class="bank-list-title">
            <span class="bank-mono">{{ item.cr_number }}</span>
            <span class="bank-badge" :class="item.change_level === 'emergency' ? 'is-bad' : 'is-warn'">
              {{ LEVEL_LABELS[item.change_level] }}
            </span>
          </span>
          <span class="bank-list-sub">{{ item.title }} · {{ STEP_LABELS[item.status] }}</span>
        </button>
      </div>

      <div v-if="selected" class="cr-detail">
        <div class="cr-detail-head">
          <div>
            <strong class="bank-mono">{{ selected.cr_number }}</strong>
            <h3>{{ selected.title }}</h3>
          </div>
          <span class="bank-badge is-info">{{ STEP_LABELS[selected.status] }}</span>
        </div>

        <ol class="cr-stepper" aria-label="变更状态机进度">
          <li
            v-for="(step, idx) in STEPS"
            :key="step"
            class="cr-step"
            :class="{
              'is-done': stepIndex(selected.status) > idx,
              'is-current': selected.status === step,
            }"
          >
            {{ STEP_LABELS[step] }}
          </li>
        </ol>

        <dl class="bank-kv-grid bank-mt-10">
          <div class="bank-kv">
            <span>应用 / 等级</span>
            <b>{{ selected.app_code }} · {{ selected.app_tier }} 类</b>
          </div>
          <div class="bank-kv">
            <span>申请人</span>
            <b>{{ selected.requester }}</b>
          </div>
          <div class="bank-kv">
            <span>影响面说明</span>
            <b>{{ selected.impact_summary || '未填写' }}</b>
          </div>
          <div class="bank-kv">
            <span>回退方案</span>
            <b>{{ selected.rollback_plan || '未填写' }}</b>
          </div>
        </dl>

        <div class="bank-mt-12">
          <h4 class="bank-section-heading">CAB 会签记录</h4>
          <table class="bank-table">
            <thead>
              <tr>
                <th>阶段</th>
                <th>审批人</th>
                <th>结论</th>
                <th>双人令牌</th>
                <th>意见</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(ap, idx) in selected.cab_approvals" :key="idx">
                <td>{{ ap.stage }}</td>
                <td>{{ ap.approver }}</td>
                <td>
                  <span
                    class="bank-badge"
                    :class="ap.decision === 'approved' ? 'is-ok' : ap.decision === 'rejected' ? 'is-bad' : 'is-warn'"
                  >
                    {{ ap.decision === 'approved' ? '通过' : ap.decision === 'rejected' ? '驳回' : '待会签' }}
                  </span>
                </td>
                <td class="bank-mono">{{ ap.approval_token_ref || '未绑定' }}</td>
                <td>{{ ap.comment || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="canWrite" class="cr-actions bank-mt-12">
          <button
            type="button"
            class="bank-btn is-primary"
            data-testid="cr-cab-approve-btn"
            @click="dualModalOpen = true"
          >
            发起双人复核并 CAB 会签
          </button>
          <input v-model="pvtNote" class="bank-input bank-flex-grow-sm" placeholder="PVT 生产验证结果说明" />
          <button type="button" class="bank-btn" @click="handlePvtClose('passed')">PVT 通过并关闭</button>
        </div>
      </div>
    </div>

    <DualControlModal
      :open="dualModalOpen"
      :applicant="selected?.requester || auth.user?.username || ''"
      :use-backend-token="true"
      action="ticket:ops_approve"
      :resource-id="selected?.cr_number || ''"
      :default-change-request-id="selected?.cr_number || ''"
      @cancel="dualModalOpen = false"
      @confirm="handleDualControlApproved"
    />

    <MobileActionBar
      aria-label="变更审批快捷栏"
      :summary="selected ? `${selected.cr_number} · ${STEP_LABELS[selected.status]}` : ''"
      :actions="mobileActions"
      @action="handleMobileAction"
    />
  </section>
</template>

<style scoped>
.cr-panel {
  border: 1px solid #d1d5db;
  background: #ffffff;
}

.cr-head-actions {
  display: flex;
  gap: 8px;
}

.cr-fallback-banner {
  padding: 8px 14px;
  background: #fffbeb;
  border-bottom: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.cr-form {
  padding: 14px;
  border-bottom: 1px solid #e5e7eb;
  background: #fafafa;
}

.cr-grid {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
}

.cr-list {
  border-right: 1px solid #e5e7eb;
}

.cr-detail {
  padding: 14px;
  min-width: 0;
  overflow-x: auto;
}

.cr-detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.cr-detail-head h3 {
  margin: 2px 0 0;
  font-size: 15px;
  font-weight: 700;
}

.cr-stepper {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
}

.cr-step {
  padding: 3px 8px;
  border: 1px solid #d1d5db;
  border-radius: 999px;
  font-size: 11px;
  color: #6b7280;
  background: #f9fafb;
}

.cr-step.is-done {
  border-color: #10b981;
  color: #065f46;
  background: #ecfdf5;
}

.cr-step.is-current {
  border-color: #111111;
  background: #111111;
  color: #ffffff;
  font-weight: 700;
}

.cr-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

@media (max-width: 900px) {
  .cr-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .cr-list {
    border-right: 0;
    border-bottom: 1px solid #e5e7eb;
  }
}
</style>
