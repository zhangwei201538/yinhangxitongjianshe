<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Archive, ChevronDown, ChevronRight, FileDiff, GitBranch, Globe, History, Rocket, Sliders } from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import VariableManagerPanel from '@/components/VariableManagerPanel.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import PaasGitopsPanel from '@/components/PaasGitopsPanel.vue'
import AiReleaseAuditPanel from '@/components/release/AiReleaseAuditPanel.vue'
import QaSecondaryDiffPanel, { type QaSecondaryDiffReportLike } from '@/components/release/QaSecondaryDiffPanel.vue'
import ReleaseBundleViewer, { type BundleDetailLike } from '@/components/release/ReleaseBundleViewer.vue'
import ReleaseKnowledgePanel from '@/components/release/ReleaseKnowledgePanel.vue'
import StandardPipelinesPanel from '@/components/release/StandardPipelinesPanel.vue'
import LegacyReleaseToolsPanel, { type LegacyToolTab } from '@/components/release/legacy/LegacyReleaseToolsPanel.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
import SubTabs from '@/components/shared/SubTabs.vue'
import { useCapabilities } from '@/composables/useCapabilities'
import { useLatestRequest } from '@/composables/usePolling'
import {
  freezeReleaseBundle,
  getReleaseBundleDetail,
  listPipelineRuns,
  listRegistryImages,
  listReleaseBundles,
  runQaSecondaryDiff,
  type BankEnv,
  type ImageRecordItem,
  type PipelineRunItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

type HubTab = 'diff' | 'variables' | 'pipelines' | 'bundles' | 'paas' | 'legacy'
type DiffMode = 'qa-diff' | 'ai-audit' | 'knowledge'
type PipelineMode = 'visual' | 'standard'
type BundleMode = 'bundles' | 'audits'

const hubTabs = [
  { key: 'diff', label: '变更与测试比对', icon: FileDiff, testid: 'hub-tab-diff' },
  { key: 'variables', label: '分层变量管理', icon: Sliders, testid: 'hub-tab-variables' },
  { key: 'pipelines', label: '可视化流水线', icon: GitBranch, testid: 'hub-tab-pipelines' },
  { key: 'bundles', label: '发布记录与冻结文档包', icon: Archive, testid: 'hub-tab-bundles' },
  { key: 'paas', label: 'PaaS / GitOps 交付', icon: Rocket, testid: 'hub-tab-paas' },
]

type QaSecondaryDiffReport = QaSecondaryDiffReportLike & { app_code?: string }

const route = useRoute()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()
const { isSimulationRegistry, status: capabilitiesStatus, error: capabilitiesError } = useCapabilities()

function hasApprovalParam(raw: unknown): boolean {
  const val = Array.isArray(raw) ? raw[0] : raw
  return typeof val === 'string' && val.trim().length > 0
}

function parseHubTab(raw: unknown, approvalRaw?: unknown): HubTab {
  if (hasApprovalParam(approvalRaw)) return 'pipelines'
  if (
    raw === 'variables' ||
    raw === 'pipelines' ||
    raw === 'pipeline' ||
    raw === 'bundles' ||
    raw === 'records' ||
    raw === 'paas' ||
    raw === 'legacy'
  ) {
    if (raw === 'pipeline') return 'pipelines'
    if (raw === 'records') return 'bundles'
    return raw
  }
  return 'diff'
}

function parseLegacyTool(raw: unknown): LegacyToolTab {
  if (raw === 'standard' || raw === 'batch' || raw === 'assets') return raw
  return 'pipelines'
}

const focusApprovalId = computed<string | null>(() => {
  const raw = Array.isArray(route.query.approval) ? route.query.approval[0] : route.query.approval
  return typeof raw === 'string' && raw.trim() ? raw.trim() : null
})

const activeTab = ref<HubTab>(parseHubTab(route.query.tab, route.query.approval))
const legacyOpen = ref(route.query.tab === 'legacy')
const legacyTool = ref<LegacyToolTab>(parseLegacyTool(route.query.legacy))
const diffMode = ref<DiffMode>(
  route.query.mode === 'ai-audit' ? 'ai-audit' : route.query.mode === 'knowledge' ? 'knowledge' : 'qa-diff',
)
const pipelineMode = ref<PipelineMode>(
  route.query.mode === 'standard' || hasApprovalParam(route.query.approval) ? 'standard' : 'visual',
)
const bundleMode = ref<BundleMode>(route.query.mode === 'audits' ? 'audits' : 'bundles')
const reauditTarget = ref<{ service?: string; pipeline?: string }>({})
const focusRunId = computed<number | null>(() => {
  const n = Number(route.query.run ?? route.query.run_id)
  return Number.isFinite(n) && n > 0 ? n : null
})

// Tab 1: Change & QA Secondary Diff
const diffForm = reactive({
  version_ref: '',
  target_env: (appContext.selectedEnv === 'all' ? 'preprod' : appContext.selectedEnv) as BankEnv,
  change_summary: '',
  change_doc: '',
  image_record_id: '' as number | '',
})
const packageMediaDraft = ref<Array<{ name: string; version: string; url: string; sha256: string }>>([])
const preprodImages = ref<ImageRecordItem[]>([])
const runningDiff = ref(false)
const freezingBundle = ref(false)
const diffReport = ref<QaSecondaryDiffReport | null>(null)

// Tab 4: Runs & Frozen Bundles
const bundles = ref<BundleDetailLike[]>([])
const pipelineRuns = ref<PipelineRunItem[]>([])
const selectedBundle = ref<BundleDetailLike | null>(null)
const loadingBundles = ref(false)
const bundlesLatest = useLatestRequest()
const bundleDetailLatest = useLatestRequest()
const tab1AssetsLatest = useLatestRequest()

const selectedAppId = computed(() => appContext.selectedAppId)

const canMutateRelease = computed(() => {
  if (auth.isAdmin) return true
  const roles = appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.some((r) => ['dev', 'qa', 'ops', 'admin'].includes(r))
})

const canFreezeQaBundle = computed(() => {
  if (auth.isAdmin) return true
  const roles = appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.some((r) => ['qa', 'ops', 'admin'].includes(r))
})

function fillExampleDiffDoc(): void {
  if (capabilitiesStatus.value !== 'loaded' || !isSimulationRegistry.value) return
  if (!diffForm.version_ref.trim()) diffForm.version_ref = 'v2026.05.01-sim'
  if (!diffForm.change_summary.trim()) diffForm.change_summary = '演练示例：核心配置参数核验与签核'
  diffForm.change_doc = 'JVM_XMX=2048m\nDB_POOL_MAX=100'
}

function handleHubTabChange(next: string): void {
  activeTab.value = next as HubTab
  if (next === 'bundles') {
    void loadBundlesAndRuns()
  }
}

function toggleLegacyTab(): void {
  if (activeTab.value === 'legacy') {
    legacyOpen.value = false
    activeTab.value = 'diff'
  } else {
    legacyOpen.value = true
    activeTab.value = 'legacy'
  }
}

function addMediaRow(): void {
  packageMediaDraft.value.push({ name: '', version: '', url: '', sha256: '' })
}

function removeMediaRow(idx: number): void {
  packageMediaDraft.value.splice(idx, 1)
}

async function loadTab1Assets(): Promise<void> {
  const appId = selectedAppId.value
  const token = tab1AssetsLatest.begin()
  if (!appId) {
    preprodImages.value = []
    diffForm.image_record_id = ''
    return
  }
  try {
    const imgs = await listRegistryImages(appId, 'preprod')
    if (!tab1AssetsLatest.isCurrent(token)) return
    preprodImages.value = imgs
    if (imgs.length === 0) {
      diffForm.image_record_id = ''
    } else if (!imgs.some((i) => i.id === diffForm.image_record_id)) {
      diffForm.image_record_id = imgs[0].id
    }
  } catch {
    if (tab1AssetsLatest.isCurrent(token)) {
      preprodImages.value = []
      diffForm.image_record_id = ''
    }
  }
}

async function loadBundlesAndRuns(): Promise<void> {
  const appId = selectedAppId.value
  const token = bundlesLatest.begin()
  if (!appId) {
    bundles.value = []
    pipelineRuns.value = []
    selectedBundle.value = null
    return
  }
  loadingBundles.value = true
  try {
    const [bList, rList] = await Promise.all([
      listReleaseBundles(appId),
      listPipelineRuns({ app_id: appId, limit: 30 }),
    ])
    if (!bundlesLatest.isCurrent(token)) return
    bundles.value = bList as BundleDetailLike[]
    pipelineRuns.value = rList
    if (bList.length > 0) {
      const targetId =
        selectedBundle.value?.id && bList.some((b) => b.id === selectedBundle.value?.id)
          ? selectedBundle.value.id
          : bList[0].id
      await openBundleDetail(targetId)
    } else {
      selectedBundle.value = null
    }
  } catch (err) {
    if (bundlesLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '加载冻结发布包失败', 'error')
    }
  } finally {
    if (bundlesLatest.isCurrent(token)) {
      loadingBundles.value = false
    }
  }
}

