<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Download, FileSpreadsheet, Plus, RefreshCw, Upload } from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import EnvSwitch from '@/components/shared/EnvSwitch.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import EffectiveVariablesPanel from '@/components/variables/EffectiveVariablesPanel.vue'
import VariableExcelModal from '@/components/variables/VariableExcelModal.vue'
import VariableFormModal from '@/components/variables/VariableFormModal.vue'
import VariableTablePanel from '@/components/variables/VariableTablePanel.vue'
import { useLatestRequest } from '@/composables/usePolling'
import {
  deleteVariable,
  downloadVariableExcelTemplate,
  exportVariablesExcel,
  getEffectiveVariables,
  listAppServers,
  listVariables,
  previewVariablesExcelImport,
  type AppVariableItem,
  type BankEnv,
  type BoundServerItem,
  type EffectiveVariableEntry,
  type ExcelImportPreviewResponse,
  type VariableLevel,
  type VariableScopeType,
  type VariableType,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

type EffectiveEntryLike = EffectiveVariableEntry & {
  effective_value?: string
  overridden?: boolean
  override_chain?: string[]
  target_node_id?: number | null
}

const props = defineProps<{
  appId?: number | null
}>()

const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const effectiveAppId = computed(() => props.appId ?? appContext.selectedAppId ?? null)

const varTypeFilter = ref<'all' | VariableType>('all')
const levelFilter = ref<'all' | VariableLevel>('all')
const scopeType = ref<VariableScopeType>('env')
const scopeEnv = ref<BankEnv>(appContext.selectedEnv === 'all' ? 'dev' : appContext.selectedEnv)
const versionRefInput = ref('')
const appliedVersionRef = ref('')
const targetNodeId = ref<number | null>(null)

const variables = ref<AppVariableItem[]>([])
const effectiveEntries = ref<EffectiveEntryLike[]>([])
const boundServers = ref<BoundServerItem[]>([])
const loading = ref(false)
const loadingEffective = ref(false)
const loadError = ref('')
const varsLatest = useLatestRequest()
const effectiveLatest = useLatestRequest()

// Add / Edit Variable Modal
const varModalOpen = ref(false)
const editingVar = ref<AppVariableItem | null>(null)

// Delete Variable Modal
const deletingTarget = ref<AppVariableItem | null>(null)
const deleteReason = ref('')
const deletingVar = ref(false)
const deleteError = ref('')

// Excel Import Preview Modal
const excelFileInputRef = ref<HTMLInputElement | null>(null)
const uploadingPreview = ref(false)
const excelPreview = ref<ExcelImportPreviewResponse | null>(null)

const VAR_TYPE_TABS: Array<{ value: 'all' | VariableType; label: string }> = [
  { value: 'all', label: '全部类型' },
  { value: 'dynamic', label: '动态变量' },
  { value: 'paas', label: 'PaaS 变量' },
  { value: 'non_paas', label: '非 PaaS 变量' },
]

const LEVEL_TABS: Array<{ value: 'all' | VariableLevel; label: string }> = [
  { value: 'all', label: '全部层级' },
  { value: 'common', label: '公共级' },
  { value: 'node', label: '节点级' },
]

const currentScopeRef = computed(() => (scopeType.value === 'env' ? scopeEnv.value : appliedVersionRef.value.trim()))

const canMutateScope = computed(() => {
  if (auth.isAdmin) return true
  const roles = appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  if (scopeType.value === 'env' && (scopeEnv.value === 'preprod' || scopeEnv.value === 'prod')) {
    return roles.includes('ops')
  }
  return roles.includes('dev') || roles.includes('ops')
})

function normalizeEffectiveResponse(raw: unknown): EffectiveEntryLike[] {
  if (Array.isArray(raw)) return raw as EffectiveEntryLike[]
  if (raw && typeof raw === 'object') {
    const obj = raw as { items?: unknown; variables?: unknown }
    if (Array.isArray(obj.items)) return obj.items as EffectiveEntryLike[]
    if (obj.variables && typeof obj.variables === 'object') {
      return Object.values(obj.variables as Record<string, EffectiveEntryLike>)
    }
  }
  return []
}

async function loadServers(): Promise<void> {
  const appId = effectiveAppId.value
  if (!appId) {
    boundServers.value = []
    return
  }
  try {
    boundServers.value = await listAppServers(appId)
  } catch {
    boundServers.value = []
  }
}

async function loadVariablesData(): Promise<void> {
  const appId = effectiveAppId.value
  const token = varsLatest.begin()
  if (!appId) {
    variables.value = []
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const params: Parameters<typeof listVariables>[0] = {
      app_id: appId,
      scope_type: scopeType.value,
      scope_ref: currentScopeRef.value,
    }
    if (varTypeFilter.value !== 'all') params.var_type = varTypeFilter.value
    if (levelFilter.value !== 'all') params.level = levelFilter.value
    if (levelFilter.value === 'node' && targetNodeId.value !== null) {
      params.target_node_id = targetNodeId.value
    }
    const rows = await listVariables(params)
    if (!varsLatest.isCurrent(token)) return
    variables.value = rows
  } catch (err) {
    if (varsLatest.isCurrent(token)) {
      loadError.value = (err as Error).message || '加载变量列表失败'
    }
  } finally {
    if (varsLatest.isCurrent(token)) {
      loading.value = false
    }
  }
}

async function loadEffectiveData(): Promise<void> {
  const appId = effectiveAppId.value
  const token = effectiveLatest.begin()
  if (!appId) {
    effectiveEntries.value = []
    return
  }
  loadingEffective.value = true
  try {
    const res = await getEffectiveVariables({
      app_id: appId,
      env: scopeEnv.value,
      version_ref: scopeType.value === 'version' ? currentScopeRef.value : undefined,
      node_id: targetNodeId.value ?? undefined,
    })
    if (!effectiveLatest.isCurrent(token)) return
    effectiveEntries.value = normalizeEffectiveResponse(res)
  } catch {
    if (effectiveLatest.isCurrent(token)) {
      effectiveEntries.value = []
    }
  } finally {
    if (effectiveLatest.isCurrent(token)) {
      loadingEffective.value = false
    }
  }
}

async function refreshAll(): Promise<void> {
  await Promise.all([loadVariablesData(), loadEffectiveData()])
}

function selectVarType(next: 'all' | VariableType): void {
  varTypeFilter.value = next
  void loadVariablesData()
}

function selectLevel(next: 'all' | VariableLevel): void {
  levelFilter.value = next
  if (next !== 'node') {
    targetNodeId.value = null
  }
  void refreshAll()
}

function selectEnvScope(env: BankEnv): void {
  scopeType.value = 'env'
  scopeEnv.value = env
  appContext.setEnv(env)
  void refreshAll()
}

function switchToVersionScope(): void {
  scopeType.value = 'version'
  appliedVersionRef.value = versionRefInput.value.trim()
  if (appliedVersionRef.value) {
    void refreshAll()
  } else {
    variables.value = []
    effectiveEntries.value = []
  }
}

function applyVersionRef(): void {
  const refVal = versionRefInput.value.trim()
  if (!refVal) {
    ui.notify('请输入版本标识（如 v2.4.0）', 'warning')
    return
  }
  scopeType.value = 'version'
  appliedVersionRef.value = refVal
  void refreshAll()
}

function onNodeFilterChange(): void {
  void refreshAll()
}

function openCreateVariable(): void {
  editingVar.value = null
  varModalOpen.value = true
}

function openEditVariable(item: AppVariableItem): void {
  editingVar.value = item
  varModalOpen.value = true
}

function handleVarSaved(): void {
  varModalOpen.value = false
  void refreshAll()
}

function handleDeleteVariable(item: AppVariableItem): void {
  deletingTarget.value = item
  deleteReason.value = ''
  deleteError.value = ''
}

async function confirmDeleteVariable(): Promise<void> {
  const item = deletingTarget.value
  if (!item || deletingVar.value) return
  deleteError.value = ''
  const reason = deleteReason.value.trim()
  if (item.scope_type === 'env' && item.scope_ref === 'prod' && !reason) {
    deleteError.value = '删除生产环境 (prod) 变量必须填写变更原因'
    return
  }
  deletingVar.value = true
  try {
    await deleteVariable(item.id, reason)
    deletingTarget.value = null
    ui.notify(`已删除变量 ${item.key}`, 'success')
    await refreshAll()
  } catch (err) {
    deleteError.value = (err as Error).message || '删除变量失败'
  } finally {
    deletingVar.value = false
  }
}

async function handleDownloadTemplate(): Promise<void> {
  try {
    await downloadVariableExcelTemplate()
  } catch (err) {
    ui.notify((err as Error).message || '下载模板失败', 'error')
  }
}

async function handleExportExcel(): Promise<void> {
  const appId = effectiveAppId.value
  if (!appId) return
  try {
    await exportVariablesExcel({
      app_id: appId,
      scope_type: scopeType.value,
      scope_ref: currentScopeRef.value,
    })
  } catch (err) {
    ui.notify((err as Error).message || '导出 Excel 失败', 'error')
  }
}

function triggerExcelFileSelect(): void {
  excelFileInputRef.value?.click()
}

async function handleExcelFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  const appId = effectiveAppId.value
  if (!file || !appId) return

  uploadingPreview.value = true
  try {
    const res = await previewVariablesExcelImport(file, {
      app_id: appId,
      scope_type: scopeType.value,
      scope_ref: currentScopeRef.value,
    })
    excelPreview.value = res
  } catch (err) {
    ui.notify((err as Error).message || 'Excel 解析预检失败', 'error')
  } finally {
    uploadingPreview.value = false
    input.value = ''
  }
}

