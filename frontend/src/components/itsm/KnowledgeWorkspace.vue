<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  itsmPortalApi,
  type KnowledgeArticleRecord,
  type KnowledgeStatus,
  type KnownErrorRecord,
} from '@/api/itsmPortal'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { itsmErrorText } from '@/utils/itsmWorkbench'

const STATUS_LABELS: Record<KnowledgeStatus, string> = {
  draft: '草稿',
  in_review: '审核中',
  published: '已发布',
  retired: '已退役',
}

type KbSubTab = 'ke' | 'kb'

const auth = useAuthStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()

const canWrite = computed(() => auth.can('operator'))
const subTab = ref<KbSubTab>('ke')
const loading = ref(false)
const acting = ref(false)
const loadError = ref('')
const actionError = ref('')
const actionMsg = ref('')

const knownErrors = ref<KnownErrorRecord[]>([])
const articles = ref<KnowledgeArticleRecord[]>([])
const statusFilter = ref<string>('all')

const selectedKe = ref<KnownErrorRecord | null>(null)
const selectedKb = ref<KnowledgeArticleRecord | null>(null)

const filteredKe = computed(() =>
  statusFilter.value === 'all' ? knownErrors.value : knownErrors.value.filter((k) => k.status === statusFilter.value),
)
const filteredKb = computed(() =>
  statusFilter.value === 'all' ? articles.value : articles.value.filter((k) => k.status === statusFilter.value),
)

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [keRes, kbRes] = await Promise.all([itsmPortalApi.listKnownErrors(), itsmPortalApi.listKnowledge()])
    knownErrors.value = keRes.items || []
    articles.value = kbRes.items || []
    if (selectedKe.value) {
      selectedKe.value = knownErrors.value.find((k) => k.id === selectedKe.value?.id) || null
    }
    if (selectedKb.value) {
      selectedKb.value = articles.value.find((k) => k.id === selectedKb.value?.id) || null
    }
  } catch (err) {
    loadError.value = itsmErrorText(err, '知识工作区加载失败')
  } finally {
    loading.value = false
  }
}

function openWorkflowInstance(id: number | null) {
  if (!id) return
  void router.push({ path: '/', query: { tab: 'workflow', instance: String(id) } })
}

async function submitReview(kind: 'ke' | 'kb', id: number) {
  actionError.value = ''
  actionMsg.value = ''
  const ok = await ui.confirmDialog({
    title: '提交审核（工作流引擎驱动）',
    message: '提交后将启动真实工作流审核实例并进入 in_review 状态。审核人须为非发起人且具备对应角色。是否继续？',
    confirmText: '提交审核',
  })
  if (!ok) return
  acting.value = true
  try {
    const updated =
      kind === 'ke' ? await itsmPortalApi.submitKnownErrorReview(id) : await itsmPortalApi.submitKnowledgeReview(id)
    actionMsg.value = `已提交工作流审核（实例 #${updated.workflow_instance_id ?? '待生成'}），当前服务器状态：${STATUS_LABELS[updated.status] || updated.status}`
    await loadAll()
  } catch (err) {
    // Fail-closed: definition missing or engine unavailable -> surface exact server error, never fake status.
    actionError.value = itsmErrorText(err, '提交审核失败（fail-closed）')
    await loadAll()
  } finally {
    acting.value = false
  }
}

const retireOpen = ref(false)
const retireReason = ref('')
const retireError = ref('')
const retireTarget = ref<{ kind: 'ke' | 'kb'; id: number; no: string } | null>(null)

function openRetire(kind: 'ke' | 'kb', id: number, no: string) {
  retireTarget.value = { kind, id, no }
  retireReason.value = ''
  retireError.value = ''
  retireOpen.value = true
}

async function submitRetire() {
  retireError.value = ''
  if (!retireTarget.value) return
  if (!retireReason.value.trim()) {
    retireError.value = '退役必须填写原因（reason）。'
    return
  }
  const t = retireTarget.value
  const ok = await ui.confirmDialog({
    title: '申请退役',
    message: `对 ${t.no} 发起退役流程（需工作流审批通过后方可退役）。`,
    confirmText: '提交退役申请',
    danger: true,
  })
  if (!ok) return
  acting.value = true
  try {
    const updated =
      t.kind === 'ke'
        ? await itsmPortalApi.retireKnownError(t.id, retireReason.value.trim())
        : await itsmPortalApi.retireKnowledge(t.id, retireReason.value.trim())
    retireOpen.value = false
    actionMsg.value = `服务器已受理退役申请，当前状态：${STATUS_LABELS[updated.status] || updated.status}`
    await loadAll()
  } catch (err) {
    retireError.value = itsmErrorText(err, '退役申请失败')
  } finally {
    acting.value = false
  }
}

