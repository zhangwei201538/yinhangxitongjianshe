<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  Archive,
  Boxes,
  CheckCircle2,
  CircleAlert,
  CircleCheck,
  CircleX,
  FileDiff,
  GitBranch,
  Globe,
  Lock,
  PackageCheck,
  Plus,
  RefreshCw,
  Rocket,
  ShieldCheck,
  Sliders,
  Trash2,
} from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import VariableManagerPanel from '@/components/VariableManagerPanel.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import PaasGitopsPanel from '@/components/PaasGitopsPanel.vue'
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
  type ReleaseBundleItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type HubTab = 'diff' | 'variables' | 'pipelines' | 'bundles' | 'paas'

interface QaSecondaryDiffReport {
  app_id: number
  app_code: string
  version_ref: string
  target_env: string
  verdict: 'PASS' | 'WARN' | 'BLOCK' | string
  summary: {
    doc_keys_count: number
    matched_count: number
    mismatched_count: number
    missing_in_platform_count: number
    undocumented_changes_count: number
    doc_conflicts_count: number
    cmdb_server_count: number
    offline_server_count: number
  }
  diffs: {
    matched: Array<Record<string, unknown>>
    mismatched: Array<Record<string, unknown>>
    missing_in_platform: Array<Record<string, unknown>>
    undocumented_changes: Array<Record<string, unknown>>
    doc_conflicts: Array<Record<string, unknown>>
  }
  cmdb_assets: {
    env: string
    bound_server_count: number
    servers: Array<Record<string, unknown>>
    offline_servers: Array<Record<string, unknown>>
  }
  checked_at: string
}

interface VariableManualChange {
  key: string
  change_type: string
  var_type: string
  level: string
  old_value: string | null
  new_value: string | null
  description?: string
}

type BundleDetailLike = ReleaseBundleItem & {
  integrity_valid?: boolean
  is_frozen?: boolean
  change_content?: {
    version_ref?: string
    change_summary?: string
    change_doc?: string
    qa_diff_verdict?: string
    qa_signed_by?: string
    qa_signed_at?: string
  }
  artifact_media?: {
    container_image?: {
      image_ref?: string
      image_name?: string
      image_tag?: string
      image_digest?: string
      git_commit?: string
    }
    package_media?: Array<Record<string, unknown>>
  }
  variable_manual?: {
    summary?: { added?: number; modified?: number; deleted?: number; total?: number }
    changes?: {
      added?: VariableManualChange[]
      modified?: VariableManualChange[]
      deleted?: VariableManualChange[]
    }
  }
}

const router = useRouter()
const appContext = useAppContextStore()
const ui = useUiStore()

const activeTab = ref<HubTab>('diff')

