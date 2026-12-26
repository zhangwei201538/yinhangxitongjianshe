<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  itsmPortalApi,
  PROBLEM_FLOW,
  type ImprovementActionRecord,
  type ImprovementPriority,
  type ProblemIncidentLink,
  type ProblemRecord,
  type ProblemStatus,
} from '@/api/itsmPortal'
import {
  listChangeRequests,
  listMajorIncidents,
  type ChangeRequestItem,
  type MajorIncidentReportItem,
} from '@/api/itsm'
import { ApiError } from '@/api/client'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { itsmErrorText, sha256Hex } from '@/utils/itsmWorkbench'

const STATUS_LABELS: Record<ProblemStatus, string> = {
  new: '新建',
  assessing: '评估中',
  root_cause_known: '根因已知',
  change_in_progress: '变更实施中',
  resolved: '已解决',
  closed: '已关闭',
}

const auth = useAuthStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()

const canWrite = computed(() => auth.can('operator'))
const problems = ref<ProblemRecord[]>([])
const changes = ref<ChangeRequestItem[]>([])
const majorIncidents = ref<MajorIncidentReportItem[]>([])
const selectedId = ref<number | null>(null)
const detail = ref<ProblemRecord | null>(null)
const incidentLinks = ref<ProblemIncidentLink[]>([])
const improvements = ref<ImprovementActionRecord[]>([])

const loading = ref(false)
const acting = ref(false)
const loadError = ref('')
const forbidden = ref(false)
const detailError = ref('')
const actionError = ref('')
const actionMsg = ref('')

const problemImprovements = computed(() =>
  detail.value ? improvements.value.filter((item) => item.problem_id === detail.value?.id) : [],
)

const nextStatus = computed<ProblemStatus | null>(() => {
  if (!detail.value) return null
  const idx = PROBLEM_FLOW.indexOf(detail.value.status)
  return idx >= 0 && idx < PROBLEM_FLOW.length - 1 ? PROBLEM_FLOW[idx + 1] : null
})

function fmtTime(raw: string | null | undefined): string {
  return raw ? raw.replace('T', ' ').replace('Z', ' UTC') : '—'
}

function requestedProblemId(): number | null {
  const raw = Array.isArray(route?.query?.problem) ? route.query.problem[0] : route?.query?.problem
  if (raw === undefined || raw === null || raw === '') return null
  const n = Number(raw)
  return Number.isInteger(n) && n > 0 ? n : -1
}

async function loadDetail(id: number) {
  detailError.value = ''
  try {
    const [item, links] = await Promise.all([itsmPortalApi.getProblem(id), itsmPortalApi.listProblemIncidents(id)])
    detail.value = item
    selectedId.value = id
    incidentLinks.value = links.items || []
  } catch (err) {
    detail.value = null
    selectedId.value = null
    incidentLinks.value = []
    detailError.value = itsmErrorText(err, '加载问题单详情失败')
  }
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  forbidden.value = false
  detailError.value = ''
  try {
    const [list, chgs, incs, imps] = await Promise.all([
      itsmPortalApi.listProblems(),
      listChangeRequests(),
      listMajorIncidents(),
      itsmPortalApi.listImprovementActions(),
    ])
    problems.value = list.items || []
    changes.value = chgs.items
    majorIncidents.value = incs.items
    improvements.value = imps.items || []

    const wanted = requestedProblemId()
    if (wanted === -1) {
      detail.value = null
      selectedId.value = null
      detailError.value = '深链参数 problem 非法：请提供正整数问题 ID，已停止自动选中。'
    } else if (wanted !== null) {
      await loadDetail(wanted)
    } else if (problems.value.length > 0) {
      await loadDetail(problems.value[0].id)
    } else {
      detail.value = null
      selectedId.value = null
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 403) forbidden.value = true
    else loadError.value = itsmErrorText(err, '问题工作台加载失败')
  } finally {
    loading.value = false
  }
}

// Create problem modal (optionally from an incident)
const createOpen = ref(false)
const createError = ref('')
const createForm = reactive({
  title: '',
  description: '',
  severity: 'P2',
  owner: '',
  rootCause: '',
  incidentSource: 'major_incident_report' as 'major_incident_report' | 'obs_incident' | 'external',
  incidentRef: '',
})

