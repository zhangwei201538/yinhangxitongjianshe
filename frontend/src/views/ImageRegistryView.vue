<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, GitBranch, Globe, Layers, Lock, Plus, RefreshCw, ShieldAlert } from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
import EnvSwitch from '@/components/shared/EnvSwitch.vue'
import { useCapabilities } from '@/composables/useCapabilities'
import { useLatestRequest } from '@/composables/usePolling'
import {
  getAppDetail,
  listImagePromotions,
  listRegistryImages,
  promoteRegistryImage,
  registerDevImage,
  type BankApplication,
  type ImagePromotionItem,
  type ImageRecordItem,
} from '@/api/bankPlatform'
import { useAppContextStore, type BankEnvScope } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type ImageRecordLike = ImageRecordItem & {
  pushed_by?: string
  image_ref?: string
}

const router = useRouter()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()
const { isSimulationRegistry, isCapabilitiesError } = useCapabilities()

const detail = ref<BankApplication | null>(null)
const images = ref<ImageRecordLike[]>([])
const promotions = ref<ImagePromotionItem[]>([])
const loading = ref(false)
const activeEnvView = computed<BankEnvScope>({
  get: () => appContext.selectedEnv,
  set: (val) => appContext.setEnv(val),
})
const registryLatest = useLatestRequest()

// Register dev image modal
const devModalOpen = ref(false)
const registeringDev = ref(false)
const devError = ref('')
const devForm = reactive({
  image_name: '',
  image_tag: '',
  image_digest: '',
  git_commit: '',
})

const selectedAppId = computed(() => appContext.selectedAppId)

const devImages = computed(() => images.value.filter((i) => i.env === 'dev'))
const preprodImages = computed(() => images.value.filter((i) => i.env === 'preprod'))
const prodImages = computed(() => images.value.filter((i) => i.env === 'prod'))

const imageMap = computed<Record<number, ImageRecordLike>>(() => {
  const m: Record<number, ImageRecordLike> = {}
  for (const img of images.value) m[img.id] = img
  return m
})

const canRegisterDev = computed(() => {
  if (auth.isAdmin) return true
  const roles = detail.value?.my_roles ?? appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.includes('dev') || roles.includes('ops')
})

function digestConsistencyMeta(prom: ImagePromotionItem): {
  tone: 'success' | 'danger' | 'neutral'
  label: string
} {
  const src = imageMap.value[prom.source_image_id]
  const dst = imageMap.value[prom.target_image_id]
  if (!src?.image_digest || !dst?.image_digest || !prom.image_digest) {
    return { tone: 'neutral', label: '无法校验' }
  }
  const target = prom.image_digest.toLowerCase()
  const ok = src.image_digest.toLowerCase() === target && dst.image_digest.toLowerCase() === target
  return ok ? { tone: 'success', label: '一致' } : { tone: 'danger', label: '异常' }
}

function generateSimulationDigest(): void {
  const chars = '0123456789abcdef'
  let hex = ''
  for (let i = 0; i < 64; i += 1) {
    hex += chars[Math.floor(Math.random() * chars.length)]
  }
  devForm.image_digest = `sha256:${hex}`
}

function goConfigureRegistry(): void {
  void router.push({ path: '/apps', query: { edit: '1' } })
}

function goPipelineRelease(): void {
  void router.push({ path: '/dev-release', query: { tab: 'pipelines' } })
}