const createOpen = ref(false)
const createError = ref('')
const createForm = reactive({
  title: '',
  symptom: '',
  rootCause: '',
  workaround: '',
  summary: '',
  category: 'general',
  content: '',
  problemId: '',
})

function openCreateModal(kind: KbSubTab) {
  subTab.value = kind
  createError.value = ''
  createOpen.value = true
}

async function submitCreate() {
  createError.value = ''
  if (!createForm.title.trim()) {
    createError.value = '标题不能为空。'
    return
  }
  acting.value = true
  try {
    if (subTab.value === 'ke') {
      await itsmPortalApi.createKnownError({
        title: createForm.title.trim(),
        symptom: createForm.symptom.trim(),
        root_cause: createForm.rootCause.trim(),
        workaround: createForm.workaround.trim(),
        problem_id: createForm.problemId.trim() ? Number(createForm.problemId) : undefined,
      })
      actionMsg.value = '已知错误草稿已创建（draft）'
    } else {
      if (!createForm.content.trim()) {
        createError.value = '知识正文 content 不能为空。'
        acting.value = false
        return
      }
      await itsmPortalApi.createKnowledge({
        title: createForm.title.trim(),
        summary: createForm.summary.trim(),
        category: createForm.category.trim() || 'general',
        content: createForm.content.trim(),
        author: auth.user?.username || '',
      })
      actionMsg.value = '知识文章草稿已创建（draft）'
    }
    createOpen.value = false
    createForm.title = ''
    createForm.content = ''
    createForm.symptom = ''
    createForm.rootCause = ''
    createForm.workaround = ''
    createForm.summary = ''
    createForm.problemId = ''
    await loadAll()
  } catch (err) {
    createError.value = itsmErrorText(err, '创建草稿失败')
  } finally {
    acting.value = false
  }
}

function fmtTime(raw: string | null | undefined): string {
  return raw ? raw.replace('T', ' ').replace('Z', ' UTC') : '—'
}

onMounted(() => {
  void loadAll().then(() => {
    const qTab = route?.query?.sub
    if (qTab === 'kb') subTab.value = 'kb'
  })
})
</script>

