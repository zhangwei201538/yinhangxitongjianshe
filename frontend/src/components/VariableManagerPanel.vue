<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  Download,
  Edit3,
  FileSpreadsheet,
  Layers,
  Lock,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useLatestRequest } from '@/composables/usePolling'
import {
  commitVariablesExcelImport,
  createVariable,
  deleteVariable,
  downloadVariableExcelTemplate,
  exportVariablesExcel,
  getEffectiveVariables,
  listAppServers,
  listVariables,
  previewVariablesExcelImport,
  updateVariable,
  type AppVariableItem,
  type BankEnv,
  type BoundServerItem,
  type EffectiveVariableEntry,
  type ExcelImportPreviewResponse,
  type ExcelPreviewRow,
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

type PreviewRowLike = ExcelPreviewRow & {
  row_num?: number
  error?: string | null
  target_node_id?: number | null
  paas_group?: string
  is_secret?: boolean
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
const scopeEnv = ref<BankEnv>(appContext.selectedEnv || 'dev')
const versionRefInput = ref('v1.0.0')
const appliedVersionRef = ref('v1.0.0')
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
const savingVar = ref(false)
const varFormError = ref('')
const varForm = reactive<{
  key: string
  value: string
  var_type: VariableType
  level: VariableLevel
  target_node_id: number | ''
  paas_group: string
  is_secret: boolean
  description: string
  change_reason: string
}>({
  key: '',
  value: '',
  var_type: 'paas',
  level: 'common',
  target_node_id: '',
  paas_group: '',
  is_secret: false,
  description: '',
  change_reason: '',
})

// Excel Import Preview Modal
const excelFileInputRef = ref<HTMLInputElement | null>(null)
const uploadingPreview = ref(false)
const excelPreview = ref<ExcelImportPreviewResponse | null>(null)
const excelCommitReason = ref('')
const excelIgnoreErrors = ref(false)
const committingExcel = ref(false)
const excelCommitError = ref('')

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

const ENV_TABS: Array<{ value: BankEnv; label: string; pillClass: string }> = [
  { value: 'dev', label: 'DEV', pillClass: 'env-pill-dev' },
  { value: 'preprod', label: 'PREPROD', pillClass: 'env-pill-preprod' },
  { value: 'prod', label: 'PROD', pillClass: 'env-pill-prod' },
]

const currentScopeRef = computed(() =>
  scopeType.value === 'env' ? scopeEnv.value : appliedVersionRef.value.trim() || 'v1.0.0',
)

const canMutateScope = computed(() => {
  if (auth.isAdmin) return true
  const roles = appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  if (scopeType.value === 'env' && (scopeEnv.value === 'preprod' || scopeEnv.value === 'prod')) {
    return roles.includes('ops')
  }
  return roles.includes('dev') || roles.includes('ops')
})

function varTypeLabel(vt: string): string {
  if (vt === 'dynamic') return '动态变量'
  if (vt === 'paas') return 'PaaS 变量'
  if (vt === 'non_paas') return '非 PaaS 变量'
  return vt
}

function varTypeTone(vt: string): 'info' | 'success' | 'warning' | 'neutral' {
  if (vt === 'dynamic') return 'info'
  if (vt === 'paas') return 'success'
  if (vt === 'non_paas') return 'warning'
  return 'neutral'
}

function sourceLayerLabel(layer: string): string {
  if (layer === 'version_node') return '版本-节点级'
  if (layer === 'version_common') return '版本-公共级'
  if (layer === 'env_node') return '环境-节点级'
  if (layer === 'env_common') return '环境-公共级'
  return layer
}

function previewActionMeta(action: string): { label: string; tone: 'success' | 'info' | 'neutral' | 'danger' } {
  if (action === 'add') return { label: '新增', tone: 'success' }
  if (action === 'update') return { label: '修改', tone: 'info' }
  if (action === 'skip') return { label: '跳过', tone: 'neutral' }
  return { label: '报错', tone: 'danger' }
}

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
  void refreshAll()
}

function switchToVersionScope(): void {
  scopeType.value = 'version'
  if (!versionRefInput.value.trim()) {
    versionRefInput.value = 'v1.0.0'
  }
  appliedVersionRef.value = versionRefInput.value.trim()
  void refreshAll()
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
  varFormError.value = ''
  varForm.key = ''
  varForm.value = ''
  varForm.var_type = varTypeFilter.value === 'all' ? 'paas' : varTypeFilter.value
  varForm.level = levelFilter.value === 'node' ? 'node' : 'common'
  varForm.target_node_id = targetNodeId.value ?? boundServers.value[0]?.server_id ?? ''
  varForm.paas_group = ''
  varForm.is_secret = false
  varForm.description = ''
  varForm.change_reason = ''
  varModalOpen.value = true
}

function openEditVariable(item: AppVariableItem): void {
  editingVar.value = item
  varFormError.value = ''
  varForm.key = item.key
  varForm.value = item.value
  varForm.var_type = item.var_type
  varForm.level = item.level
  varForm.target_node_id = item.target_node_id ?? ''
  varForm.paas_group = item.paas_group || ''
  varForm.is_secret = item.is_secret
  varForm.description = item.description || ''
  varForm.change_reason = ''
  varModalOpen.value = true
}

async function submitVariable(): Promise<void> {
  const appId = effectiveAppId.value
  if (!appId) return
  varFormError.value = ''
  if (!varForm.key.trim()) {
    varFormError.value = '请输入变量 Key'
    return
  }
  if (varForm.level === 'node' && !varForm.target_node_id) {
    varFormError.value = '节点级变量必须选择或输入目标节点 ID'
    return
  }
  if (editingVar.value?.is_secret && !varForm.is_secret && (!varForm.value || varForm.value === '***MASKED***')) {
    varFormError.value = '取消敏感变量标记时必须提供新的明文值，不可保留 ***MASKED***'
    return
  }
  if (scopeType.value === 'env' && scopeEnv.value === 'prod' && !varForm.change_reason.trim()) {
    varFormError.value = '修改生产环境 (prod) 变量必须填写变更原因'
    return
  }

  savingVar.value = true
  try {
    if (editingVar.value) {
      await updateVariable(editingVar.value.id, {
        var_type: varForm.var_type,
        paas_group: varForm.paas_group.trim(),
        value: varForm.value,
        is_secret: varForm.is_secret,
        description: varForm.description.trim(),
        change_reason: varForm.change_reason.trim(),
      })
      ui.notify(`变量 ${editingVar.value.key} 已更新`, 'success')
    } else {
      await createVariable({
        app_id: appId,
        var_type: varForm.var_type,
        level: varForm.level,
        target_node_id: varForm.level === 'node' ? Number(varForm.target_node_id) : null,
        paas_group: varForm.paas_group.trim(),
        scope_type: scopeType.value,
        scope_ref: currentScopeRef.value,
        key: varForm.key.trim(),
        value: varForm.value,
        is_secret: varForm.is_secret,
        description: varForm.description.trim(),
        change_reason: varForm.change_reason.trim(),
      })
      ui.notify(`变量 ${varForm.key.trim()} 已添加`, 'success')
    }
    varModalOpen.value = false
    await refreshAll()
  } catch (err) {
    varFormError.value = (err as Error).message || '保存变量失败'
  } finally {
    savingVar.value = false
  }
}

async function handleDeleteVariable(item: AppVariableItem): Promise<void> {
  const ok = await ui.confirmDialog({
    title: '删除分层变量',
    message: `确认删除变量「${item.key}」(${item.scope_type}:${item.scope_ref})？生产环境变量删除将写入审计日志。`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  try {
    await deleteVariable(item.id, '控制台删除变量')
    ui.notify(`已删除变量 ${item.key}`, 'success')
    await refreshAll()
  } catch (err) {
    ui.notify((err as Error).message || '删除变量失败', 'error')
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
  excelCommitError.value = ''
  try {
    const res = await previewVariablesExcelImport(file, {
      app_id: appId,
      scope_type: scopeType.value,
      scope_ref: currentScopeRef.value,
    })
    excelPreview.value = res
    excelCommitReason.value = ''
    excelIgnoreErrors.value = false
  } catch (err) {
    ui.notify((err as Error).message || 'Excel 解析预检失败', 'error')
  } finally {
    uploadingPreview.value = false
    input.value = ''
  }
}

async function handleCommitExcel(): Promise<void> {
  if (!excelPreview.value || committingExcel.value) return
  excelCommitError.value = ''
  if (
    excelPreview.value.scope_type === 'env' &&
    excelPreview.value.scope_ref === 'prod' &&
    !excelCommitReason.value.trim()
  ) {
    excelCommitError.value = '生产环境 (prod) 批量导入必须填写变更原因'
    return
  }
  committingExcel.value = true
  try {
    const res = await commitVariablesExcelImport({
      preview_token: excelPreview.value.preview_token,
      change_reason: excelCommitReason.value.trim(),
      ignore_errors: excelIgnoreErrors.value,
    })
    ui.notify(
      `Excel 导入成功：新增 ${res.added_count} 条，更新 ${res.updated_count} 条，跳过 ${res.skipped_count} 条`,
      'success',
    )
    excelPreview.value = null
    await refreshAll()
  } catch (err) {
    excelCommitError.value = (err as Error).message || '确认导入失败'
  } finally {
    committingExcel.value = false
  }
}

function previewRowNumber(row: PreviewRowLike): number {
  return row.row_num ?? row.row_number
}

function previewRowMessage(row: PreviewRowLike): string {
  return row.error ?? row.message ?? ''
}

watch(
  effectiveAppId,
  () => {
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

          <div class="flex items-center gap-1.5 border-l border-line pl-2.5" role="group" aria-label="目标环境">
            <button
              v-for="envItem in ENV_TABS"
              :key="envItem.value"
              type="button"
              :data-testid="`var-env-${envItem.value}`"
              class="env-pill cursor-pointer"
              :class="
                scopeEnv === envItem.value
                  ? `${envItem.pillClass} ring-1 ring-current`
                  : 'border-line bg-surface-raised text-ink-subtle opacity-75 hover:opacity-100'
              "
              @click="selectEnvScope(envItem.value)"
            >
              {{ envItem.label }}
            </button>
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

    <div
      v-if="loadError"
      role="alert"
      class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
    >
      {{ loadError }}
    </div>

    <!-- Main Layout: Variables Table + Effective Override Chain Preview -->
    <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <!-- Variables Table -->
      <div class="table-shell xl:col-span-7">
        <div class="flex items-center justify-between border-b border-line bg-surface-raised px-4 py-2.5">
          <div>
            <h3 class="text-xs font-semibold text-ink-strong">
              分层变量清单 ·
              <span class="tabular-mono text-ink-brand">{{ scopeType }}:{{ currentScopeRef }}</span>
            </h3>
            <p class="text-[11px] text-ink-subtle">敏感变量统一脱敏为 ***MASKED***，导出/导入均保持加密态</p>
          </div>
          <span class="tabular-mono text-[11px] text-ink-subtle">共 {{ variables.length }} 项</span>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-3 py-2 font-semibold">变量 Key / 分组</th>
                <th class="px-3 py-2 font-semibold">变量值</th>
                <th class="px-3 py-2 font-semibold">类型 / 层级</th>
                <th class="px-3 py-2 font-semibold">更新信息</th>
                <th class="px-3 py-2 text-right font-semibold">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="loading && variables.length === 0">
                <td colspan="5" class="px-4 py-8 text-center text-ink-subtle">正在加载分层变量...</td>
              </tr>
              <tr v-else-if="variables.length === 0">
                <td colspan="5" class="px-4 py-8 text-center text-ink-subtle">
                  当前筛选条件下暂无变量定义，可点击「新增变量」或通过 Excel 批量导入。
                </td>
              </tr>
              <tr v-for="item in variables" :key="item.id" class="hover:bg-surface-hover/60">
                <td class="px-3 py-2.5">
                  <div class="flex items-center gap-1.5">
                    <Lock v-if="item.is_secret" class="h-3 w-3 shrink-0 text-status-warning" />
                    <span class="tabular-mono font-semibold text-ink-strong">{{ item.key }}</span>
                  </div>
                  <div v-if="item.paas_group || item.description" class="mt-0.5 text-[11px] text-ink-subtle">
                    <span v-if="item.paas_group" class="code-inline mr-1">{{ item.paas_group }}</span>
                    <span>{{ item.description }}</span>
                  </div>
                </td>
                <td class="max-w-[200px] px-3 py-2.5">
                  <code
                    class="tabular-mono break-all rounded px-1.5 py-0.5 text-[11px]"
                    :class="item.is_secret ? 'bg-amber-500/10 text-status-warning' : 'bg-surface-raised text-ink'"
                  >
                    {{ item.value }}
                  </code>
                </td>
                <td class="px-3 py-2.5">
                  <div class="flex flex-wrap items-center gap-1">
                    <StatusBadge :tone="varTypeTone(item.var_type)" :label="varTypeLabel(item.var_type)" />
                    <span class="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                      {{ item.level === 'node' ? `节点级 #${item.target_node_id}` : '公共级' }}
                    </span>
                  </div>
                </td>
                <td class="px-3 py-2.5 text-[11px] text-ink-muted">
                  <div>{{ item.updated_by || '—' }}</div>
                </td>
                <td class="whitespace-nowrap px-3 py-2.5 text-right">
                  <template v-if="canMutateScope">
                    <button
                      type="button"
                      class="btn btn-ghost btn-sm"
                      title="编辑变量"
                      @click="openEditVariable(item)"
                    >
                      <Edit3 class="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      class="btn btn-ghost btn-sm text-status-danger"
                      title="删除变量"
                      @click="handleDeleteVariable(item)"
                    >
                      <Trash2 class="h-3.5 w-3.5" />
                    </button>
                  </template>
                  <span v-else class="text-[11px] text-ink-subtle">只读</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Effective Value & Override Chain Preview -->
      <div data-testid="effective-variables-panel" class="surface-card flex flex-col xl:col-span-5">
        <div class="border-b border-line bg-surface-raised px-4 py-2.5">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
              <Layers class="h-4 w-4 text-ink-brand" />
              <h3 class="text-xs font-semibold text-ink-strong">最终生效值与覆盖链预览</h3>
            </div>
            <span class="env-pill" :class="`env-pill-${scopeEnv}`">{{ scopeEnv.toUpperCase() }}</span>
          </div>
          <p class="mt-1 text-[11px] text-ink-subtle">
            优先级：版本-节点级 &gt; 版本-公共级 &gt; 环境-节点级 &gt; 环境-公共级
          </p>
        </div>

        <div class="max-h-[420px] flex-1 overflow-y-auto divide-y divide-line">
          <div v-if="loadingEffective" class="px-4 py-8 text-center text-xs text-ink-subtle">
            正在解析覆盖链...
          </div>
          <div v-else-if="effectiveEntries.length === 0" class="px-4 py-8 text-center text-xs text-ink-subtle">
            当前环境/版本上下文下暂无生效变量
          </div>
          <div v-for="entry in effectiveEntries" :key="entry.key" class="px-4 py-2.5">
            <div class="flex items-center justify-between gap-2">
              <span class="tabular-mono text-xs font-semibold text-ink-strong">{{ entry.key }}</span>
              <span class="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[10px] font-medium text-ink-brand">
                {{ sourceLayerLabel(entry.source_layer) }}
              </span>
            </div>
            <div class="mt-1 flex items-center justify-between gap-2">
              <code class="tabular-mono break-all text-[11px] text-ink">
                {{ entry.effective_value ?? entry.value }}
              </code>
              <span
                v-if="entry.override_chain && entry.override_chain.length > 1"
                class="text-[10px] text-ink-subtle"
              >
                覆盖链: {{ entry.override_chain.map(sourceLayerLabel).join(' → ') }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Add / Edit Variable Modal -->
    <BaseModal
      v-if="varModalOpen"
      :title="editingVar ? `编辑变量 · ${editingVar.key}` : '新增分层变量'"
      width-class="max-w-lg"
      :close-on-overlay="false"
      @close="varModalOpen = false"
    >
      <form id="var-edit-form" class="space-y-3 text-ink" @submit.prevent="submitVariable">
        <div
          v-if="varFormError"
          role="alert"
          class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ varFormError }}
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">变量 Key *</label>
            <input
              v-model="varForm.key"
              type="text"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              :disabled="Boolean(editingVar)"
              placeholder="如 JVM_XMX"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">变量分类 *</label>
            <select v-model="varForm.var_type" class="cyber-input w-full px-3 py-1.5 text-xs">
              <option value="dynamic">动态变量 (dynamic)</option>
              <option value="paas">PaaS 变量 (paas)</option>
              <option value="non_paas">非 PaaS 变量 (non_paas)</option>
            </select>
          </div>
        </div>

        <div v-if="varForm.var_type === 'dynamic'" class="info-callout text-[11px]">
          动态占位符支持：<code class="code-inline">&#123;&#123;DEPLOY_DATE&#125;&#125;</code>、
          <code class="code-inline">&#123;&#123;BUILD_ID&#125;&#125;</code>、
          <code class="code-inline">&#123;&#123;IMAGE_DIGEST&#125;&#125;</code>、
          <code class="code-inline">&#123;&#123;GIT_COMMIT&#125;&#125;</code>
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">粒度层级 *</label>
            <select
              v-model="varForm.level"
              class="cyber-input w-full px-3 py-1.5 text-xs"
              :disabled="Boolean(editingVar)"
            >
              <option value="common">公共级 (common)</option>
              <option value="node">节点级 (node)</option>
            </select>
          </div>
          <div v-if="varForm.level === 'node'">
            <label class="mb-1 block text-xs font-medium text-ink-muted">目标节点 ID *</label>
            <select
              v-if="boundServers.length > 0"
              v-model="varForm.target_node_id"
              class="cyber-input w-full px-3 py-1.5 text-xs"
              :disabled="Boolean(editingVar)"
            >
              <option value="">请选择节点</option>
              <option v-for="srv in boundServers" :key="srv.server_id" :value="srv.server_id">
                #{{ srv.server_id }} {{ srv.hostname }} ({{ srv.ip }})
              </option>
            </select>
            <input
              v-else
              v-model.number="varForm.target_node_id"
              type="number"
              min="1"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              :disabled="Boolean(editingVar)"
              placeholder="CMDB 资产 ID"
            />
          </div>
          <div v-else>
            <label class="mb-1 block text-xs font-medium text-ink-muted">PaaS 分组标签</label>
            <input
              v-model="varForm.paas_group"
              type="text"
              class="cyber-input w-full px-3 py-1.5 text-xs"
              placeholder="如 jvm / db / redis"
            />
          </div>
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">变量值</label>
          <input
            v-model="varForm.value"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            placeholder="请输入变量值"
          />
          <p v-if="editingVar?.is_secret" class="mt-1 text-[11px] text-ink-subtle">
            保持 <code class="code-inline">***MASKED***</code> 不变则保留原加密值；若取消勾选敏感变量需填写新明文。
          </p>
        </div>

        <label class="flex items-center gap-2 text-xs text-ink">
          <input v-model="varForm.is_secret" type="checkbox" class="accent-brand-600" />
          <span>标记为敏感凭据变量（加密存储并以 ***MASKED*** 脱敏）</span>
        </label>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">说明</label>
          <input v-model="varForm.description" type="text" class="cyber-input w-full px-3 py-1.5 text-xs" />
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">
            变更原因 {{ scopeType === 'env' && scopeEnv === 'prod' ? '*' : '(可选)' }}
          </label>
          <input
            v-model="varForm.change_reason"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            placeholder="用于生产变更审计留痕"
          />
        </div>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="varModalOpen = false">取消</button>
        <button type="submit" form="var-edit-form" class="btn btn-primary btn-sm" :disabled="savingVar">
          {{ savingVar ? '保存中...' : '保存变量' }}
        </button>
      </template>
    </BaseModal>

    <!-- Excel Import Preview Diff Modal -->
    <BaseModal
      v-if="excelPreview"
      title="Excel 变量批量导入预检 (Diff)"
      width-class="max-w-4xl"
      :close-on-overlay="false"
      @close="excelPreview = null"
    >
      <div data-testid="excel-preview-modal" class="space-y-3 text-ink">
        <div class="flex flex-wrap items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-xs">
          <div>
            文件：<span class="font-semibold text-ink-strong">{{ excelPreview.filename }}</span>
            <span class="ml-2 text-ink-subtle">
              目标作用域：<span class="tabular-mono">{{ excelPreview.scope_type }}:{{ excelPreview.scope_ref }}</span>
            </span>
          </div>
          <div class="flex flex-wrap items-center gap-2 tabular-mono text-[11px]">
            <span>总计 {{ excelPreview.summary.total }}</span>
            <span class="status-badge status-badge-success">新增 {{ excelPreview.summary.add }}</span>
            <span class="status-badge status-badge-info">修改 {{ excelPreview.summary.update }}</span>
            <span class="status-badge status-badge-neutral">跳过 {{ excelPreview.summary.skip }}</span>
            <span v-if="excelPreview.summary.error > 0" class="status-badge status-badge-danger">
              报错 {{ excelPreview.summary.error }}
            </span>
          </div>
        </div>

        <div
          v-if="excelCommitError"
          role="alert"
          class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ excelCommitError }}
        </div>

        <div class="max-h-72 overflow-y-auto rounded-card border border-line">
          <table class="w-full text-left text-xs">
            <thead class="sticky top-0 border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-3 py-2">行号</th>
                <th class="px-3 py-2">变更动作</th>
                <th class="px-3 py-2">变量 Key</th>
                <th class="px-3 py-2">类型 / 层级</th>
                <th class="px-3 py-2">原值</th>
                <th class="px-3 py-2">新值</th>
                <th class="px-3 py-2">说明 / 错误详情</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr
                v-for="row in (excelPreview.rows as PreviewRowLike[])"
                :key="`${previewRowNumber(row)}-${row.key}`"
                :data-testid="`excel-preview-row-${previewRowNumber(row)}`"
                :class="row.action === 'error' ? 'bg-rose-500/5' : ''"
              >
                <td class="tabular-mono px-3 py-2 text-ink-subtle">#{{ previewRowNumber(row) }}</td>
                <td class="px-3 py-2">
                  <StatusBadge
                    :tone="previewActionMeta(row.action).tone"
                    :label="previewActionMeta(row.action).label"
                  />
                </td>
                <td class="tabular-mono px-3 py-2 font-semibold text-ink-strong">{{ row.key }}</td>
                <td class="px-3 py-2 text-[11px] text-ink-muted">
                  {{ row.var_type || '—' }} / {{ row.level || '—' }}
                </td>
                <td class="tabular-mono max-w-[140px] truncate px-3 py-2 text-ink-muted">
                  {{ row.old_value ?? '—' }}
                </td>
                <td class="tabular-mono max-w-[140px] truncate px-3 py-2 text-ink">
                  {{ row.new_value ?? '—' }}
                </td>
                <td class="px-3 py-2 text-[11px]" :class="row.action === 'error' ? 'text-status-danger' : 'text-ink-subtle'">
                  {{ previewRowMessage(row) || (row.action === 'skip' ? '未变化 / 保留加密态' : '校验通过') }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">
              导入变更原因 {{ excelPreview.scope_type === 'env' && excelPreview.scope_ref === 'prod' ? '*' : '(可选)' }}
            </label>
            <input
              v-model="excelCommitReason"
              type="text"
              data-testid="excel-commit-reason-input"
              placeholder="填写工单号或变量调整原因"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            />
          </div>
          <div class="flex items-end">
            <label
              v-if="excelPreview.summary.error > 0"
              class="flex cursor-pointer items-center gap-2 rounded-control border border-line bg-surface-raised px-3 py-1.5 text-xs text-ink"
            >
              <input
                v-model="excelIgnoreErrors"
                type="checkbox"
                data-testid="excel-ignore-errors-checkbox"
                class="accent-brand-600"
              />
              <span>忽略 {{ excelPreview.summary.error }} 条错误行并提交有效变更</span>
            </label>
          </div>
        </div>
      </div>

      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="excelPreview = null">取消</button>
        <button
          type="button"
          data-testid="excel-commit-btn"
          class="btn btn-primary btn-sm"
          :disabled="(excelPreview.summary.error > 0 && !excelIgnoreErrors) || committingExcel"
          @click="handleCommitExcel"
        >
          {{ committingExcel ? '提交导入中...' : '确认导入' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>