function openCreateModal(prefill?: { incidentRef?: string; incidentSource?: string }) {
  createError.value = ''
  if (prefill?.incidentRef) {
    createForm.incidentRef = prefill.incidentRef
    if (prefill.incidentSource === 'obs_incident' || prefill.incidentSource === 'external') {
      createForm.incidentSource = prefill.incidentSource
    }
  } else {
    createForm.incidentRef = ''
  }
  createOpen.value = true
}

async function submitCreate() {
  createError.value = ''
  if (!createForm.title.trim()) {
    createError.value = '请填写问题标题。'
    return
  }
  acting.value = true
  try {
    const created = await itsmPortalApi.createProblem({
      title: createForm.title.trim(),
      description: createForm.description.trim(),
      severity: createForm.severity,
      owner: createForm.owner.trim() || auth.user?.username || '',
      root_cause: createForm.rootCause.trim(),
    })
    if (createForm.incidentRef.trim()) {
      const digest = `sha256:${sha256Hex(`${createForm.incidentSource}:${createForm.incidentRef.trim()}`)}`
      await itsmPortalApi.linkProblemIncident(created.id, {
        incident_source: createForm.incidentSource,
        incident_ref: createForm.incidentRef.trim(),
        evidence_digest: digest,
      })
    }
    createOpen.value = false
    createForm.title = ''
    createForm.description = ''
    createForm.incidentRef = ''
    actionMsg.value = `问题单 ${created.problem_no} 已创建`
    await loadAll()
    await loadDetail(created.id)
  } catch (err) {
    createError.value = itsmErrorText(err, '创建问题失败')
  } finally {
    acting.value = false
  }
}

// Transition modal
const transOpen = ref(false)
const transError = ref('')
const transForm = reactive({
  rootCause: '',
  workaround: '',
  resolutionSummary: '',
  evidenceNote: '',
})

function openTransitionModal() {
  if (!detail.value) return
  transError.value = ''
  transForm.rootCause = detail.value.root_cause || ''
  transForm.workaround = detail.value.workaround || ''
  transForm.resolutionSummary = detail.value.resolution_summary || ''
  transForm.evidenceNote = ''
  transOpen.value = true
}

async function submitTransition() {
  transError.value = ''
  actionError.value = ''
  if (!detail.value || !nextStatus.value) return
  if (nextStatus.value === 'root_cause_known' && !transForm.rootCause.trim()) {
    transError.value = '流转到 root_cause_known 必须填写根因（root_cause）。'
    return
  }
  if (nextStatus.value === 'resolved' && !transForm.resolutionSummary.trim()) {
    transError.value = '流转到 resolved 必须填写解决/复盘摘要（resolution_summary）。'
    return
  }
  const target = nextStatus.value
  const ok = await ui.confirmDialog({
    title: '确认问题状态流转',
    message: `问题 ${detail.value.problem_no}：${detail.value.status} → ${target}（相邻状态机，服务端强校验）`,
    confirmText: '确认流转',
  })
  if (!ok) return
  acting.value = true
  try {
    const updated = await itsmPortalApi.transitionProblem(detail.value.id, {
      status: target,
      root_cause: transForm.rootCause.trim() || undefined,
      workaround: transForm.workaround.trim() || undefined,
      resolution_summary: transForm.resolutionSummary.trim() || undefined,
    })
    detail.value = updated
    transOpen.value = false
    actionMsg.value = `服务器已确认流转：${updated.status}`
    problems.value = problems.value.map((p) => (p.id === updated.id ? updated : p))
  } catch (err) {
    transError.value = itsmErrorText(err, '状态流转失败')
    await loadDetail(detail.value.id).catch(() => undefined)
  } finally {
    acting.value = false
  }
}

// Reopen modal (requires reason + audit display)
const reopenOpen = ref(false)
const reopenError = ref('')
const reopenReason = ref('')

function openReopenModal() {
  reopenError.value = ''
  reopenOpen.value = true
}