<template>
  <div class="itsm-panel kw-panel" data-testid="knowledge-workspace">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>已知错误与知识工作区</h2>
          <span class="bank-card-meta"
            >draft → in_review → published → retired · 发布与退役均经真实工作流审核 · 发布态只读快照</span
          >
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="kw-refresh-btn" @click="loadAll">刷新</button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="kw-new-ke-btn"
            @click="openCreateModal('ke')"
          >
            新建已知错误
          </button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="kw-new-kb-btn"
            @click="openCreateModal('kb')"
          >
            新建知识文章
          </button>
        </div>
      </div>

      <div class="kw-tabs" role="tablist" aria-label="知识与已知错误子页签">
        <button
          type="button"
          role="tab"
          class="kw-tab"
          :class="{ 'is-active': subTab === 'ke' }"
          :aria-selected="subTab === 'ke'"
          data-testid="kw-tab-ke"
          @click="subTab = 'ke'"
        >
          已知错误 KnownError ({{ knownErrors.length }})
        </button>
        <button
          type="button"
          role="tab"
          class="kw-tab"
          :class="{ 'is-active': subTab === 'kb' }"
          :aria-selected="subTab === 'kb'"
          data-testid="kw-tab-kb"
          @click="subTab = 'kb'"
        >
          知识库 Knowledge ({{ articles.length }})
        </button>
        <select v-model="statusFilter" class="bank-select kw-filter" aria-label="状态筛选">
          <option value="all">全部状态</option>
          <option value="draft">draft 草稿</option>
          <option value="in_review">in_review 审核中</option>
          <option value="published">published 已发布</option>
          <option value="retired">retired 已退役</option>
        </select>
      </div>

      <p v-if="actionMsg" class="kw-ok" role="status" data-testid="kw-action-msg">{{ actionMsg }}</p>
      <p v-if="actionError" class="kw-error" role="alert" data-testid="kw-action-error">{{ actionError }}</p>
      <p v-if="loadError" class="kw-error" role="alert" data-testid="kw-load-error">{{ loadError }}</p>

      <div v-if="loading" class="bank-empty">加载中…</div>
      <div v-else-if="subTab === 'ke'" class="bank-table-wrap">
        <table class="bank-table" data-testid="kw-ke-table">
          <thead>
            <tr>
              <th>编号 / 标题</th>
              <th>根因 / 规避</th>
              <th>状态</th>
              <th>审核实例</th>
              <th>发布时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="filteredKe.length === 0">
              <td colspan="6" class="bank-empty">暂无已知错误记录</td>
            </tr>
            <tr v-for="ke in filteredKe" :key="ke.id" :data-testid="`kw-ke-row-${ke.id}`">
              <td>
                <strong>{{ ke.known_error_no }}</strong>
                <div>{{ ke.title }}</div>
              </td>
              <td class="kw-wrap-cell">
                {{ ke.root_cause || '—' }}
                <div class="bank-muted">规避：{{ ke.workaround || '—' }}</div>
              </td>
              <td>
                <span
                  class="bank-badge"
                  :class="ke.status === 'published' ? 'is-ok' : ke.status === 'draft' ? 'is-info' : 'is-warn'"
                  >{{ STATUS_LABELS[ke.status] }} ({{ ke.status }})</span
                >
                <div v-if="ke.retire_reason" class="bank-muted">退役原因：{{ ke.retire_reason }}</div>
              </td>
              <td>
                <button
                  v-if="ke.workflow_instance_id"
                  type="button"
                  class="bank-btn is-sm"
                  @click="openWorkflowInstance(ke.workflow_instance_id)"
                >
                  实例 #{{ ke.workflow_instance_id }}
                </button>
                <span v-else>—</span>
              </td>
              <td>{{ fmtTime(ke.published_at) }}</td>
              <td class="itsm-actions">
                <button type="button" class="bank-btn is-sm" @click="selectedKe = selectedKe?.id === ke.id ? null : ke">
                  详情
                </button>
                <button
                  v-if="canWrite && ke.status === 'draft'"
                  type="button"
                  class="bank-btn is-sm is-primary"
                  :disabled="acting"
                  :data-testid="`kw-ke-submit-${ke.id}`"
                  @click="submitReview('ke', ke.id)"
                >
                  提交审核
                </button>
                <button
                  v-if="canWrite && ke.status === 'published'"
                  type="button"
                  class="bank-btn is-sm is-danger"
                  :data-testid="`kw-ke-retire-${ke.id}`"
                  @click="openRetire('ke', ke.id, ke.known_error_no)"
                >
                  申请退役
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-else-if="!loading" class="bank-table-wrap">
        <table class="bank-table" data-testid="kw-kb-table">
          <thead>
            <tr>
              <th>编号 / 标题</th>
              <th>分类</th>
              <th>状态</th>
              <th>审核实例</th>
              <th>作者 / 审核人</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="filteredKb.length === 0">
              <td colspan="6" class="bank-empty">暂无知识文章</td>
            </tr>
            <tr v-for="kb in filteredKb" :key="kb.id" :data-testid="`kw-kb-row-${kb.id}`">
              <td>
                <strong>{{ kb.article_no }}</strong>
                <div>{{ kb.title }}</div>
              </td>
              <td>{{ kb.category }}</td>
              <td>
                <span
                  class="bank-badge"
                  :class="kb.status === 'published' ? 'is-ok' : kb.status === 'draft' ? 'is-info' : 'is-warn'"
                  >{{ STATUS_LABELS[kb.status] }} ({{ kb.status }})</span
                >
                <div v-if="kb.retire_reason" class="bank-muted">退役原因：{{ kb.retire_reason }}</div>
              </td>
              <td>
                <button
                  v-if="kb.workflow_instance_id"
                  type="button"
                  class="bank-btn is-sm"
                  @click="openWorkflowInstance(kb.workflow_instance_id)"
                >
                  实例 #{{ kb.workflow_instance_id }}
                </button>
                <span v-else>—</span>
              </td>
              <td>{{ kb.author || '—' }} / {{ kb.reviewer || '—' }}</td>
              <td class="itsm-actions">
                <button
                  type="button"
                  class="bank-btn is-sm"
                  :data-testid="`kw-kb-read-${kb.id}`"
                  @click="selectedKb = selectedKb?.id === kb.id ? null : kb"
                >
                  阅读
                </button>
                <button
                  v-if="canWrite && kb.status === 'draft'"
                  type="button"
                  class="bank-btn is-sm is-primary"
                  :disabled="acting"
                  :data-testid="`kw-kb-submit-${kb.id}`"
                  @click="submitReview('kb', kb.id)"
                >
                  提交审核
                </button>
                <button
                  v-if="canWrite && kb.status === 'published'"
                  type="button"
                  class="bank-btn is-sm is-danger"
                  :data-testid="`kw-kb-retire-${kb.id}`"
                  @click="openRetire('kb', kb.id, kb.article_no)"
                >
                  申请退役
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="selectedKe" class="bank-card" data-testid="kw-ke-detail">
      <div class="bank-card-head">
        <h3>{{ selectedKe.known_error_no }} · {{ selectedKe.title }}</h3>
        <button type="button" class="bank-btn is-sm" @click="selectedKe = null">关闭</button>
      </div>
      <div class="bank-card-body">
        <div v-if="selectedKe.status === 'published'" class="kw-snapshot-banner">
          已发布只读快照 · 发布时间 {{ fmtTime(selectedKe.published_at) }} · 审核人 {{ selectedKe.reviewed_by || '—' }}
        </div>
        <p><strong>现象：</strong>{{ selectedKe.symptom || '—' }}</p>
        <p><strong>根因：</strong>{{ selectedKe.root_cause || '—' }}</p>
        <p><strong>规避方案：</strong>{{ selectedKe.workaround || '—' }}</p>
      </div>
    </div>

    <div v-if="selectedKb" class="bank-card" data-testid="kw-kb-detail">
      <div class="bank-card-head">
        <h3>{{ selectedKb.article_no }} · {{ selectedKb.title }}</h3>
        <button type="button" class="bank-btn is-sm" @click="selectedKb = null">关闭</button>
      </div>
      <div class="bank-card-body">
        <div v-if="selectedKb.status === 'published'" class="kw-snapshot-banner" data-testid="kw-published-readonly">
          已发布只读快照 · 发布时间 {{ fmtTime(selectedKb.published_at) }} · 审核人 {{ selectedKb.reviewer || '—' }} ·
          不可直接编辑
        </div>
        <p class="bank-muted">{{ selectedKb.summary }}</p>
        <pre class="kw-content-pre">{{ selectedKb.content }}</pre>
      </div>
    </div>

    <BaseModal
      v-if="createOpen"
      :title="subTab === 'ke' ? '新建已知错误草稿' : '新建知识文章草稿'"
      width-class="max-w-lg"
      @close="createOpen = false"
    >
      <div class="itsm-form-stack">
        <label>标题 *</label>
        <input v-model="createForm.title" class="bank-input" data-testid="kw-create-title" />
        <template v-if="subTab === 'ke'">
          <label>现象 symptom</label>
          <textarea v-model="createForm.symptom" class="bank-textarea" rows="2"></textarea>
          <label>根因 root_cause</label>
          <textarea v-model="createForm.rootCause" class="bank-textarea" rows="2"></textarea>
          <label>规避方案 workaround</label>
          <textarea v-model="createForm.workaround" class="bank-textarea" rows="2"></textarea>
          <label>关联问题数字 ID（可选）</label>
          <input v-model="createForm.problemId" type="number" min="1" class="bank-input" />
        </template>
        <template v-else>
          <label>摘要 summary</label>
          <input v-model="createForm.summary" class="bank-input" />
          <label>分类 category</label>
          <input v-model="createForm.category" class="bank-input" />
          <label>正文 content *</label>
          <textarea
            v-model="createForm.content"
            class="bank-textarea"
            rows="5"
            data-testid="kw-create-content"
          ></textarea>
        </template>
        <p v-if="createError" class="kw-modal-error" role="alert" data-testid="kw-create-error">{{ createError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="createOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="kw-create-submit"
          @click="submitCreate"
        >
          创建草稿
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="retireOpen" title="申请退役（工作流审批）" @close="retireOpen = false">
      <div class="itsm-form-stack">
        <label>退役原因 reason *</label>
        <textarea v-model="retireReason" class="bank-textarea" rows="3" data-testid="kw-retire-input"></textarea>
        <p v-if="retireError" class="kw-modal-error" role="alert" data-testid="kw-retire-error">{{ retireError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="retireOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-danger"
          :disabled="acting"
          data-testid="kw-retire-submit"
          @click="submitRetire"
        >
          提交退役审核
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
.kw-tabs {
  display: flex;
  gap: 6px;
  align-items: center;
  flex-wrap: wrap;
  padding: 8px 14px 0;
  border-bottom: 1px solid #e2e5e9;
}
.kw-tab {
  border: 1px solid transparent;
  border-bottom: none;
  background: transparent;
  padding: 8px 12px;
  cursor: pointer;
  font-size: 13px;
}
.kw-tab.is-active {
  background: #fff;
  border-color: #dc4446;
  color: #8e1b1d;
  font-weight: 700;
}
.kw-filter {
  margin-left: auto;
  margin-bottom: 6px;
}
.kw-ok {
  margin: 8px 14px 0;
  padding: 8px 12px;
  background: #f0f7f1;
  color: #1f6b2e;
}
.kw-error,
.kw-modal-error {
  margin: 8px 14px;
  padding: 8px 12px;
  background: #fbeded;
  color: #8e1b1d;
  border: 1px solid #dc4446;
}
.kw-modal-error {
  margin: 0;
}
.kw-wrap-cell {
  max-width: 280px;
  word-break: break-word;
}
.kw-snapshot-banner {
  background: #f0f7f1;
  border: 1px solid #1f6b2e;
  color: #1f6b2e;
  padding: 6px 10px;
  margin-bottom: 10px;
}
.kw-content-pre {
  white-space: pre-wrap;
  word-break: break-word;
  background: #fafafa;
  border: 1px solid #e2e5e9;
  padding: 10px;
  font-family: inherit;
  font-size: 12px;
}
</style>
