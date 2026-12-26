<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { listMajorIncidents, type MajorIncidentReportItem } from '@/api/itsm'
import { itsmPortalApi } from '@/api/itsmPortal'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { itsmErrorText } from '@/utils/itsmWorkbench'

const auth = useAuthStore()
const ui = useUiStore()
const router = useRouter()

const canWrite = computed(() => auth.can('operator'))
const loading = ref(false)
const acting = ref(false)
const loadError = ref('')
const actionError = ref('')
const actionMsg = ref('')
const items = ref<MajorIncidentReportItem[]>([])
const expandedId = ref<number | null>(null)

async function loadIncidents() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await listMajorIncidents()
    items.value = res.items
    if (res.source === 'unavailable') {
      loadError.value = res.message || '事件接口暂不可用'
    }
  } catch (err) {
    loadError.value = itsmErrorText(err, '加载事件失败')
  } finally {
    loading.value = false
  }
}

const createOpen = ref(false)
const createError = ref('')
const createForm = reactive({
  title: '',
  severity: 'P1',
  application: '',
  summary: '',
  impactScope: '',
  rootCause: '',
  regulatoryReport: '',
  actionItemsText: '',
})

async function submitCreate() {
  createError.value = ''
  if (!createForm.title.trim()) {
    createError.value = '事件标题必填。'
    return
  }
  const actions = createForm.actionItemsText
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean)
    .map((title) => ({ title }))
  acting.value = true
  try {
    await itsmPortalApi.createIncident({
      title: createForm.title.trim(),
      severity: createForm.severity,
      application: createForm.application.trim(),
      summary: createForm.summary.trim(),
      impact_scope: createForm.impactScope.trim(),
      root_cause: createForm.rootCause.trim(),
      action_items: actions,
    })
    createOpen.value = false
    createForm.title = ''
    createForm.summary = ''
    createForm.actionItemsText = ''
    actionMsg.value = '重大故障/事件报告已登记（写操作已落 itsm 权威宿主）'
    await loadIncidents()
  } catch (err) {
    createError.value = itsmErrorText(err, '登记事件失败')
  } finally {
    acting.value = false
  }
}

const rcaOpen = ref(false)
const rcaError = ref('')
const rcaTarget = ref<MajorIncidentReportItem | null>(null)
const rcaForm = reactive({ rootCause: '', regulatoryReport: '' })

function openRca(item: MajorIncidentReportItem) {
  rcaTarget.value = item
  rcaForm.rootCause = item.rca_summary || ''
  rcaForm.regulatoryReport = item.regulatory_report || ''
  rcaError.value = ''
  rcaOpen.value = true
}

async function submitRca() {
  rcaError.value = ''
  if (!rcaTarget.value) return
  const payload: { root_cause?: string; regulatory_report?: string } = {}
  if (rcaForm.rootCause.trim()) payload.root_cause = rcaForm.rootCause.trim()
  if (rcaForm.regulatoryReport.trim()) payload.regulatory_report = rcaForm.regulatoryReport.trim()
  if (Object.keys(payload).length === 0) {
    rcaError.value = '请至少填写根因 RCA 或监管快报中的一项。'
    return
  }
  acting.value = true
  try {
    await itsmPortalApi.updateIncident(rcaTarget.value.id, payload)
    rcaOpen.value = false
    actionMsg.value = 'RCA / 监管快报已保存'
    await loadIncidents()
  } catch (err) {
    rcaError.value = itsmErrorText(err, '保存 RCA 失败')
  } finally {
    acting.value = false
  }
}

const actionOpen = ref(false)
const actionModalError = ref('')
const actionTarget = ref<{ incident: MajorIncidentReportItem; index: number; title: string } | null>(null)
const completionNote = ref('')

function openCloseAction(item: MajorIncidentReportItem, index: number, title: string) {
  actionTarget.value = { incident: item, index, title }
  completionNote.value = ''
  actionModalError.value = ''
  actionOpen.value = true
}

async function submitCloseAction() {
  actionModalError.value = ''
  if (!actionTarget.value) return
  if (!completionNote.value.trim()) {
    actionModalError.value = '关闭行动项必须填写完成说明（completion_note）。'
    return
  }
  acting.value = true
  try {
    await itsmPortalApi.closeIncidentAction(
      actionTarget.value.incident.id,
      actionTarget.value.index,
      completionNote.value.trim(),
    )
    actionOpen.value = false
    actionMsg.value = `整改行动项 #${actionTarget.value.index + 1} 已关闭`
    await loadIncidents()
  } catch (err) {
    actionModalError.value = itsmErrorText(err, '关闭行动项失败')
  } finally {
    acting.value = false
  }
}

