<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  ArrowRight,
  Boxes,
  CheckCircle2,
  Globe,
  Layers,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useLatestRequest } from '@/composables/usePolling'
import {
  getAppDetail,
  listImagePromotions,
  listRegistryImages,
  listReleaseBundles,
  promoteRegistryImage,
  registerDevImage,
  type BankApplication,
  type BankEnv,
  type ImagePromotionItem,
  type ImageRecordItem,
  type ReleaseBundleItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type ImageRecordLike = ImageRecordItem & {
  pushed_by?: string
  image_ref?: string
}

const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const detail = ref<BankApplication | null>(null)
const images = ref<ImageRecordLike[]>([])
const promotions = ref<ImagePromotionItem[]>([])
const bundles = ref<ReleaseBundleItem[]>([])
const loading = ref(false)
const activeEnvView = ref<'all' | BankEnv>('all')
const registryLatest = useLatestRequest()

// Register dev image modal
const devModalOpen = ref(false)
const registeringDev = ref(false)
const devError = ref('')
const devForm = reactive({
  image_name: '',
  image_tag: 'v1.0.0',
  image_digest: '',
  git_commit: '',
})

// Promote to prod modal (requires frozen bundle)
const prodPromoteModalOpen = ref(false)
const promoting = ref(false)
const prodPromoteError = ref('')
const promoteSourceImage = ref<ImageRecordLike | null>(null)
const selectedBundleId = ref<number | ''>('')

const selectedAppId = computed(() => appContext.selectedAppId)

const devImages = computed(() => images.value.filter((i) => i.env === 'dev'))
const preprodImages = computed(() => images.value.filter((i) => i.env === 'preprod'))
const prodImages = computed(() => images.value.filter((i) => i.env === 'prod'))

const imageMap = computed<Record<number, ImageRecordLike>>(() => {
  const m: Record<number, ImageRecordLike> = {}
  for (const img of images.value) m[img.id] = img
  return m
})

const matchingBundlesForSource = computed(() => {
  if (!promoteSourceImage.value) return []
  const digest = promoteSourceImage.value.image_digest.toLowerCase()
  return bundles.value.filter((b) => b.image_digest.toLowerCase() === digest)
})

const canRegisterDev = computed(() => {
  if (auth.isAdmin) return true
  const roles = detail.value?.my_roles ?? appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.includes('dev') || roles.includes('ops')
})

const canPromoteToProd = computed(() => {
  if (auth.isAdmin) return true
  const roles = detail.value?.my_roles ?? appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.includes('ops')
})

function isDigestConsistent(prom: ImagePromotionItem): boolean {
  const src = imageMap.value[prom.source_image_id]
  const dst = imageMap.value[prom.target_image_id]
  if (!src || !dst) return true
  return (
    src.image_digest.toLowerCase() === prom.image_digest.toLowerCase() &&
    dst.image_digest.toLowerCase() === prom.image_digest.toLowerCase()
  )
}

function fillRandomDigest(): void {
  const hex = Array.from({ length: 64 }, () => Math.floor(Math.random() * 16).toString(16)).join('')
  devForm.image_digest = `sha256:${hex}`
}

async function loadAll(): Promise<void> {
  const appId = selectedAppId.value
  const token = registryLatest.begin()
  if (!appId) {
    detail.value = null
    images.value = []
    promotions.value = []
    bundles.value = []
    return
  }

  loading.value = true
  try {
    const [appRes, imgRes, promRes, bundleRes] = await Promise.all([
      getAppDetail(appId),
      listRegistryImages(appId),
      listImagePromotions(appId),
      listReleaseBundles(appId),
    ])
    if (!registryLatest.isCurrent(token)) return
    detail.value = appRes
    images.value = imgRes as ImageRecordLike[]
    promotions.value = promRes
    bundles.value = bundleRes
  } catch (err) {
    if (registryLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '加载镜像仓库数据失败', 'error')
    }
  } finally {
    if (registryLatest.isCurrent(token)) {
      loading.value = false
    }
  }
}

function openRegisterDevModal(): void {
  devError.value = ''
  devForm.image_name = detail.value?.code || appContext.selectedApp?.code || ''
  devForm.image_tag = 'v2026.05.01'
  devForm.image_digest = ''
  devForm.git_commit = 'main-head'
  devModalOpen.value = true
}