async function submitReopen() {
  reopenError.value = ''
  if (!detail.value) return
  if (!reopenReason.value.trim()) {
    reopenError.value = '重开必须填写原因（reason 不能为空）。'
    return
  }
  const ok = await ui.confirmDialog({
    title: '确认重开问题单',
    message: `问题 ${detail.value.problem_no} 将回到 assessing 并累加重开审计计数。`,
    confirmText: '确认重开',
    danger: true,
  })
  if (!ok) return
  acting.value = true
  try {
    const updated = await itsmPortalApi.reopenProblem(detail.value.id, reopenReason.value.trim())
    detail.value = updated
    reopenOpen.value = false
    reopenReason.value = ''
    actionMsg.value = `问题已重开（第 ${updated.reopen_count} 次重开），审计原因已入库`
    await loadDetail(updated.id)
  } catch (err) {
    reopenError.value = itsmErrorText(err, '重开失败')
  } finally {
    acting.value = false
  }
}

// Link incident modal
const linkOpen = ref(false)
const linkError = ref('')
const linkForm = reactive({
  incidentSource: 'major_incident_report' as 'major_incident_report' | 'obs_incident' | 'external',
  incidentRef: '',
  evidenceDigest: '',
})

function openLinkModal() {
  linkError.value = ''
  linkForm.evidenceDigest = ''
  linkOpen.value = true
}

async function submitLink() {
  linkError.value = ''
  if (!detail.value) return
  if (!linkForm.incidentRef.trim()) {
    linkError.value = '请填写或选择事件引用（incident_ref）。'
    return
  }
  const digest =
    linkForm.evidenceDigest.trim() || `sha256:${sha256Hex(`${linkForm.incidentSource}:${linkForm.incidentRef.trim()}`)}`
  if (!/^(?:sha256:)?[0-9a-fA-F]{64}$/.test(digest)) {
    linkError.value = 'evidence_digest 必须是 64 位十六进制 SHA-256 摘要（可带 sha256: 前缀）。'
    return
  }
  acting.value = true
  try {
    await itsmPortalApi.linkProblemIncident(detail.value.id, {
      incident_source: linkForm.incidentSource,
      incident_ref: linkForm.incidentRef.trim(),
      evidence_digest: digest,
    })
    linkOpen.value = false
    actionMsg.value = '事件关联已由服务端登记'
    await loadDetail(detail.value.id)
  } catch (err) {
    linkError.value = itsmErrorText(err, '关联事件失败')
  } finally {
    acting.value = false
  }
}

// Change reference modal
const changeRefOpen = ref(false)
const changeRefError = ref('')
const changeRefForm = reactive({
  changeRef: '',
  executionRef: '',
  evidenceDigest: '',
})

function openChangeRefModal() {
  if (!detail.value) return
  changeRefError.value = ''
  changeRefForm.changeRef = detail.value.change_ref || ''
  changeRefForm.executionRef = detail.value.execution_ref || ''
  changeRefForm.evidenceDigest = detail.value.execution_evidence_digest || ''
  changeRefOpen.value = true
}

async function submitChangeRef() {
  changeRefError.value = ''
  if (!detail.value) return
  const payload: { change_ref?: string; execution_ref?: string; evidence_digest?: string } = {}
  if (changeRefForm.changeRef.trim()) payload.change_ref = changeRefForm.changeRef.trim()
  if (changeRefForm.executionRef.trim()) payload.execution_ref = changeRefForm.executionRef.trim()
  if (changeRefForm.evidenceDigest.trim()) payload.evidence_digest = changeRefForm.evidenceDigest.trim()
  if (payload.execution_ref && !payload.evidence_digest) {
    payload.evidence_digest = `sha256:${sha256Hex(payload.execution_ref)}`
  }
  if (Object.keys(payload).length === 0) {
    changeRefError.value = '至少提供 change_ref、execution_ref、evidence_digest 中一项。'
    return
  }
  acting.value = true
  try {
    const updated = await itsmPortalApi.setProblemChangeReference(detail.value.id, payload)
    detail.value = updated
    changeRefOpen.value = false
    actionMsg.value = '变更/执行引用已由服务端保存'
  } catch (err) {
    changeRefError.value = itsmErrorText(err, '保存变更引用失败')
  } finally {
    acting.value = false
  }
}

// Improvements
const impOpen = ref(false)
const impError = ref('')
const impForm = reactive({
  title: '',
  description: '',
  owner: '',
  priority: 'medium' as ImprovementPriority,
})