async function closeReport(item: MajorIncidentReportItem) {
  actionError.value = ''
  actionMsg.value = ''
  const ok = await ui.confirmDialog({
    title: '闭环关闭重大故障报告',
    message: `关闭 ${item.incident_code} 前服务端将强校验全部行动项已闭环、P1 已填写 RCA 与监管快报，是否继续？`,
    confirmText: '确认关闭报告',
    danger: true,
  })
  if (!ok) return
  acting.value = true
  try {
    await itsmPortalApi.closeIncident(item.id)
    actionMsg.value = `${item.incident_code} 已闭环关闭`
    await loadIncidents()
  } catch (err) {
    actionError.value = itsmErrorText(err, '关闭报告被服务端门禁拦截')
  } finally {
    acting.value = false
  }
}

function createProblemFromIncident(item: MajorIncidentReportItem) {
  void router.push({
    path: '/',
    query: { tab: 'problems', incidentRef: item.incident_code, fromIncident: String(item.id) },
  })
}

onMounted(() => {
  void loadIncidents()
})
</script>

<template>
  <div class="itsm-panel inc-panel" data-testid="incident-panel">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>事件管理与重大故障快报</h2>
          <span class="bank-card-meta"
            >权威事件写面已迁至 ITSM 宿主 · RCA / 监管快报 / 整改行动项闭环门禁 · 一键转问题单</span
          >
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="inc-refresh-btn" @click="loadIncidents">
            刷新
          </button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="inc-new-btn"
            @click="createOpen = true"
          >
            登记事件报告
          </button>
        </div>
      </div>

      <p v-if="actionMsg" class="inc-ok" role="status" data-testid="inc-action-msg">{{ actionMsg }}</p>
      <p v-if="actionError" class="inc-error" role="alert" data-testid="inc-action-error">{{ actionError }}</p>
      <p v-if="loadError" class="inc-error" role="alert" data-testid="inc-load-error">{{ loadError }}</p>

      <div class="bank-table-wrap">
        <table class="bank-table" data-testid="inc-table">
          <thead>
            <tr>
              <th>故障编号 / 标题</th>
              <th>级别</th>
              <th>影响系统</th>
              <th>状态</th>
              <th>监管快报</th>
              <th>整改项闭环</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="7" class="bank-empty">加载中…</td>
            </tr>
            <tr v-else-if="items.length === 0">
              <td colspan="7" class="bank-empty" data-testid="inc-empty">暂无事件报告</td>
            </tr>
            <template v-else>
              <tr v-for="item in items" :key="item.id" :data-testid="`inc-row-${item.id}`">
                <td>
                  <strong>{{ item.incident_code }}</strong>
                  <div>{{ item.title }}</div>
                </td>
                <td>
                  <span class="bank-badge" :class="item.severity === 'P1' ? 'is-bad' : 'is-warn'">{{
                    item.severity
                  }}</span>
                </td>
                <td>{{ item.affected_systems.join(', ') || '—' }}</td>
                <td>{{ item.status }}</td>
                <td>{{ item.regulatory_report_status === 'reported' ? '已填报' : '未填报' }}</td>
                <td>
                  {{ item.action_items.filter((a) => a.status === 'done').length }} / {{ item.action_items.length }}
                </td>
                <td class="itsm-actions">
                  <button
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`inc-expand-${item.id}`"
                    @click="expandedId = expandedId === item.id ? null : item.id"
                  >
                    {{ expandedId === item.id ? '收起' : '处置' }}
                  </button>
                  <button
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`inc-to-problem-${item.id}`"
                    @click="createProblemFromIncident(item)"
                  >
                    转问题
                  </button>
                </td>
              </tr>
              <tr
                v-for="item in items.filter((x) => expandedId === x.id)"
                :key="`exp-${item.id}`"
                class="inc-detail-row"
              >
                <td colspan="7">
                  <div class="inc-detail-box">
                    <p><strong>RCA 根因：</strong>{{ item.rca_summary || '未填写（P1 关闭前必填）' }}</p>
                    <p><strong>监管快报：</strong>{{ item.regulatory_report || '未填报（P1 关闭前必填）' }}</p>
                    <ul>
                      <li v-for="(act, idx) in item.action_items" :key="act.id">
                        #{{ idx + 1 }} {{ act.title }}（{{ act.owner || '未指派' }}）· 状态 {{ act.status }}
                        <button
                          v-if="canWrite && act.status !== 'done' && item.status !== 'closed'"
                          type="button"
                          class="bank-btn is-sm inc-inline-btn"
                          :data-testid="`inc-close-act-${item.id}-${idx}`"
                          @click="openCloseAction(item, idx, act.title)"
                        >
                          关闭行动项
                        </button>
                      </li>
                      <li v-if="item.action_items.length === 0" class="bank-muted">无整改行动项</li>
                    </ul>
                    <div v-if="canWrite" class="itsm-actions">
                      <button
                        v-if="item.status !== 'closed'"
                        type="button"
                        class="bank-btn is-sm"
                        :data-testid="`inc-rca-btn-${item.id}`"
                        @click="openRca(item)"
                      >
                        填写 RCA / 监管快报
                      </button>
                      <button
                        v-if="item.status !== 'closed'"
                        type="button"
                        class="bank-btn is-sm is-danger"
                        :disabled="acting"
                        :data-testid="`inc-close-btn-${item.id}`"
                        @click="closeReport(item)"
                      >
                        闭环关闭报告
                      </button>
                    </div>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </div>

    <BaseModal v-if="createOpen" title="登记事件/重大故障报告" width-class="max-w-lg" @close="createOpen = false">
      <div class="itsm-form-stack">
        <label>标题 *</label>
        <input v-model="createForm.title" class="bank-input" data-testid="inc-create-title" />
        <div class="itsm-grid-2">
          <div>
            <label>级别</label>
            <select v-model="createForm.severity" class="bank-select" data-testid="inc-create-severity">
              <option value="P1">P1</option>
              <option value="P2">P2</option>
              <option value="P3">P3</option>
              <option value="P4">P4</option>
            </select>
          </div>
          <div>
            <label>影响应用编码</label
            ><input v-model="createForm.application" class="bank-input" placeholder="如 CBS" />
          </div>
        </div>
        <label>事件摘要 summary</label>
        <textarea v-model="createForm.summary" class="bank-textarea" rows="2"></textarea>
        <label>影响范围 impact_scope</label>
        <input v-model="createForm.impactScope" class="bank-input" />
        <label>初步根因 root_cause</label>
        <input v-model="createForm.rootCause" class="bank-input" />
        <label>监管快报 regulatory_report（P1 关闭必填）</label>
        <textarea v-model="createForm.regulatoryReport" class="bank-textarea" rows="2"></textarea>
        <label>整改行动项（每行一项标题）</label>
        <textarea
          v-model="createForm.actionItemsText"
          class="bank-textarea"
          rows="3"
          data-testid="inc-create-actions"
        ></textarea>
        <p v-if="createError" class="inc-modal-error" role="alert" data-testid="inc-create-error">{{ createError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="createOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="inc-create-submit"
          @click="submitCreate"
        >
          登记事件
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="rcaOpen" title="更新 RCA 根因与监管快报" @close="rcaOpen = false">
      <div class="itsm-form-stack">
        <label>根因 root_cause</label>
        <textarea v-model="rcaForm.rootCause" class="bank-textarea" rows="3" data-testid="inc-rca-input"></textarea>
        <label>监管快报 regulatory_report</label>
        <textarea
          v-model="rcaForm.regulatoryReport"
          class="bank-textarea"
          rows="3"
          data-testid="inc-reg-input"
        ></textarea>
        <p v-if="rcaError" class="inc-modal-error" role="alert">{{ rcaError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="rcaOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="inc-rca-submit"
          @click="submitRca"
        >
          保存
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="actionOpen" :title="`关闭行动项：${actionTarget?.title || ''}`" @close="actionOpen = false">
      <div class="itsm-form-stack">
        <label>完成说明 completion_note *</label>
        <textarea v-model="completionNote" class="bank-textarea" rows="3" data-testid="inc-act-note"></textarea>
        <p v-if="actionModalError" class="inc-modal-error" role="alert">{{ actionModalError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="actionOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="inc-act-submit"
          @click="submitCloseAction"
        >
          关闭行动项
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.itsm-panel {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.itsm-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.itsm-form-stack {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.itsm-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.inc-ok {
  margin: 8px 14px 0;
  padding: 8px 12px;
  background: #f0f7f1;
  color: #1f6b2e;
}
.inc-error,
.inc-modal-error {
  margin: 8px 14px;
  padding: 8px 12px;
  background: #fbeded;
  color: #8e1b1d;
  border: 1px solid #dc4446;
}
.inc-modal-error {
  margin: 0;
}
.inc-detail-row {
  background: #fafafa;
}
.inc-detail-box {
  padding: 6px 10px;
  font-size: 12px;
}
.inc-inline-btn {
  margin-left: 8px;
}
@media (max-width: 768px) {
  .itsm-grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