async function submitRegisterDev(): Promise<void> {
  const appId = selectedAppId.value
  if (!appId || registeringDev.value) return
  devError.value = ''
  if (!devForm.image_name.trim() || !devForm.image_tag.trim() || !devForm.image_digest.trim()) {
    devError.value = '请填写镜像名称、Tag 与 sha256:... Digest'
    return
  }

  registeringDev.value = true
  try {
    await registerDevImage({
      app_id: appId,
      env: 'dev',
      image_name: devForm.image_name.trim(),
      image_tag: devForm.image_tag.trim(),
      image_digest: devForm.image_digest.trim(),
      git_commit: devForm.git_commit.trim(),
    })
    devModalOpen.value = false
    ui.notify('dev 开发镜像登记成功并已锁定 SHA256 Digest', 'success')
    await loadAll()
  } catch (err) {
    devError.value = (err as Error).message || '登记 dev 镜像失败'
  } finally {
    registeringDev.value = false
  }
}

async function handlePromoteDevToPreprod(img: ImageRecordLike): Promise<void> {
  const appId = selectedAppId.value
  if (!appId) return
  try {
    await promoteRegistryImage({
      app_id: appId,
      source_image_id: img.id,
      target_env: 'preprod',
      expected_digest: img.image_digest,
    })
    ui.notify(`镜像 ${img.image_name}:${img.image_tag} 已按 Digest 一致晋级至 preprod`, 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || 'dev -> preprod 晋级失败', 'error')
  }
}

function openPromoteToProdModal(img: ImageRecordLike): void {
  prodPromoteError.value = ''
  promoteSourceImage.value = img
  const matched = bundles.value.filter((b) => b.image_digest.toLowerCase() === img.image_digest.toLowerCase())
  selectedBundleId.value = matched[0]?.id ?? ''
  prodPromoteModalOpen.value = true
}

async function submitPromoteToProd(): Promise<void> {
  const appId = selectedAppId.value
  if (!appId || !promoteSourceImage.value || promoting.value) return
  prodPromoteError.value = ''
  if (!selectedBundleId.value) {
    prodPromoteError.value = '晋级生产镜像库必须选择经测试签核且 Digest 一致的冻结发布包'
    return
  }

  promoting.value = true
  try {
    await promoteRegistryImage({
      app_id: appId,
      source_image_id: promoteSourceImage.value.id,
      target_env: 'prod',
      bundle_id: Number(selectedBundleId.value),
      expected_digest: promoteSourceImage.value.image_digest,
    })
    prodPromoteModalOpen.value = false
    ui.notify('生产镜像晋级成功，SHA256 Digest 校验一致', 'success')
    await loadAll()
  } catch (err) {
    prodPromoteError.value = (err as Error).message || '晋级生产失败'
  } finally {
    promoting.value = false
  }
}