async function openBundleDetail(bundleId: number): Promise<void> {
  const token = bundleDetailLatest.begin()
  try {
    const res = (await getReleaseBundleDetail(bundleId)) as BundleDetailLike
    if (bundleDetailLatest.isCurrent(token)) {
      selectedBundle.value = res
    }
  } catch (err) {
    if (bundleDetailLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '获取发布包详情失败', 'error')
    }
  }
}

async function handleRunSecondaryDiff(): Promise<void> {
  const appId = selectedAppId.value
  if (!appId) return
  if (!diffForm.version_ref.trim()) {
    ui.notify('请输入发布版本号', 'warning')
    return
  }
  runningDiff.value = true
  try {
    diffReport.value = (await runQaSecondaryDiff({
      app_id: appId,
      version_ref: diffForm.version_ref.trim(),
      change_doc: diffForm.change_doc,
      target_env: diffForm.target_env,
    })) as unknown as QaSecondaryDiffReport
    ui.notify(
      `测试文档二次比对完成：${diffReport.value.verdict}`,
      diffReport.value.verdict === 'BLOCK' ? 'error' : 'success',
    )
  } catch (err) {
    ui.notify((err as Error).message || '执行测试文档二次比对失败', 'error')
  } finally {
    runningDiff.value = false
  }
}