async function loadAll(): Promise<void> {
  const appId = selectedAppId.value
  const token = registryLatest.begin()
  if (!appId) {
    detail.value = null
    images.value = []
    promotions.value = []
    return
  }

  loading.value = true
  try {
    const [appRes, imgRes, promRes] = await Promise.all([
      getAppDetail(appId),
      listRegistryImages(appId),
      listImagePromotions(appId),
    ])
    if (!registryLatest.isCurrent(token)) return
    detail.value = appRes
    images.value = imgRes as ImageRecordLike[]
    promotions.value = promRes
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
  devForm.image_tag = ''
  devForm.image_digest = ''
  devForm.git_commit = ''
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

watch(
  selectedAppId,
  () => {
    detail.value = null
    images.value = []
    promotions.value = []
    devModalOpen.value = false
    void loadAll()
  },
  { immediate: true },
)

watch(
  () => appContext.selectedEnv,
  () => {
    if (selectedAppId.value) {
      void loadAll()
    }
  },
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

      <AppPicker mode="grid" empty-text="暂无已授权业务系统。">
        <template #card-meta="{ app }">
          <div class="tabular-mono text-[11px] text-ink-muted">{{ app.prod_registry || '未配置 prod 仓库地址' }}</div>
        </template>
      </AppPicker>
    </template>

    <!-- Three-Tier Registries Workspace -->
    <template v-else>
      <!-- Env View Switcher -->
      <div class="flex flex-wrap items-center justify-between gap-3">
        <EnvSwitch
          v-model="activeEnvView"
          test-id-prefix="registry-env"
          aria-label="镜像库分栏切换"
          :counts="{
            all: images.length,
            dev: devImages.length,
            preprod: preprodImages.length,
            prod: prodImages.length,
          }"
          @change="(val) => appContext.setEnv(val)"
        />
      </div>

      <!-- Three Environment Columns -->
      <div class="grid grid-cols-1 gap-4" :class="activeEnvView === 'all' ? 'xl:grid-cols-3' : 'grid-cols-1'">
        <!-- DEV Column -->
        <div v-if="activeEnvView === 'all' || activeEnvView === 'dev'" class="surface-card flex flex-col gap-3 p-4">
          <div class="border-b border-line pb-2.5">
            <div class="flex items-center justify-between gap-2">
              <span class="env-pill env-pill-dev">DEV · 开发镜像库</span>
              <span class="tabular-mono text-xs text-ink-subtle">{{ devImages.length }} 个制品</span>
            </div>
            <div class="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
              <span v-if="detail?.dev_registry" class="tabular-mono break-all">{{ detail.dev_registry }}</span>
              <template v-else>
                <StatusBadge tone="neutral" label="未配置" />
                <button
                  v-if="auth.isAdmin"
                  type="button"
                  data-testid="config-dev-registry-btn"
                  class="text-ink-brand underline"
                  @click="goConfigureRegistry"
                >
                  去应用档案配置
                </button>
              </template>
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
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="font-semibold text-ink-strong">{{ img.image_name }}:{{ img.image_tag }}</span>
                  <StatusBadge v-if="img.mode === 'simulation' || img.simulated" tone="warning" label="演练" />
                </div>
                <span class="tabular-mono text-[10px] text-ink-subtle">#{{ img.id }}</span>
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ img.image_digest }}</div>
              <div class="mt-2 flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
                <span>{{ img.pushed_by || img.created_by || '未记录' }} · {{ fmtTime(img.created_at) }}</span>
                <button
                  v-if="canRegisterDev"
                  type="button"
                  data-testid="promote-to-preprod-btn"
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
            <div class="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
              <span v-if="detail?.preprod_registry" class="tabular-mono break-all">{{ detail.preprod_registry }}</span>
              <template v-else>
                <StatusBadge tone="neutral" label="未配置" />
                <button
                  v-if="auth.isAdmin"
                  type="button"
                  data-testid="config-preprod-registry-btn"
                  class="text-ink-brand underline"
                  @click="goConfigureRegistry"
                >
                  去应用档案配置
                </button>
              </template>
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
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="font-semibold text-ink-strong">{{ img.image_name }}:{{ img.image_tag }}</span>
                  <StatusBadge v-if="img.mode === 'simulation' || img.simulated" tone="warning" label="演练" />
                </div>
                <span class="tabular-mono text-[10px] text-ink-subtle">
                  #{{ img.id }} (源自 #{{ img.source_image_id ?? '—' }})
                </span>
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ img.image_digest }}</div>
              <div class="mt-2 flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
                <span>{{ img.pushed_by || img.created_by || '未记录' }} · {{ fmtTime(img.created_at) }}</span>
                <button
                  type="button"
                  data-testid="guide-pipeline-prod-btn"
                  class="btn btn-secondary btn-sm"
                  @click="goPipelineRelease"
                >
                  <GitBranch class="h-3 w-3" />
                  <span>走流水线投产</span>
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
            <div class="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
              <span v-if="detail?.prod_registry" class="tabular-mono break-all">{{ detail.prod_registry }}</span>
              <template v-else>
                <StatusBadge tone="neutral" label="未配置" />
                <button
                  v-if="auth.isAdmin"
                  type="button"
                  data-testid="config-prod-registry-btn"
                  class="text-ink-brand underline"
                  @click="goConfigureRegistry"
                >
                  去应用档案配置
                </button>
              </template>
            </div>
          </div>

          <div
            data-testid="prod-push-forbidden-notice"
            class="space-y-2 rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2.5 text-[11px] text-status-danger"
          >
            <div>
              <ShieldAlert class="mr-1 inline h-3.5 w-3.5" />
              <strong>红线受控：prod 禁止手工直推或直接从仓库晋级。</strong>
              生产镜像必须通过可视化流水线完成 QA 测试二次比对签核与 Ops 审批门禁，携带冻结 ReleaseBundle 按 SHA256
              Digest 自动放行。
            </div>
            <button
              type="button"
              data-testid="prod-pipeline-guide-btn"
              class="btn btn-secondary btn-sm"
              @click="goPipelineRelease"
            >
              <GitBranch class="h-3 w-3" />
              <span>前往可视化流水线执行投产发布</span>
            </button>
          </div>

          <div v-if="prodImages.length === 0" class="py-6 text-center text-xs text-ink-subtle">暂无生产镜像</div>
          <div v-else class="space-y-2.5">
            <div
              v-for="img in prodImages"
              :key="img.id"
              class="rounded-card border border-line bg-surface-raised p-3 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="flex flex-wrap items-center gap-1.5 font-semibold text-ink-strong">
                  <Lock class="h-3 w-3 text-status-success" />
                  <span>{{ img.image_name }}:{{ img.image_tag }}</span>
                  <StatusBadge v-if="img.mode === 'simulation' || img.simulated" tone="warning" label="演练" />
                </span>
                <span class="tabular-mono text-[10px] text-ink-subtle">
                  #{{ img.id }} (源自 #{{ img.source_image_id ?? '—' }})
                </span>
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">{{ img.image_digest }}</div>
              <div class="mt-2 text-[11px] text-ink-subtle">
                放行：{{ img.pushed_by || img.created_by || '未记录' }} · {{ fmtTime(img.created_at) }}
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
                    <span class="env-pill" :class="`env-pill-${prom.source_env}`">{{
                      prom.source_env.toUpperCase()
                    }}</span>
                    <ArrowRight class="h-3 w-3 text-ink-subtle" />
                    <span class="env-pill" :class="`env-pill-${prom.target_env}`">{{
                      prom.target_env.toUpperCase()
                    }}</span>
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
                  <StatusBadge v-if="prom.mode === 'simulation'" tone="warning" label="演练" />
                  <span v-else class="text-ink-subtle">
                    {{ prom.mode === 'harbor' ? 'Harbor' : prom.mode || '未配置' }}
                  </span>
                </td>
                <td class="px-4 py-2.5">
                  <StatusBadge :tone="digestConsistencyMeta(prom).tone" :label="digestConsistencyMeta(prom).label" />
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
            <input
              v-model="devForm.image_name"
              type="text"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">镜像 Tag *</label>
            <input
              v-model="devForm.image_tag"
              type="text"
              placeholder="如 v1.0.0"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            />
          </div>
        </div>
        <div>
          <div class="mb-1 flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
              <label class="text-xs font-medium text-ink-muted">SHA256 Digest (sha256:64位十六进制) *</label>
              <StatusBadge
                v-if="isCapabilitiesError"
                data-testid="capabilities-error-badge"
                tone="danger"
                label="能力未知/不可用"
              />
              <StatusBadge v-else-if="isSimulationRegistry" tone="warning" label="演练" />
            </div>
            <button
              v-if="isSimulationRegistry"
              type="button"
              data-testid="generate-sim-digest-btn"
              class="btn btn-secondary btn-sm"
              @click="generateSimulationDigest"
            >
              生成演练 Digest（仅演练模式）
            </button>
          </div>
          <input
            v-model="devForm.image_digest"
            type="text"
            data-testid="dev-image-digest-input"
            placeholder="sha256:64位十六进制摘要"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">Git Commit（可选）</label>
          <input
            v-model="devForm.git_commit"
            type="text"
            placeholder="如 7 位或 40 位 Commit SHA"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          />
        </div>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="devModalOpen = false">取消</button>
        <button type="submit" form="register-dev-image-form" class="btn btn-primary btn-sm" :disabled="registeringDev">
          {{ registeringDev ? '登记中...' : '登记至 dev 镜像库' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>