function handleExcelCommitted(): void {
  excelPreview.value = null
  void refreshAll()
}

watch(
  () => appContext.selectedEnv,
  (env) => {
    if (env !== 'all' && env !== scopeEnv.value) {
      scopeEnv.value = env
      if (scopeType.value === 'env') {
        void refreshAll()
      }
    }
  },
)

watch(
  effectiveAppId,
  () => {
    varModalOpen.value = false
    excelPreview.value = null
    deletingTarget.value = null
    variables.value = []
    effectiveEntries.value = []
    void loadServers()
    void refreshAll()
  },
  { immediate: true },
)
</script>

<template>
  <div class="space-y-4">
    <!-- Top Filter & Action Toolbar -->
    <div class="surface-card space-y-3 p-4">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <!-- Scope Type & Env / Version Switcher -->
        <div class="flex flex-wrap items-center gap-2">
          <div class="result-tabs" role="tablist" aria-label="变量作用域">
            <button
              type="button"
              role="tab"
              data-testid="var-scope-env"
              class="result-tab"
              :class="{ 'result-tab-active': scopeType === 'env' }"
              :aria-selected="scopeType === 'env'"
              @click="selectEnvScope(scopeEnv)"
            >
              环境变量
            </button>
            <button
              type="button"
              role="tab"
              data-testid="var-scope-version"
              class="result-tab"
              :class="{ 'result-tab-active': scopeType === 'version' }"
              :aria-selected="scopeType === 'version'"
              @click="switchToVersionScope"
            >
              版本变量
            </button>
          </div>

          <div class="border-l border-line pl-2.5">
            <EnvSwitch
              :model-value="scopeEnv"
              :include-all="false"
              test-id-prefix="var-env"
              aria-label="目标环境"
              @update:model-value="(val) => val !== 'all' && selectEnvScope(val)"
            />
          </div>

          <div v-if="scopeType === 'version'" class="flex items-center gap-1.5 border-l border-line pl-2.5">
            <input
              v-model="versionRefInput"
              type="text"
              data-testid="var-version-ref-input"
              placeholder="输入版本如 v2.4.0"
              class="cyber-input w-36 px-2.5 py-1 text-xs tabular-mono"
              @keyup.enter="applyVersionRef"
            />
            <button
              type="button"
              data-testid="var-version-apply-btn"
              class="btn btn-secondary btn-sm"
              @click="applyVersionRef"
            >
              加载版本
            </button>
          </div>
        </div>

        <!-- Excel & Create Actions -->
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="var-excel-template-btn"
            class="btn btn-secondary btn-sm"
            @click="handleDownloadTemplate"
          >
            <FileSpreadsheet class="h-3.5 w-3.5" />
            <span>下载 Excel 模板</span>
          </button>
          <button
            type="button"
            data-testid="var-excel-export-btn"
            class="btn btn-secondary btn-sm"
            :disabled="!effectiveAppId"
            @click="handleExportExcel"
          >
            <Download class="h-3.5 w-3.5" />
            <span>导出 Excel</span>
          </button>
          <input
            ref="excelFileInputRef"
            type="file"
            accept=".xlsx,.xls"
            data-testid="var-excel-file-input"
            class="hidden"
            @change="handleExcelFileChange"
          />
          <button
            v-if="canMutateScope"
            type="button"
            data-testid="var-excel-import-btn"
            class="btn btn-secondary btn-sm"
            :disabled="uploadingPreview || !effectiveAppId"
            @click="triggerExcelFileSelect"
          >
            <Upload class="h-3.5 w-3.5" />
            <span>{{ uploadingPreview ? '预检中...' : '导入 Excel（预检 Diff）' }}</span>
          </button>
          <button
            v-if="canMutateScope"
            type="button"
            data-testid="var-add-btn"
            class="btn btn-primary btn-sm"
            :disabled="!effectiveAppId"
            @click="openCreateVariable"
          >
            <Plus class="h-3.5 w-3.5" />
            <span>新增变量</span>
          </button>
        </div>
      </div>

      <!-- Dimension Filters: var_type & level -->
      <div class="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-[11px] font-semibold text-ink-subtle">变量分类：</span>
          <button
            v-for="tab in VAR_TYPE_TABS"
            :key="tab.value"
            type="button"
            :data-testid="`var-type-${tab.value}`"
            class="rounded-control border px-2.5 py-1 text-xs font-medium transition-colors"
            :class="
              varTypeFilter === tab.value
                ? 'border-brand-600 bg-brand-600 text-white'
                : 'border-line bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink-strong'
            "
            @click="selectVarType(tab.value)"
          >
            {{ tab.label }}
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <span class="text-[11px] font-semibold text-ink-subtle">粒度层级：</span>
          <button
            v-for="lvl in LEVEL_TABS"
            :key="lvl.value"
            type="button"
            :data-testid="`var-level-${lvl.value}`"
            class="rounded-control border px-2.5 py-1 text-xs font-medium transition-colors"
            :class="
              levelFilter === lvl.value
                ? 'border-brand-600 bg-brand-600 text-white'
                : 'border-line bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink-strong'
            "
            @click="selectLevel(lvl.value)"
          >
            {{ lvl.label }}
          </button>

          <select
            v-if="levelFilter === 'node'"
            v-model="targetNodeId"
            data-testid="var-node-select"
            aria-label="选择目标节点"
            class="cyber-input px-2.5 py-1 text-xs"
            @change="onNodeFilterChange"
          >
            <option :value="null">全部绑定节点</option>
            <option v-for="srv in boundServers" :key="srv.server_id" :value="srv.server_id">
              #{{ srv.server_id }} {{ srv.hostname }} ({{ srv.ip }} · {{ srv.env }})
            </option>
          </select>

          <button type="button" class="btn btn-ghost btn-sm" title="刷新变量" @click="refreshAll">
            <RefreshCw class="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>

    <ErrorBanner :message="loadError" />

    <!-- Main Layout: Variables Table + Effective Override Chain Preview -->
    <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <VariableTablePanel
        :scope-type="scopeType"
        :current-scope-ref="currentScopeRef"
        :variables="variables"
        :loading="loading"
        :can-mutate-scope="canMutateScope"
        @edit="openEditVariable"
        @delete="handleDeleteVariable"
      />

      <EffectiveVariablesPanel :scope-env="scopeEnv" :entries="effectiveEntries" :loading="loadingEffective" />
    </div>

    <VariableFormModal
      v-if="varModalOpen && effectiveAppId"
      :app-id="effectiveAppId"
      :scope-type="scopeType"
      :scope-ref="currentScopeRef"
      :editing-var="editingVar"
      :bound-servers="boundServers"
      :default-var-type="varTypeFilter === 'all' ? 'paas' : varTypeFilter"
      :default-level="levelFilter === 'node' ? 'node' : 'common'"
      :default-node-id="targetNodeId ?? boundServers[0]?.server_id ?? ''"
      @close="varModalOpen = false"
      @saved="handleVarSaved"
    />

    <VariableExcelModal
      v-if="excelPreview"
      :preview="excelPreview"
      @close="excelPreview = null"
      @committed="handleExcelCommitted"
    />

    <!-- Delete Variable Confirmation Modal -->
    <BaseModal
      v-if="deletingTarget"
      title="删除分层变量确认"
      width-class="max-w-md"
      :danger="true"
      :close-on-overlay="false"
      @close="deletingTarget = null"
    >
      <div class="space-y-3 text-ink">
        <p class="text-xs text-ink-muted">
          即将删除变量
          <span class="tabular-mono font-semibold text-ink-strong">{{ deletingTarget.key }}</span> （作用域：<span
            class="tabular-mono"
            >{{ deletingTarget.scope_type }}:{{ deletingTarget.scope_ref }}</span
          >）。
        </p>
        <ErrorBanner :message="deleteError" />
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">
            删除原因 {{ deletingTarget.scope_type === 'env' && deletingTarget.scope_ref === 'prod' ? '*' : '(可选)' }}
          </label>
          <input
            v-model="deleteReason"
            type="text"
            data-testid="delete-var-reason-input"
            placeholder="请填写本次删除变更理由（生产环境必填）"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="deletingTarget = null">取消</button>
        <button
          type="button"
          data-testid="confirm-delete-var-btn"
          class="btn btn-danger btn-sm"
          :disabled="
            deletingVar ||
            (deletingTarget.scope_type === 'env' && deletingTarget.scope_ref === 'prod' && !deleteReason.trim())
          "
          @click="confirmDeleteVariable"
        >
          {{ deletingVar ? '删除中...' : '确认删除' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>