async function handleFreezeBundle(): Promise<void> {
  const appId = selectedAppId.value
  if (!appId) return
  if (!diffForm.version_ref.trim()) {
    ui.notify('请填写发布版本号', 'warning')
    return
  }
  if (!diffForm.image_record_id) {
    ui.notify('请选择准生产 (preprod) 镜像记录后再签核冻结', 'warning')
    return
  }

  const validMedia = packageMediaDraft.value
    .filter((m) => m.name.trim())
    .map((m) => ({
      name: m.name.trim(),
      version: m.version.trim(),
      url: m.url.trim(),
      sha256: m.sha256.trim(),
      media_type: 'non_paas_package',
    }))

  freezingBundle.value = true
  try {
    const bundle = (await freezeReleaseBundle({
      app_id: appId,
      version_ref: diffForm.version_ref.trim(),
      image_record_id: Number(diffForm.image_record_id),
      change_summary: diffForm.change_summary.trim() || `版本 ${diffForm.version_ref.trim()} 签核冻结`,
      change_doc: diffForm.change_doc,
      package_media: validMedia,
    })) as BundleDetailLike
    ui.notify(`发布包 #${bundle.id} 已测试签核并锁定 SHA256`, 'success')
    await loadBundlesAndRuns()
    selectedBundle.value = bundle
    activeTab.value = 'bundles'
  } catch (err) {
    ui.notify((err as Error).message || '签核冻结发布包失败', 'error')
  } finally {
    freezingBundle.value = false
  }
}