// Tab 1: Change & QA Secondary Diff
const diffForm = reactive({
  version_ref: 'v2026.05.01',
  target_env: 'preprod' as BankEnv,
  change_summary: '',
  change_doc: 'JVM_XMX=2048m\nDB_POOL_MAX=100',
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
const tab1AssetsLatest = useLatestRequest()

const selectedAppId = computed(() => appContext.selectedAppId)

const verdictUi = computed(() => {
  const v = diffReport.value?.verdict
  if (v === 'PASS') return { label: '比对通过 (PASS)', tone: 'success' as const, hero: 'verdict-hero-pass', icon: CircleCheck }
  if (v === 'WARN') return { label: '存在告警提示 (WARN)', tone: 'warning' as const, hero: 'verdict-hero-warn', icon: CircleAlert }
  return { label: '存在冲突/不一致阻断 (BLOCK)', tone: 'danger' as const, hero: 'verdict-hero-block', icon: CircleX }
})

const bundleManualRows = computed<VariableManualChange[]>(() => {
  const ch = selectedBundle.value?.variable_manual?.changes
  if (!ch) return []
  return [...(ch.added ?? []), ...(ch.modified ?? []), ...(ch.deleted ?? [])]
})

const bundleChangeSummary = computed(() =>
  selectedBundle.value?.change_content?.change_summary || selectedBundle.value?.change_summary || '—',
)

const bundleChangeDoc = computed(() =>
  selectedBundle.value?.change_content?.change_doc || selectedBundle.value?.change_doc || '',
)

const bundlePackageMedia = computed<Array<Record<string, unknown>>>(() =>
  selectedBundle.value?.artifact_media?.package_media ?? selectedBundle.value?.package_media ?? [],
)

function fillSampleDoc(): void {
  diffForm.change_summary = '核心账务日终清算连接池调优及达梦驱动参数更新'
  diffForm.change_doc = 'JVM_XMX=2048m\nDB_POOL_MAX=200\nLOG_LEVEL=INFO'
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
      const targetId = selectedBundle.value?.id && bList.some((b) => b.id === selectedBundle.value?.id)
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
  try {
    selectedBundle.value = (await getReleaseBundleDetail(bundleId)) as BundleDetailLike
  } catch (err) {
    ui.notify((err as Error).message || '获取发布包详情失败', 'error')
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
    ui.notify(`测试文档二次比对完成：${diffReport.value.verdict}`, diffReport.value.verdict === 'BLOCK' ? 'error' : 'success')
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

watch(
  selectedAppId,
  () => {
    diffReport.value = null
    diffForm.image_record_id = ''
    preprodImages.value = []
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
      description="围绕当前业务系统开展变更文档二次比对、三维分层变量与 Excel 批量管理、零 YAML 可视化流水线编排及三大件冻结包查验。"
    >
      <template #actions>
        <button type="button" class="btn btn-secondary btn-sm" @click="router.push('/release-audit/audit')">
          AI 智能审核中心
        </button>
      </template>
    </PageHeader>

    <!-- Global View Prompt -->
    <template v-if="selectedAppId === null">
      <div class="info-callout flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <Globe class="h-4 w-4 text-ink-brand" />
          <span>研发发布与分层变量按业务系统隔离。请从左侧应用菜单选择应用，或点击下方卡片进入。</span>
        </div>
      </div>

      <div
        v-if="appContext.authorizedApps.length === 0"
        class="surface-card p-10 text-center text-xs text-ink-muted"
      >
        暂无已授权应用，请通过右上角头像菜单申请应用权限。
      </div>

      <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        <button
          v-for="app in appContext.authorizedApps"
          :key="app.id"
          type="button"
          class="surface-card flex flex-col gap-2 p-4 text-left hover:border-brand-600/50 hover:bg-surface-hover"
          @click="appContext.selectApp(app.id)"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="flex items-center gap-1.5 text-sm font-semibold text-ink-strong">
              <Boxes class="h-4 w-4 text-ink-brand" />
              {{ app.name }}
            </span>
            <span class="tabular-mono text-[11px] text-ink-subtle">{{ app.code }}</span>
          </div>
          <div class="text-xs text-ink-muted">{{ app.department || '未设置部门' }}</div>
        </button>
      </div>
    </template>

    <!-- Active App 4-Tab Hub -->
    <template v-else>
      <!-- Sub-navigation Tabs -->
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="result-tabs" role="tablist" aria-label="研发与发布工作台子页签">
          <button
            type="button"
            role="tab"
            data-testid="hub-tab-diff"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'diff' }"
            :aria-selected="activeTab === 'diff'"
            @click="activeTab = 'diff'"
          >
            <FileDiff class="h-3.5 w-3.5" />
            <span>变更与测试比对</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="hub-tab-variables"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'variables' }"
            :aria-selected="activeTab === 'variables'"
            @click="activeTab = 'variables'"
          >
            <Sliders class="h-3.5 w-3.5" />
            <span>分层变量管理</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="hub-tab-pipelines"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'pipelines' }"
            :aria-selected="activeTab === 'pipelines'"
            @click="activeTab = 'pipelines'"
          >
            <GitBranch class="h-3.5 w-3.5" />
            <span>可视化流水线</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="hub-tab-bundles"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'bundles' }"
            :aria-selected="activeTab === 'bundles'"
            @click="activeTab = 'bundles'; loadBundlesAndRuns()"
          >
            <Archive class="h-3.5 w-3.5" />
            <span>发布记录与冻结文档包</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="hub-tab-paas"
            class="result-tab flex items-center gap-1.5"
            :class="{ 'result-tab-active': activeTab === 'paas' }"
            :aria-selected="activeTab === 'paas'"
            @click="activeTab = 'paas'"
          >
            <Rocket class="h-3.5 w-3.5" />
            <span>PaaS / GitOps 交付</span>
          </button>
        </div>
      </div>

      <!-- TAB 1: Change & QA Secondary Diff -->
      <div v-if="activeTab === 'diff'" class="space-y-4">
        <div class="surface-card space-y-4 p-4">
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
            <div>
              <h3 class="text-sm font-semibold text-ink-strong">变更文档提交与测试二次比对</h3>
              <p class="text-xs text-ink-muted">
                直连平台分层变量库与 CMDB 绑定资产执行确定性核验，通过后由 QA 一键签核冻结发布包。
              </p>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" @click="fillSampleDoc">填入示例文档</button>
          </div>

          <div class="grid grid-cols-1 gap-3 md:grid-cols-4">
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">发布版本号 (version_ref) *</label>
              <input
                v-model="diffForm.version_ref"
                type="text"
                class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
                placeholder="如 v2026.05.01"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">比对目标环境</label>
              <select v-model="diffForm.target_env" class="cyber-input w-full px-3 py-1.5 text-xs">
                <option value="preprod">preprod（模拟生产）</option>
                <option value="prod">prod（生产环境）</option>
                <option value="dev">dev（开发环境）</option>
              </select>
            </div>
            <div class="md:col-span-2">
              <label class="mb-1 block text-xs font-medium text-ink-muted">本次改造内容摘要</label>
              <input
                v-model="diffForm.change_summary"
                type="text"
                class="cyber-input w-full px-3 py-1.5 text-xs"
                placeholder="概述本次功能改造、连接池/参数调整要点"
              />
            </div>
          </div>

          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">变更参数声明文档 (Key=Value / 变更清单)</label>
            <textarea
              v-model="diffForm.change_doc"
              rows="5"
              class="cyber-input w-full px-3 py-2 font-mono text-xs"
              placeholder="每行声明一个变量变更，例如：&#10;JVM_XMX=2048m&#10;DB_POOL_MAX=100"
            ></textarea>
          </div>

          <!-- Optional non-PaaS Package Media -->
          <div class="rounded-card border border-line bg-surface-raised p-3">
            <div class="mb-2 flex items-center justify-between gap-2">
              <span class="text-xs font-semibold text-ink-strong">非 PaaS 程序版本包介质（可选）</span>
              <button type="button" class="btn btn-secondary btn-sm" @click="addMediaRow">
                <Plus class="h-3 w-3" />
                <span>添加程序介质</span>
              </button>
            </div>
            <div v-if="packageMediaDraft.length === 0" class="text-[11px] text-ink-subtle">
              若本次包含传统虚机程序包或数据库脚本介质，可点击添加并登记 SHA256 校验值。
            </div>
            <div v-for="(item, idx) in packageMediaDraft" :key="idx" class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-12">
              <input v-model="item.name" type="text" placeholder="包名称如 core-batch.tar.gz" class="cyber-input px-2.5 py-1 text-xs sm:col-span-3" />
              <input v-model="item.version" type="text" placeholder="版本" class="cyber-input px-2.5 py-1 text-xs sm:col-span-2" />
              <input v-model="item.url" type="text" placeholder="制品库或 NAS 路径" class="cyber-input px-2.5 py-1 text-xs sm:col-span-3" />
              <input v-model="item.sha256" type="text" placeholder="64位 SHA256" class="cyber-input px-2.5 py-1 text-xs tabular-mono sm:col-span-3" />
              <button type="button" class="btn btn-ghost btn-sm text-status-danger sm:col-span-1" @click="removeMediaRow(idx)">
                <Trash2 class="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <!-- Actions: Run Diff & QA Freeze -->
          <div class="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3">
            <button
              type="button"
              data-testid="run-secondary-diff-btn"
              class="btn btn-primary"
              :disabled="runningDiff"
              @click="handleRunSecondaryDiff"
            >
              <FileDiff class="h-4 w-4" />
              <span>{{ runningDiff ? '比对中...' : '运行测试文档二次比对' }}</span>
            </button>

            <div class="flex flex-wrap items-center gap-2">
              <select
                v-model="diffForm.image_record_id"
                aria-label="选择准生产镜像"
                class="cyber-input px-3 py-1.5 text-xs"
              >
                <option value="">选择待冻结的 preprod 镜像</option>
                <option v-for="img in preprodImages" :key="img.id" :value="img.id">
                  #{{ img.id }} {{ img.image_name }}:{{ img.image_tag }} ({{ img.image_digest.slice(0, 18) }}...)
                </option>
              </select>
              <button
                type="button"
                data-testid="freeze-bundle-btn"
                class="btn btn-secondary"
                :disabled="freezingBundle || diffReport?.verdict === 'BLOCK'"
                @click="handleFreezeBundle"
              >
                <ShieldCheck class="h-4 w-4" />
                <span>{{ freezingBundle ? '签核冻结中...' : '一键签核冻结发布包' }}</span>
              </button>
            </div>
          </div>
        </div>

        <!-- Secondary Diff Verdict & Details -->
        <div v-if="diffReport" class="space-y-4">
          <div class="verdict-hero" :class="verdictUi.hero">
            <div class="verdict-icon">
              <component :is="verdictUi.icon" class="h-5 w-5" />
            </div>
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-base font-bold text-ink-strong">{{ verdictUi.label }}</span>
                <StatusBadge :tone="verdictUi.tone" :label="diffReport.verdict" />
                <span class="env-pill" :class="`env-pill-${diffReport.target_env}`">
                  {{ diffReport.target_env.toUpperCase() }}
                </span>
              </div>
              <p class="mt-1 text-xs text-ink-muted">
                文档参数 {{ diffReport.summary.doc_keys_count }} 项 · 一致 {{ diffReport.summary.matched_count }} ·
                不一致 {{ diffReport.summary.mismatched_count }} · 平台缺失 {{ diffReport.summary.missing_in_platform_count }} ·
                版本未声明变更 {{ diffReport.summary.undocumented_changes_count }} ·
                CMDB 绑定节点 {{ diffReport.summary.cmdb_server_count }} 台（离线 {{ diffReport.summary.offline_server_count }} 台）
              </p>
            </div>
          </div>

          <!-- Diff Details Table -->
          <div class="table-shell">
            <div class="border-b border-line bg-surface-raised px-4 py-2.5 text-xs font-semibold text-ink-strong">
              平台变量库与 CMDB 差异明细
            </div>
            <div class="overflow-x-auto">
              <table class="w-full text-left text-xs">
                <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
                  <tr>
                    <th class="px-4 py-2">状态</th>
                    <th class="px-4 py-2">变量 Key</th>
                    <th class="px-4 py-2">文档声明值</th>
                    <th class="px-4 py-2">平台生效值</th>
                    <th class="px-4 py-2">说明</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-line">
                  <tr v-for="(item, i) in diffReport.diffs.mismatched" :key="`mis-${i}`" class="bg-rose-500/5">
                    <td class="px-4 py-2"><StatusBadge tone="danger" label="不一致" /></td>
                    <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.doc_value }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.actual_value }}</td>
                    <td class="px-4 py-2 text-status-danger">{{ item.reason }}</td>
                  </tr>
                  <tr v-for="(item, i) in diffReport.diffs.missing_in_platform" :key="`miss-${i}`" class="bg-rose-500/5">
                    <td class="px-4 py-2"><StatusBadge tone="danger" label="平台缺失" /></td>
                    <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.doc_value }}</td>
                    <td class="px-4 py-2 text-ink-subtle">—</td>
                    <td class="px-4 py-2 text-status-danger">{{ item.reason }}</td>
                  </tr>
                  <tr v-for="(item, i) in diffReport.diffs.doc_conflicts" :key="`conf-${i}`" class="bg-rose-500/5">
                    <td class="px-4 py-2"><StatusBadge tone="danger" label="文档冲突" /></td>
                    <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.first ?? '—' }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.second ?? '—' }}</td>
                    <td class="px-4 py-2 text-status-danger">文档内同一变量存在冲突声明</td>
                  </tr>
                  <tr v-for="(item, i) in diffReport.diffs.undocumented_changes" :key="`undoc-${i}`" class="bg-amber-500/5">
                    <td class="px-4 py-2"><StatusBadge tone="warning" label="文档漏记" /></td>
                    <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
                    <td class="px-4 py-2 text-ink-subtle">未声明</td>
                    <td class="tabular-mono px-4 py-2">{{ item.new_value ?? '—' }}</td>
                    <td class="px-4 py-2 text-status-warning">{{ item.reason }}</td>
                  </tr>
                  <tr v-for="(item, i) in diffReport.diffs.matched" :key="`ok-${i}`">
                    <td class="px-4 py-2"><StatusBadge tone="success" label="一致" /></td>
                    <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.doc_value }}</td>
                    <td class="tabular-mono px-4 py-2">{{ item.actual_value }}</td>
                    <td class="px-4 py-2 text-ink-subtle">来源层级: {{ item.source_layer }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <!-- TAB 2: Layered Variables & Excel -->
      <VariableManagerPanel v-else-if="activeTab === 'variables'" :app-id="selectedAppId" />

      <!-- TAB 3: Visual Pipeline Builder -->
      <VisualPipelineBuilder v-else-if="activeTab === 'pipelines'" :app-id="selectedAppId" />

      <!-- TAB 5: PaaS / GitOps Delivery -->
      <PaasGitopsPanel v-else-if="activeTab === 'paas'" />

      <!-- TAB 4: Release Runs & Frozen Bundles (3 Mandatory Sections) -->
      <div v-else class="space-y-4">
        <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <!-- Frozen Bundles & Pipeline Runs List -->
          <div class="surface-card flex flex-col gap-3 p-4 xl:col-span-4">
            <div class="flex items-center justify-between border-b border-line pb-2">
              <h3 class="text-xs font-semibold text-ink-strong">已冻结发布包 (ReleaseBundle)</h3>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="loadingBundles" @click="loadBundlesAndRuns">
                <RefreshCw class="h-3.5 w-3.5" />
              </button>
            </div>

            <div v-if="bundles.length === 0" class="py-8 text-center text-xs text-ink-subtle">
              暂无冻结发布包，请先完成测试签核冻结。
            </div>
            <div v-else class="max-h-96 space-y-2 overflow-y-auto">
              <button
                v-for="b in bundles"
                :key="b.id"
                type="button"
                class="flex w-full flex-col gap-1 rounded-control border p-2.5 text-left transition-colors"
                :class="
                  selectedBundle?.id === b.id
                    ? 'border-brand-600 bg-brand-50/60 dark:bg-brand-950/30'
                    : 'border-line bg-surface-raised hover:bg-surface-hover'
                "
                @click="openBundleDetail(b.id)"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="tabular-mono text-xs font-bold text-ink-strong">
                    #{{ b.id }} · {{ b.version_ref }}
                  </span>
                  <StatusBadge
                    :tone="b.integrity_valid !== false ? 'success' : 'danger'"
                    :label="b.integrity_valid !== false ? '已冻结锁定' : '完整性异常'"
                  />
                </div>
                <div class="tabular-mono truncate text-[10px] text-ink-subtle">
                  bundle_sha256: {{ b.bundle_sha256 }}
                </div>
                <div class="text-[11px] text-ink-muted">
                  QA 签核：{{ b.qa_signed_by || '—' }} · {{ fmtTime(b.qa_signed_at || b.created_at) }}
                </div>
              </button>
            </div>

            <!-- Pipeline Runs Summary -->
            <div v-if="pipelineRuns.length > 0" class="border-t border-line pt-3">
              <div class="mb-2 text-xs font-semibold text-ink-strong">最近流水线运行记录</div>
              <div class="max-h-48 space-y-1.5 overflow-y-auto">
                <div
                  v-for="run in pipelineRuns"
                  :key="run.id"
                  class="flex items-center justify-between rounded-control border border-line bg-surface-raised px-2.5 py-1.5 text-[11px]"
                >
                  <div>
                    <span class="tabular-mono font-semibold text-ink-strong">#{{ run.id }} {{ run.version_ref }}</span>
                    <span class="ml-1.5 text-ink-subtle">{{ run.status }}</span>
                  </div>
                  <button
                    v-if="run.bundle_id"
                    type="button"
                    class="text-ink-brand underline"
                    @click="openBundleDetail(run.bundle_id)"
                  >
                    查看冻结包 #{{ run.bundle_id }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- Frozen Bundle 3 Mandatory Sections Detail -->
          <div class="surface-card space-y-4 p-4 xl:col-span-8">
            <div v-if="!selectedBundle" class="py-12 text-center text-xs text-ink-subtle">
              请从左侧选择一个冻结发布包查看三大强制件详情。
            </div>
            <template v-else>
              <!-- Integrity Header -->
              <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
                <div>
                  <div class="flex items-center gap-2">
                    <Lock class="h-4 w-4 text-status-success" />
                    <h3 class="text-sm font-bold text-ink-strong">
                      冻结发布包 #{{ selectedBundle.id }} · <span class="tabular-mono">{{ selectedBundle.version_ref }}</span>
                    </h3>
                    <StatusBadge
                      :tone="selectedBundle.integrity_valid !== false ? 'success' : 'danger'"
                      :label="selectedBundle.integrity_valid !== false ? 'SHA256 完整性校验通过' : '完整性校验异常'"
                    />
                  </div>
                  <div class="tabular-mono mt-1 break-all text-[11px] text-ink-subtle">
                    bundle_sha256: {{ selectedBundle.bundle_sha256 }}
                  </div>
                </div>
                <div class="text-right text-[11px] text-ink-muted">
                  <div>QA 签核人：{{ selectedBundle.qa_signed_by }}</div>
                  <div>签核时间：{{ fmtTime(selectedBundle.qa_signed_at) }}</div>
                </div>
              </div>

              <!-- 3 Mandatory Sections -->
              <div class="space-y-4">
                <!-- ① 变量修改手册 -->
                <div class="rounded-card border border-line bg-surface-raised p-3.5">
                  <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <h4 class="text-xs font-bold text-ink-strong">① 变量修改手册</h4>
                    <div class="flex gap-1.5 text-[11px] tabular-mono">
                      <span class="status-badge status-badge-success">
                        新增 {{ selectedBundle.variable_manual?.summary?.added ?? 0 }}
                      </span>
                      <span class="status-badge status-badge-info">
                        修改 {{ selectedBundle.variable_manual?.summary?.modified ?? 0 }}
                      </span>
                      <span class="status-badge status-badge-danger">
                        删除 {{ selectedBundle.variable_manual?.summary?.deleted ?? 0 }}
                      </span>
                    </div>
                  </div>

                  <div v-if="bundleManualRows.length === 0" class="text-[11px] text-ink-subtle">
                    该版本相对环境基线无变量增删改差异。
                  </div>
                  <div v-else class="overflow-x-auto rounded border border-line bg-surface">
                    <table class="w-full text-left text-[11px]">
                      <thead class="border-b border-line bg-surface-raised text-ink-muted">
                        <tr>
                          <th class="px-3 py-1.5">动作</th>
                          <th class="px-3 py-1.5">变量 Key</th>
                          <th class="px-3 py-1.5">类型 / 层级</th>
                          <th class="px-3 py-1.5">原值</th>
                          <th class="px-3 py-1.5">新值</th>
                        </tr>
                      </thead>
                      <tbody class="divide-y divide-line">
                        <tr v-for="(row, idx) in bundleManualRows" :key="`${row.key}-${idx}`">
                          <td class="px-3 py-1.5 font-semibold">{{ row.change_type }}</td>
                          <td class="tabular-mono px-3 py-1.5 font-semibold text-ink-strong">{{ row.key }}</td>
                          <td class="px-3 py-1.5 text-ink-muted">{{ row.var_type }} / {{ row.level }}</td>
                          <td class="tabular-mono px-3 py-1.5 text-ink-muted">{{ row.old_value ?? '—' }}</td>
                          <td class="tabular-mono px-3 py-1.5 text-ink">{{ row.new_value ?? '—' }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                <!-- ② 本次改造内容 -->
                <div class="rounded-card border border-line bg-surface-raised p-3.5">
                  <div class="mb-2 flex items-center justify-between">
                    <h4 class="text-xs font-bold text-ink-strong">② 本次改造内容</h4>
                    <StatusBadge
                      tone="info"
                      :label="`二次比对: ${selectedBundle.change_content?.qa_diff_verdict || 'PASS'}`"
                    />
                  </div>
                  <p class="text-xs font-medium text-ink">{{ bundleChangeSummary }}</p>
                  <pre v-if="bundleChangeDoc" class="code-block mt-2 max-h-40 text-[11px]">{{ bundleChangeDoc }}</pre>
                </div>

                <!-- ③ 对应程序版本包介质 -->
                <div class="rounded-card border border-line bg-surface-raised p-3.5">
                  <div class="mb-2 flex items-center gap-1.5">
                    <PackageCheck class="h-4 w-4 text-ink-brand" />
                    <h4 class="text-xs font-bold text-ink-strong">③ 对应程序版本包介质与不可变 Digest</h4>
                  </div>

                  <div class="rounded border border-line bg-surface p-2.5 text-xs">
                    <div class="font-semibold text-ink-strong">
                      容器镜像：{{
                        selectedBundle.artifact_media?.container_image?.image_ref
                          || `${selectedBundle.image_name || 'app'}:${selectedBundle.image_tag || selectedBundle.version_ref}`
                      }}
                    </div>
                    <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">
                      SHA256 Digest: {{ selectedBundle.image_digest }}
                    </div>
                  </div>

                  <div v-if="bundlePackageMedia.length > 0" class="mt-2 space-y-1.5">
                    <div
                      v-for="(pkg, pIdx) in bundlePackageMedia"
                      :key="pIdx"
                      class="rounded border border-line bg-surface p-2 text-[11px]"
                    >
                      <div class="font-semibold text-ink-strong">
                        {{ pkg.name }} {{ pkg.version ? `(${pkg.version})` : '' }}
                      </div>
                      <div v-if="pkg.sha256" class="tabular-mono text-ink-subtle">sha256: {{ pkg.sha256 }}</div>
                      <div v-if="pkg.url" class="tabular-mono text-ink-muted">{{ pkg.url }}</div>
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>