watch(
  selectedAppId,
  () => {
    void loadAll()
  },
  { immediate: true },
)
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="三环境镜像仓库"
      description="按 dev（开发）→ preprod（模拟生产）→ prod（生产受控）严格隔离与晋级；生产库严禁手工直推，必须携带测试签核冻结发布包并保持 SHA256 Digest 不可变。"
    >
      <template #actions>
        <button
          v-if="selectedAppId"
          type="button"
          class="btn btn-secondary btn-sm"
          :disabled="loading"
          @click="loadAll"
        >
          <RefreshCw class="h-3.5 w-3.5" />
          <span>{{ loading ? '刷新中...' : '刷新镜像库' }}</span>
        </button>
        <button
          v-if="selectedAppId && canRegisterDev"
          type="button"
          data-testid="register-dev-image-btn"
          class="btn btn-primary btn-sm"
          @click="openRegisterDevModal"
        >
          <Plus class="h-3.5 w-3.5" />
          <span>登记 dev 镜像</span>
        </button>
      </template>
    </PageHeader>

    <!-- Global View Prompt -->
    <template v-if="selectedAppId === null">
      <div class="info-callout flex items-center gap-2">
        <Globe class="h-4 w-4 text-ink-brand" />
        <span>镜像仓库按业务系统隔离管理。请从左侧应用菜单选择应用，或点击下方卡片查看三环境镜像库。</span>
      </div>

      <div
        v-if="appContext.authorizedApps.length === 0"
        class="surface-card p-10 text-center text-xs text-ink-muted"
      >
        暂无已授权业务系统。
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
          <div class="tabular-mono text-[11px] text-ink-muted">{{ app.prod_registry || '未配置 prod 仓库地址' }}</div>
        </button>
      </div>
    </template>

    <!-- Three-Tier Registries Workspace -->
    <template v-else>
      <!-- Env View Switcher -->
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="result-tabs" role="tablist" aria-label="镜像库分栏切换">
          <button
            type="button"
            role="tab"
            class="result-tab"
            :class="{ 'result-tab-active': activeEnvView === 'all' }"
            @click="activeEnvView = 'all'"
          >
            三环境全景 ({{ images.length }})
          </button>
          <button
            type="button"
            role="tab"
            class="result-tab"
            :class="{ 'result-tab-active': activeEnvView === 'dev' }"
            @click="activeEnvView = 'dev'"
          >
            DEV 开发镜像库 ({{ devImages.length }})
          </button>
          <button
            type="button"
            role="tab"
            class="result-tab"
            :class="{ 'result-tab-active': activeEnvView === 'preprod' }"
            @click="activeEnvView = 'preprod'"
          >
            PREPROD 模拟生产库 ({{ preprodImages.length }})
          </button>
          <button
            type="button"
            role="tab"
            class="result-tab"
            :class="{ 'result-tab-active': activeEnvView === 'prod' }"
            @click="activeEnvView = 'prod'"
          >
            PROD 生产镜像库 ({{ prodImages.length }})
          </button>
        </div>
      </div>

      <!-- Three Environment Columns -->
      <div
        class="grid grid-cols-1 gap-4"
        :class="activeEnvView === 'all' ? 'xl:grid-cols-3' : 'grid-cols-1'"
      >
        <!-- DEV Column -->
        <div v-if="activeEnvView === 'all' || activeEnvView === 'dev'" class="surface-card flex flex-col gap-3 p-4">
          <div class="border-b border-line pb-2.5">
            <div class="flex items-center justify-between gap-2">
              <span class="env-pill env-pill-dev">DEV · 开发镜像库</span>
              <span class="tabular-mono text-xs text-ink-subtle">{{ devImages.length }} 个制品</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-[11px] text-ink-muted">
              {{ detail?.dev_registry || 'sim://dev-registry.bank.local' }}
            </div>
          </div>

          <div v-if="devImages.length === 0" class="py-8 text-center text-xs text-ink-subtle">
            暂无开发镜像，点击右上角「登记 dev 镜像」或通过流水线推送
          </div>
          <div v-else class="space-y-2.5">
            <div
              v-for="img in devImages"
              :key="img.id"
              class="rounded-card border border-line bg-surface-raised p-3 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="font-semibold text-ink-strong">{{ img.image_name }}:{{ img.image_tag }}</span>
                <span class="tabular-mono text-[10px] text-ink-subtle">#{{ img.id }}</span>
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ img.image_digest }}</div>
              <div class="mt-2 flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
                <span>{{ img.pushed_by || img.created_by || 'ci' }} · {{ fmtTime(img.created_at) }}</span>
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  @click="handlePromoteDevToPreprod(img)"
                >
                  <span>晋级 preprod</span>
                  <ArrowRight class="h-3 w-3" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- PREPROD Column -->
        <div v-if="activeEnvView === 'all' || activeEnvView === 'preprod'" class="surface-card flex flex-col gap-3 p-4">
          <div class="border-b border-line pb-2.5">
            <div class="flex items-center justify-between gap-2">
              <span class="env-pill env-pill-preprod">PREPROD · 模拟生产镜像库</span>
              <span class="tabular-mono text-xs text-ink-subtle">{{ preprodImages.length }} 个制品</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-[11px] text-ink-muted">
              {{ detail?.preprod_registry || 'sim://preprod-registry.bank.local' }}
            </div>
          </div>

          <div v-if="preprodImages.length === 0" class="py-8 text-center text-xs text-ink-subtle">
            暂无模拟生产镜像，请从 dev 镜像库按 Digest 晋级
          </div>
          <div v-else class="space-y-2.5">
            <div
              v-for="img in preprodImages"
              :key="img.id"
              class="rounded-card border border-line bg-surface-raised p-3 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="font-semibold text-ink-strong">{{ img.image_name }}:{{ img.image_tag }}</span>
                <span class="tabular-mono text-[10px] text-ink-subtle">
                  #{{ img.id }} (源自 #{{ img.source_image_id ?? '—' }})
                </span>
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ img.image_digest }}</div>
              <div class="mt-2 flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
                <span>{{ img.pushed_by || img.created_by || 'ci' }} · {{ fmtTime(img.created_at) }}</span>
                <button
                  v-if="canPromoteToProd"
                  type="button"
                  class="btn btn-primary btn-sm"
                  @click="openPromoteToProdModal(img)"
                >
                  <span>晋级 prod</span>
                  <ArrowRight class="h-3 w-3" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- PROD Column (Strictly No Direct Manual Push) -->
        <div v-if="activeEnvView === 'all' || activeEnvView === 'prod'" class="surface-card flex flex-col gap-3 p-4">
          <div class="border-b border-line pb-2.5">
            <div class="flex items-center justify-between gap-2">
              <span class="env-pill env-pill-prod">PROD · 生产镜像库</span>
              <span class="tabular-mono text-xs text-ink-subtle">{{ prodImages.length }} 个制品</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-[11px] text-ink-muted">
              {{ detail?.prod_registry || 'sim://prod-registry.bank.local' }}
            </div>
          </div>

          <div
            data-testid="prod-push-forbidden-notice"
            class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11px] text-status-danger"
          >
            <ShieldAlert class="mr-1 inline h-3.5 w-3.5" />
            <strong>红线受控：prod 禁止手工直推。</strong>仅接受经测试二次比对签核的冻结发布包 (ReleaseBundle) 按 SHA256 Digest 不可变晋级。
          </div>

          <div v-if="prodImages.length === 0" class="py-6 text-center text-xs text-ink-subtle">
            暂无生产镜像
          </div>
          <div v-else class="space-y-2.5">
            <div
              v-for="img in prodImages"
              :key="img.id"
              class="rounded-card border border-line bg-surface-raised p-3 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="flex items-center gap-1 font-semibold text-ink-strong">
                  <Lock class="h-3 w-3 text-status-success" />
                  {{ img.image_name }}:{{ img.image_tag }}
                </span>
                <span class="tabular-mono text-[10px] text-ink-subtle">
                  #{{ img.id }} (源自 #{{ img.source_image_id ?? '—' }})
                </span>
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ img.image_digest }}</div>
              <div class="mt-2 text-[11px] text-ink-subtle">
                放行：{{ img.pushed_by || img.created_by || 'ops' }} · {{ fmtTime(img.created_at) }}
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Promotion Audit Ledger & Digest Consistency -->
      <div class="table-shell">
        <div class="flex items-center justify-between border-b border-line bg-surface-raised px-4 py-2.5">
          <div class="flex items-center gap-2">
            <Layers class="h-4 w-4 text-ink-brand" />
            <h3 class="text-sm font-semibold text-ink-strong">镜像晋级流水与 SHA256 Digest 一致性审计</h3>
          </div>
          <span class="tabular-mono text-xs text-ink-subtle">共 {{ promotions.length }} 条晋级记录</span>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2.5">晋级路径</th>
                <th class="px-4 py-2.5">镜像 ID 链路</th>
                <th class="px-4 py-2.5">锁定 SHA256 Digest</th>
                <th class="px-4 py-2.5">关联冻结包 / 模式</th>
                <th class="px-4 py-2.5">一致性核验</th>
                <th class="px-4 py-2.5">操作人 / 时间</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="promotions.length === 0">
                <td colspan="6" class="px-4 py-8 text-center text-ink-subtle">暂无镜像晋级流水记录</td>
              </tr>
              <tr v-for="prom in promotions" :key="prom.id" class="hover:bg-surface-hover/60">
                <td class="px-4 py-2.5">
                  <div class="flex items-center gap-1.5">
                    <span class="env-pill" :class="`env-pill-${prom.source_env}`">{{ prom.source_env.toUpperCase() }}</span>
                    <ArrowRight class="h-3 w-3 text-ink-subtle" />
                    <span class="env-pill" :class="`env-pill-${prom.target_env}`">{{ prom.target_env.toUpperCase() }}</span>
                  </div>
                </td>
                <td class="tabular-mono px-4 py-2.5 text-ink">
                  #{{ prom.source_image_id }} → #{{ prom.target_image_id }}
                </td>
                <td class="tabular-mono max-w-xs break-all px-4 py-2.5 text-[11px] text-ink-muted">
                  {{ prom.image_digest }}
                </td>
                <td class="px-4 py-2.5 text-[11px]">
                  <span v-if="prom.bundle_id" class="code-inline mr-1">Bundle #{{ prom.bundle_id }}</span>
                  <span class="text-ink-subtle">{{ prom.mode }}</span>
                </td>
                <td class="px-4 py-2.5">
                  <StatusBadge
                    :tone="isDigestConsistent(prom) ? 'success' : 'danger'"
                    :label="isDigestConsistent(prom) ? 'Digest 严格一致' : 'Digest 异常'"
                  />
                </td>
                <td class="px-4 py-2.5 text-[11px] text-ink-muted">
                  <div>{{ prom.promoted_by }}</div>
                  <div class="tabular-mono text-ink-subtle">{{ fmtTime(prom.created_at) }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <!-- Register Dev Image Modal -->
    <BaseModal
      v-if="devModalOpen"
      title="登记开发环境 (dev) 镜像"
      width-class="max-w-lg"
      :close-on-overlay="false"
      @close="devModalOpen = false"
    >
      <form id="register-dev-image-form" class="space-y-3 text-ink" @submit.prevent="submitRegisterDev">
        <div
          v-if="devError"
          role="alert"
          class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ devError }}
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">镜像名称 *</label>
            <input v-model="devForm.image_name" type="text" class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono" />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">镜像 Tag *</label>
            <input v-model="devForm.image_tag" type="text" class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono" />
          </div>
        </div>
        <div>
          <div class="mb-1 flex items-center justify-between">
            <label class="text-xs font-medium text-ink-muted">SHA256 Digest (sha256:64位十六进制) *</label>
            <button type="button" class="text-[11px] text-ink-brand underline" @click="fillRandomDigest">
              生成演练 Digest
            </button>
          </div>
          <input
            v-model="devForm.image_digest"
            type="text"
            placeholder="sha256:..."
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">Git Commit</label>
          <input v-model="devForm.git_commit" type="text" class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono" />
        </div>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="devModalOpen = false">取消</button>
        <button type="submit" form="register-dev-image-form" class="btn btn-primary btn-sm" :disabled="registeringDev">
          {{ registeringDev ? '登记中...' : '登记至 dev 镜像库' }}
        </button>
      </template>
    </BaseModal>

    <!-- Promote Preprod -> Prod Modal -->
    <BaseModal
      v-if="prodPromoteModalOpen"
      title="晋级生产镜像库 (preprod → prod)"
      width-class="max-w-lg"
      :close-on-overlay="false"
      @close="prodPromoteModalOpen = false"
    >
      <div class="space-y-3 text-ink">
        <div class="info-callout text-[11px]">
          <CheckCircle2 class="mr-1 inline h-3.5 w-3.5" />
          生产晋级必须绑定已通过测试二次比对且 SHA256 Digest 完全一致的冻结发布包 (ReleaseBundle)。
        </div>
        <div v-if="prodPromoteError" role="alert" class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger">
          {{ prodPromoteError }}
        </div>
        <div v-if="promoteSourceImage" class="rounded-control border border-line bg-surface-raised p-2.5 text-xs">
          <div class="font-semibold text-ink-strong">
            源镜像：{{ promoteSourceImage.image_name }}:{{ promoteSourceImage.image_tag }}
          </div>
          <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ promoteSourceImage.image_digest }}</div>
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">选择匹配的冻结发布包 *</label>
          <select v-model="selectedBundleId" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="">请选择冻结 ReleaseBundle</option>
            <option v-for="b in matchingBundlesForSource" :key="b.id" :value="b.id">
              Bundle #{{ b.id }} · {{ b.version_ref }} (QA: {{ b.qa_signed_by }})
            </option>
          </select>
          <p v-if="matchingBundlesForSource.length === 0" class="mt-1 text-[11px] text-status-danger">
            未找到匹配该镜像 Digest 的冻结发布包，请先在「研发发布 → 变更与测试比对」完成 QA 签核冻结。
          </p>
        </div>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="prodPromoteModalOpen = false">取消</button>
        <button
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="promoting || !selectedBundleId"
          @click="submitPromoteToProd"
        >
          {{ promoting ? '晋级中...' : '确认晋级至 prod' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>