function handleReaudit(payload: { service: string; pipeline?: string }): void {
  reauditTarget.value = payload
  activeTab.value = 'diff'
  diffMode.value = 'ai-audit'
}

watch(
  () => [
    route.query.tab,
    route.query.mode,
    route.query.legacy,
    route.query.service,
    route.query.pipeline,
    route.query.approval,
  ],
  ([tab, mode, legacy, service, pipeline, approval]) => {
    if (tab || hasApprovalParam(approval)) {
      activeTab.value = parseHubTab(tab, approval)
      if (tab === 'legacy') legacyOpen.value = true
    }
    if (legacy) legacyTool.value = parseLegacyTool(legacy)
    if (mode === 'ai-audit') diffMode.value = 'ai-audit'
    else if (mode === 'knowledge') diffMode.value = 'knowledge'
    else if (mode === 'standard' || hasApprovalParam(approval)) pipelineMode.value = 'standard'
    else if (mode === 'audits') bundleMode.value = 'audits'
    if (typeof service === 'string' && service) {
      reauditTarget.value = {
        service,
        pipeline: typeof pipeline === 'string' ? pipeline : undefined,
      }
    }
  },
)

watch(
  () => appContext.selectedEnv,
  (env) => {
    if (env !== 'all') {
      diffForm.target_env = env
    }
  },
)