async function submitImprovement() {
  impError.value = ''
  if (!detail.value || !impForm.title.trim()) {
    impError.value = '请填写改进项标题。'
    return
  }
  acting.value = true
  try {
    await itsmPortalApi.createImprovementAction({
      title: impForm.title.trim(),
      description: impForm.description.trim(),
      source_type: 'problem',
      source_ref: detail.value.problem_no,
      problem_id: detail.value.id,
      owner: impForm.owner.trim() || auth.user?.username || '',
      priority: impForm.priority,
    })
    impOpen.value = false
    impForm.title = ''
    impForm.description = ''
    actionMsg.value = '改进项已创建并绑定当前问题'
    const imps = await itsmPortalApi.listImprovementActions()
    improvements.value = imps.items || []
  } catch (err) {
    impError.value = itsmErrorText(err, '创建改进项失败')
  } finally {
    acting.value = false
  }
}

async function advanceImprovement(item: ImprovementActionRecord) {
  const next = item.status === 'open' ? 'in_progress' : item.status === 'in_progress' ? 'completed' : null
  if (!next) return
  actionError.value = ''
  const ok = await ui.confirmDialog({
    title: '推进改进项状态',
    message: `改进项「${item.title}」将从 ${item.status} 推进到 ${next}，是否继续？`,
    confirmText: '确认推进',
  })
  if (!ok) return
  try {
    await itsmPortalApi.patchImprovementAction(item.id, { status: next })
    const imps = await itsmPortalApi.listImprovementActions()
    improvements.value = imps.items || []
  } catch (err) {
    actionError.value = itsmErrorText(err, '更新改进项失败')
  }
}

async function createKnownErrorDraft() {
  if (!detail.value) return
  actionError.value = ''
  actionMsg.value = ''
  const ok = await ui.confirmDialog({
    title: '从问题生成已知错误草稿',
    message: `将以问题 ${detail.value.problem_no} 的根因与规避方案创建 KnownError 草稿，后续在工作流审核发布。`,
    confirmText: '生成草稿',
  })
  if (!ok) return
  acting.value = true
  try {
    const ke = await itsmPortalApi.createKnownError({
      title: detail.value.title,
      symptom: detail.value.description,
      root_cause: detail.value.root_cause,
      workaround: detail.value.workaround,
      problem_id: detail.value.id,
    })
    actionMsg.value = `已知错误草稿 ${ke.known_error_no} 已创建（draft），可前往“已知错误与知识”提交审核`
  } catch (err) {
    actionError.value = itsmErrorText(err, '生成已知错误草稿失败')
  } finally {
    acting.value = false
  }
}

onMounted(() => {
  void loadAll().then(() => {
    const rawRef = Array.isArray(route?.query?.incidentRef) ? route.query.incidentRef[0] : route?.query?.incidentRef
    if (rawRef && canWrite.value) {
      openCreateModal({ incidentRef: String(rawRef), incidentSource: 'major_incident_report' })
    }
  })
})
</script>