watch(
  selectedAppId,
  () => {
    diffReport.value = null
    diffForm.version_ref = ''
    diffForm.change_summary = ''
    diffForm.change_doc = ''
    diffForm.image_record_id = ''
    packageMediaDraft.value = []
    preprodImages.value = []
    bundles.value = []
    pipelineRuns.value = []
    selectedBundle.value = null
    bundleDetailLatest.begin()
    void loadTab1Assets()
    void loadBundlesAndRuns()
  },
  { immediate: true },
)
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="研发与发布工作台"
      description="围绕当前业务系统开展变更文档审核与二次比对、三维分层变量与 Excel 批量管理、零 YAML 可视化流水线编排及三大件冻结包查验。"
    />

    <!-- Global View Prompt -->
    <template v-if="selectedAppId === null">
      <div class="info-callout flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <Globe class="h-4 w-4 text-ink-brand" />
          <span>研发发布与分层变量按业务系统隔离。请从左侧应用菜单选择应用，或点击下方卡片进入。</span>
        </div>
      </div>

      <AppPicker mode="grid" empty-text="暂无已授权应用，请通过右上角头像菜单申请应用权限。" />
    </template>

    <!-- Active App 4-Tab Hub -->
    <template v-else>
      <!-- Sub-navigation Tabs + Collapsible Legacy Tools Entry -->
      <div class="flex flex-wrap items-center justify-between gap-3">
        <SubTabs
          :model-value="activeTab"
          :tabs="hubTabs"
          aria-label="研发与发布工作台子页签"
          @update:model-value="handleHubTabChange"
        />
        <button
          type="button"
          data-testid="hub-tab-legacy"
          class="btn btn-sm"
          :class="activeTab === 'legacy' ? 'btn-primary' : 'btn-secondary'"
          @click="toggleLegacyTab"
        >
          <History class="h-3.5 w-3.5" />
          <span>旧版发布工具</span>
          <span class="text-[10px] opacity-80">（旧版，迁移完成后移除）</span>
          <ChevronDown v-if="activeTab === 'legacy' && legacyOpen" class="h-3.5 w-3.5" />
          <ChevronRight v-else class="h-3.5 w-3.5" />
        </button>
      </div>

      <!-- TAB 1: Change & Audit (QA Secondary Diff + AI Audit + Knowledge RAG) -->
      <div v-if="activeTab === 'diff'" class="space-y-4">
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="diff-mode-qa"
            class="btn btn-sm"
            :class="diffMode === 'qa-diff' ? 'btn-primary' : 'btn-secondary'"
            @click="diffMode = 'qa-diff'"
          >
            测试二次比对与签核
          </button>
          <button
            type="button"
            data-testid="diff-mode-ai"
            class="btn btn-sm"
            :class="diffMode === 'ai-audit' ? 'btn-primary' : 'btn-secondary'"
            @click="diffMode = 'ai-audit'"
          >
            AI 文档红线审核
          </button>
          <button
            type="button"
            data-testid="diff-mode-knowledge"
            class="btn btn-sm"
            :class="diffMode === 'knowledge' ? 'btn-primary' : 'btn-secondary'"
            @click="diffMode = 'knowledge'"
          >
            发布规范库 (RAG)
          </button>
        </div>

        <AiReleaseAuditPanel
          v-if="diffMode === 'ai-audit'"
          :initial-service="reauditTarget.service"
          :initial-pipeline="reauditTarget.pipeline"
          @open-history="
            () => {
              activeTab = 'bundles'
              bundleMode = 'audits'
            }
          "
        />
        <ReleaseKnowledgePanel v-else-if="diffMode === 'knowledge'" />

        <QaSecondaryDiffPanel
          v-else
          :diff-form="diffForm"
          :package-media-draft="packageMediaDraft"
          :preprod-images="preprodImages"
          :diff-report="diffReport"
          :running-diff="runningDiff"
          :freezing-bundle="freezingBundle"
          :is-simulation-registry="isSimulationRegistry"
          :capabilities-status="capabilitiesStatus"
          :capabilities-error="capabilitiesError"
          :can-mutate-release="canMutateRelease"
          :can-freeze-qa-bundle="canFreezeQaBundle"
          @fill-example="fillExampleDiffDoc"
          @add-media-row="addMediaRow"
          @remove-media-row="removeMediaRow"
          @run-secondary-diff="handleRunSecondaryDiff"
          @freeze-bundle="handleFreezeBundle"
          @update:diff-form="(next) => Object.assign(diffForm, next)"
        />
      </div>

      <!-- TAB 2: Layered Variables & Excel -->
      <VariableManagerPanel v-else-if="activeTab === 'variables'" :app-id="selectedAppId" />

      <!-- TAB 3: Visual Pipeline Builder + Standard Pipelines -->
      <div v-else-if="activeTab === 'pipelines'" class="space-y-4">
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="pipeline-mode-visual"
            class="btn btn-sm"
            :class="pipelineMode === 'visual' ? 'btn-primary' : 'btn-secondary'"
            @click="pipelineMode = 'visual'"
          >
            可视化流水线编排
          </button>
          <button
            type="button"
            data-testid="pipeline-mode-standard"
            class="btn btn-sm"
            :class="pipelineMode === 'standard' ? 'btn-primary' : 'btn-secondary'"
            @click="pipelineMode = 'standard'"
          >
            标准流水线与投产审批
          </button>
        </div>
        <VisualPipelineBuilder v-if="pipelineMode === 'visual'" :app-id="selectedAppId" :focus-run-id="focusRunId" />
        <StandardPipelinesPanel v-else :focus-approval-id="focusApprovalId" />
      </div>

      <!-- TAB 5: PaaS / GitOps Delivery -->
      <PaasGitopsPanel v-else-if="activeTab === 'paas'" />

      <!-- TAB 4: Release Runs, Frozen Bundles & AI Audit History -->
      <ReleaseBundleViewer
        v-else-if="activeTab === 'bundles'"
        v-model:bundle-mode="bundleMode"
        :bundles="bundles"
        :pipeline-runs="pipelineRuns"
        :selected-bundle="selectedBundle"
        :loading-bundles="loadingBundles"
        @refresh="loadBundlesAndRuns"
        @select-bundle="openBundleDetail"
        @reaudit="handleReaudit"
      />

      <!-- FOLDED TAB: Legacy Release Tools (Remove after migration) -->
      <LegacyReleaseToolsPanel v-else :initial-tool="legacyTool" />
    </template>
  </section>
</template>