<template>
  <div class="itsm-panel pb-panel" data-testid="problem-workbench">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>Problem 问题工作台</h2>
          <span class="bank-card-meta"
            >new → assessing → root_cause_known → change_in_progress → resolved → closed</span
          >
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="pb-refresh-btn" @click="loadAll">刷新</button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="pb-new-btn"
            @click="openCreateModal()"
          >
            新建问题
          </button>
        </div>
      </div>

      <div v-if="forbidden" class="bank-empty" data-testid="pb-forbidden">无权限查看问题工作台（403）</div>
      <div v-else-if="loadError" class="pb-error" role="alert" data-testid="pb-load-error">{{ loadError }}</div>
      <template v-else>
        <p v-if="actionMsg" class="pb-ok" role="status" data-testid="pb-action-msg">{{ actionMsg }}</p>
        <p v-if="actionError" class="pb-error" role="alert" data-testid="pb-action-error">{{ actionError }}</p>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="pb-list-table">
            <thead>
              <tr>
                <th>编号</th>
                <th>标题</th>
                <th>严重度</th>
                <th>状态</th>
                <th>负责人</th>
                <th>关联变更</th>
                <th>重开次数</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="loading">
                <td colspan="8" class="bank-empty">加载中…</td>
              </tr>
              <tr v-else-if="problems.length === 0">
                <td colspan="8" class="bank-empty" data-testid="pb-empty">
                  暂无问题记录（默认安装零数据，可在上方新建）
                </td>
              </tr>
              <tr
                v-for="p in problems"
                :key="p.id"
                :class="{ 'pb-row-active': selectedId === p.id }"
                :data-testid="`pb-row-${p.id}`"
              >
                <td>
                  <code>{{ p.problem_no }}</code>
                </td>
                <td>{{ p.title }}</td>
                <td>{{ p.severity }}</td>
                <td>
                  <span class="bank-badge is-info">{{ STATUS_LABELS[p.status] || p.status }}</span>
                </td>
                <td>{{ p.owner || '—' }}</td>
                <td>{{ p.change_ref || '—' }}</td>
                <td>{{ p.reopen_count }}</td>
                <td>
                  <button
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`pb-open-${p.id}`"
                    @click="loadDetail(p.id)"
                  >
                    工作台
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>

    <div v-if="detailError" class="pb-error" role="alert" data-testid="pb-detail-error">{{ detailError }}</div>

    <template v-if="detail">
      <div class="bank-card" data-testid="pb-detail-card" :data-problem-id="detail.id">
        <div class="bank-card-head">
          <div>
            <h2>{{ detail.problem_no }} · {{ detail.title }}</h2>
            <span class="bank-card-meta"
              >创建人 {{ detail.created_by }} · 负责人 {{ detail.owner || '未指派' }} · 更新于
              {{ fmtTime(detail.updated_at) }}</span
            >
          </div>
          <div class="itsm-actions">
            <button
              v-if="canWrite && nextStatus"
              type="button"
              class="bank-btn is-sm is-primary"
              data-testid="pb-transition-btn"
              @click="openTransitionModal"
            >
              流转至 {{ nextStatus }}
            </button>
            <button
              v-if="canWrite && (detail.status === 'resolved' || detail.status === 'closed')"
              type="button"
              class="bank-btn is-sm is-danger"
              data-testid="pb-reopen-btn"
              @click="openReopenModal"
            >
              重开问题
            </button>
          </div>
        </div>

        <div class="bank-card-body">
          <ol class="pb-flow" data-testid="pb-state-flow">
            <li
              v-for="(st, idx) in PROBLEM_FLOW"
              :key="st"
              class="pb-flow-step"
              :class="{ 'is-current': detail.status === st, 'is-done': idx < PROBLEM_FLOW.indexOf(detail.status) }"
            >
              <span class="pb-flow-idx">{{ idx + 1 }}</span>{{ st }}
            </li>
          </ol>

          <div class="pb-info-grid">
            <div class="pb-box">
              <h3>根因与规避方案</h3>
              <p>
                <strong>根因 root_cause：</strong
                >{{ detail.root_cause || '尚未记录（流转至 root_cause_known 前必填）' }}
              </p>
              <p><strong>规避 workaround：</strong>{{ detail.workaround || '—' }}</p>
              <p><strong>复盘摘要 resolution：</strong>{{ detail.resolution_summary || '—' }}</p>
              <p><strong>描述：</strong>{{ detail.description || '—' }}</p>
            </div>
            <div class="pb-box" data-testid="pb-audit-box">
              <h3>状态与重开审计</h3>
              <p>
                重开次数：<strong data-testid="pb-reopen-count">{{ detail.reopen_count }}</strong>
              </p>
              <p v-if="detail.reopen_reason" class="pb-reopen-audit" data-testid="pb-reopen-reason">
                最近重开原因：{{ detail.reopen_reason }}
              </p>
              <p class="bank-muted">审计 correlation_id：{{ detail.correlation_id }}</p>
              <p class="bank-muted">
                resolved_at：{{ fmtTime(detail.resolved_at) }} · closed_at：{{ fmtTime(detail.closed_at) }}
              </p>
            </div>
          </div>

          <div class="itsm-actions pb-bridge-bar">
            <button
              v-if="canWrite"
              type="button"
              class="bank-btn is-sm"
              :disabled="acting"
              data-testid="pb-make-ke-btn"
              @click="createKnownErrorDraft"
            >
              生成已知错误草稿
            </button>
            <button
              type="button"
              class="bank-btn is-sm"
              data-testid="pb-go-knowledge-btn"
              @click="router.push({ path: '/', query: { tab: 'knowledge' } })"
            >
              前往知识工作区
            </button>
            <span class="bank-muted">解决→知识沉淀→发布审核均走后端真实状态机</span>
          </div>
        </div>
      </div>

      <div class="pb-two-col">
        <div class="bank-card">
          <div class="bank-card-head">
            <h3>关联多事件（{{ incidentLinks.length }}）</h3>
            <button
              v-if="canWrite"
              type="button"
              class="bank-btn is-sm is-primary"
              data-testid="pb-link-inc-btn"
              @click="openLinkModal"
            >
              关联事件
            </button>
          </div>
          <div class="bank-card-body">
            <div class="bank-table-wrap">
              <table class="bank-table" data-testid="pb-incident-table">
                <thead>
                  <tr>
                    <th>来源</th>
                    <th>事件引用</th>
                    <th>证据摘要</th>
                    <th>关联人</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-if="incidentLinks.length === 0">
                    <td colspan="4" class="bank-empty">暂未关联事件</td>
                  </tr>
                  <tr v-for="link in incidentLinks" :key="link.id">
                    <td>{{ link.incident_source }}</td>
                    <td>
                      {{ link.incident_ref
                      }}<span v-if="link.incident_id" class="bank-muted"> (#{{ link.incident_id }})</span>
                    </td>
                    <td class="pb-hash">{{ link.evidence_digest }}</td>
                    <td>{{ link.linked_by }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div class="bank-card">
          <div class="bank-card-head">
            <h3>变更与执行引用</h3>
            <button
              v-if="canWrite"
              type="button"
              class="bank-btn is-sm is-primary"
              data-testid="pb-change-ref-btn"
              @click="openChangeRefModal"
            >
              关联变更/执行
            </button>
          </div>
          <div class="bank-card-body">
            <p>
              <strong>变更引用 change_ref：</strong
              ><span data-testid="pb-change-ref-value">{{ detail.change_ref || '未关联' }}</span>
            </p>
            <p><strong>执行引用 execution_ref：</strong>{{ detail.execution_ref || '—' }}</p>
            <p>
              <strong>执行证据摘要：</strong><span class="pb-hash">{{ detail.execution_evidence_digest || '—' }}</span>
            </p>
          </div>
        </div>
      </div>

      <div class="bank-card">
        <div class="bank-card-head">
          <h3>改进项跟踪（{{ problemImprovements.length }}）</h3>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="pb-new-imp-btn"
            @click="impOpen = true"
          >
            新建改进项
          </button>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="pb-improvement-table">
            <thead>
              <tr>
                <th>编号</th>
                <th>标题</th>
                <th>负责人</th>
                <th>优先级</th>
                <th>状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="problemImprovements.length === 0">
                <td colspan="6" class="bank-empty">暂无改进项</td>
              </tr>
              <tr v-for="imp in problemImprovements" :key="imp.id">
                <td>{{ imp.action_no }}</td>
                <td>{{ imp.title }}</td>
                <td>{{ imp.owner }}</td>
                <td>{{ imp.priority }}</td>
                <td>{{ imp.status }}</td>
                <td>
                  <button
                    v-if="canWrite && (imp.status === 'open' || imp.status === 'in_progress')"
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`pb-imp-advance-${imp.id}`"
                    @click="advanceImprovement(imp)"
                  >
                    {{ imp.status === 'open' ? '开始执行' : '标记完成' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <BaseModal
      v-if="createOpen"
      title="新建问题单（可关联来源事件）"
      width-class="max-w-lg"
      @close="createOpen = false"
    >
      <div class="itsm-form-stack">
        <label>问题标题 *</label>
        <input v-model="createForm.title" class="bank-input" data-testid="pb-create-title" />
        <label>描述 / 影响</label>
        <textarea
          v-model="createForm.description"
          class="bank-textarea"
          rows="2"
          data-testid="pb-create-desc"
        ></textarea>
        <div class="itsm-grid-2">
          <div>
            <label>严重度</label>
            <select v-model="createForm.severity" class="bank-select" data-testid="pb-create-severity">
              <option value="P1">P1</option>
              <option value="P2">P2</option>
              <option value="P3">P3</option>
              <option value="P4">P4</option>
            </select>
          </div>
          <div><label>负责人 owner</label><input v-model="createForm.owner" class="bank-input" /></div>
        </div>
        <label>已知根因（可选）</label>
        <input v-model="createForm.rootCause" class="bank-input" />
        <div class="pb-divider">来源事件关联（可选，填写后创建即关联）</div>
        <label>事件来源</label>
        <select v-model="createForm.incidentSource" class="bank-select" data-testid="pb-create-inc-source">
          <option value="major_incident_report">重大故障报告 major_incident_report</option>
          <option value="obs_incident">可观测事件 obs_incident</option>
          <option value="external">外部事件 external</option>
        </select>
        <label>事件编号或 ID（如 MIR-20261226-XXXXXX）</label>
        <input
          v-model="createForm.incidentRef"
          class="bank-input"
          list="pb-inc-options"
          data-testid="pb-create-inc-ref"
        />
        <datalist id="pb-inc-options">
          <option v-for="inc in majorIncidents" :key="inc.id" :value="inc.incident_code">{{ inc.title }}</option>
        </datalist>
        <p v-if="createError" class="pb-modal-error" role="alert" data-testid="pb-create-error">{{ createError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="createOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="pb-create-submit"
          @click="submitCreate"
        >
          创建问题
        </button>
      </template>
    </BaseModal>

    <BaseModal
      v-if="transOpen && nextStatus"
      :title="`状态流转：${detail?.status} → ${nextStatus}`"
      width-class="max-w-lg"
      @close="transOpen = false"
    >
      <div class="itsm-form-stack">
        <label>根因 root_cause{{ nextStatus === 'root_cause_known' ? ' *' : '' }}</label>
        <textarea
          v-model="transForm.rootCause"
          class="bank-textarea"
          rows="3"
          data-testid="pb-trans-rootcause"
        ></textarea>
        <label>规避方案 workaround</label>
        <textarea v-model="transForm.workaround" class="bank-textarea" rows="2"></textarea>
        <label>复盘/解决摘要 resolution_summary{{ nextStatus === 'resolved' ? ' *' : '' }}</label>
        <textarea
          v-model="transForm.resolutionSummary"
          class="bank-textarea"
          rows="3"
          data-testid="pb-trans-resolution"
        ></textarea>
        <p v-if="transError" class="pb-modal-error" role="alert" data-testid="pb-trans-error">{{ transError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="transOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="pb-trans-submit"
          @click="submitTransition"
        >
          提交服务端流转
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="reopenOpen" title="重开问题单（必填原因并记录审计）" @close="reopenOpen = false">
      <div class="itsm-form-stack">
        <label>重开原因 reason *</label>
        <textarea v-model="reopenReason" class="bank-textarea" rows="3" data-testid="pb-reopen-input"></textarea>
        <p v-if="reopenError" class="pb-modal-error" role="alert" data-testid="pb-reopen-error">{{ reopenError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="reopenOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-danger"
          :disabled="acting"
          data-testid="pb-reopen-submit"
          @click="submitReopen"
        >
          确认重开
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="linkOpen" title="关联事件到当前问题" @close="linkOpen = false">
      <div class="itsm-form-stack">
        <label>事件来源</label>
        <select v-model="linkForm.incidentSource" class="bank-select" data-testid="pb-link-source">
          <option value="major_incident_report">major_incident_report（本域重大故障报告）</option>
          <option value="obs_incident">obs_incident（跨域引用 ID）</option>
          <option value="external">external（外部稳定引用）</option>
        </select>
        <label>事件引用 incident_ref *</label>
        <input v-model="linkForm.incidentRef" class="bank-input" list="pb-link-inc-list" data-testid="pb-link-ref" />
        <datalist id="pb-link-inc-list">
          <option v-for="inc in majorIncidents" :key="inc.id" :value="inc.incident_code">{{ inc.title }}</option>
        </datalist>
        <label>证据摘要 evidence_digest（留空自动生成 SHA-256）</label>
        <input v-model="linkForm.evidenceDigest" class="bank-input" data-testid="pb-link-digest" />
        <p v-if="linkError" class="pb-modal-error" role="alert" data-testid="pb-link-error">{{ linkError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="linkOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="pb-link-submit"
          @click="submitLink"
        >
          保存关联
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="changeRefOpen" title="关联既有变更 / 执行引用" @close="changeRefOpen = false">
      <div class="itsm-form-stack">
        <label>变更引用 change_ref（从既有变更单号选择或输入）</label>
        <input
          v-model="changeRefForm.changeRef"
          class="bank-input"
          list="pb-chg-options"
          data-testid="pb-changeref-input"
        />
        <datalist id="pb-chg-options">
          <option v-for="cr in changes" :key="cr.id" :value="cr.cr_number">
            #{{ cr.id }} {{ cr.title }}（{{ cr.status }}）
          </option>
        </datalist>
        <label>执行引用 execution_ref</label>
        <input v-model="changeRefForm.executionRef" class="bank-input" data-testid="pb-execref-input" />
        <label>证据摘要 evidence_digest（提供 execution_ref 时必填，可自动生成）</label>
        <input v-model="changeRefForm.evidenceDigest" class="bank-input" data-testid="pb-changeref-digest" />
        <button
          type="button"
          class="bank-btn is-sm"
          @click="
            changeRefForm.evidenceDigest = `sha256:${sha256Hex(changeRefForm.executionRef || detail?.problem_no || '')}`
          "
        >
          按引用生成 SHA-256 摘要
        </button>
        <p v-if="changeRefError" class="pb-modal-error" role="alert" data-testid="pb-changeref-error">
          {{ changeRefError }}
        </p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="changeRefOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="pb-changeref-submit"
          @click="submitChangeRef"
        >
          保存引用
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="impOpen" title="新建问题改进项" @close="impOpen = false">
      <div class="itsm-form-stack">
        <label>标题 *</label>
        <input v-model="impForm.title" class="bank-input" data-testid="pb-imp-title" />
        <label>说明</label>
        <textarea v-model="impForm.description" class="bank-textarea" rows="2"></textarea>
        <div class="itsm-grid-2">
          <div><label>负责人</label><input v-model="impForm.owner" class="bank-input" /></div>
          <div>
            <label>优先级</label>
            <select v-model="impForm.priority" class="bank-select">
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
              <option value="critical">critical</option>
            </select>
          </div>
        </div>
        <p v-if="impError" class="pb-modal-error" role="alert">{{ impError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="impOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="pb-imp-submit"
          @click="submitImprovement"
        >
          创建改进项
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
.pb-ok {
  margin: 8px 14px 0;
  padding: 8px 12px;
  background: #f0f7f1;
  color: #1f6b2e;
}
.pb-error,
.pb-modal-error {
  margin: 8px 14px;
  padding: 8px 12px;
  background: #fbeded;
  color: #8e1b1d;
  border: 1px solid #dc4446;
}
.pb-modal-error {
  margin: 0;
}
.pb-row-active {
  background: #fbeded;
}
.pb-flow {
  list-style: none;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0;
  margin: 0 0 14px;
}
.pb-flow-step {
  padding: 6px 10px;
  border: 1px solid #c9cdd2;
  background: #fff;
  font-size: 12px;
}
.pb-flow-step.is-done {
  background: #f0f7f1;
  border-color: #1f6b2e;
  color: #1f6b2e;
}
.pb-flow-step.is-current {
  background: #dc4446;
  border-color: #dc4446;
  color: #fff;
  font-weight: 700;
}
.pb-flow-idx {
  margin-right: 4px;
  font-weight: 700;
}
.pb-info-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.pb-box {
  border: 1px solid #e2e5e9;
  padding: 10px 12px;
}
.pb-box h3 {
  margin: 0 0 8px;
  font-size: 13px;
}
.pb-box p {
  margin: 4px 0;
  font-size: 12px;
}
.pb-reopen-audit {
  color: #7a5600;
  background: #fbf5e6;
  padding: 4px 6px;
}
.pb-bridge-bar {
  margin-top: 12px;
}
.pb-two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.pb-hash {
  font-family: Consolas, monospace;
  font-size: 11px;
  word-break: break-all;
  max-width: 180px;
}
.pb-divider {
  border-top: 1px dashed #c9cdd2;
  padding-top: 6px;
  font-weight: 700;
  font-size: 12px;
}
@media (max-width: 900px) {
  .pb-two-col,
  .pb-info-grid,
  .itsm-grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
