<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Activity, ExternalLink, GitBranch, Play, RefreshCw, Rocket, RotateCw, Settings, Server } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import {
  dispatchGiteaAction,
  getPaasConfig,
  getPaasOverview,
  listCoolifyDeployments,
  restartCoolifyApp,
  testPaasConnectivity,
  triggerCoolifyDeploy,
  updatePaasConfig,
  type CoolifyDeploymentItem,
  type PaasOverviewResponse,
} from '@/api/paas'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()

const isAdmin = computed(() => auth.user?.role === 'admin')
const canOperate = computed(() => ['admin', 'operator'].includes(auth.user?.role ?? ''))

const loading = ref(false)
const overview = ref<PaasOverviewResponse | null>(null)
const actionBusyUuid = ref('')

// Coolify deployments drawer
const activeDeployAppUuid = ref('')
const deploymentsLoading = ref(false)
const deployments = ref<CoolifyDeploymentItem[]>([])

// Admin config modal
const configModalOpen = ref(false)
const savingConfig = ref(false)
const testingConfig = ref(false)
const testResult = ref<{
  gitea: { ok: boolean; detail: string }
  coolify: { ok: boolean; detail: string }
  traefik: { ok: boolean; detail: string }
} | null>(null)
const configForm = reactive({
  gitea_url: '',
  gitea_token: '',
  coolify_url: '',
  coolify_token: '',
  traefik_api_url: '',
  enabled: true,
})

async function loadOverview() {
  loading.value = true
  try {
    overview.value = await getPaasOverview()
  } catch (err) {
    ui.notify((err as Error).message || '加载 PaaS 概览失败', 'error')
  } finally {
    loading.value = false
  }
}

async function openConfigModal() {
  configModalOpen.value = true
  testResult.value = null
  try {
    const cfg = await getPaasConfig()
    configForm.gitea_url = cfg.gitea_url
    configForm.gitea_token = cfg.gitea_token
    configForm.coolify_url = cfg.coolify_url
    configForm.coolify_token = cfg.coolify_token
    configForm.traefik_api_url = cfg.traefik_api_url
    configForm.enabled = cfg.enabled
  } catch (err) {
    ui.notify((err as Error).message || '读取 PaaS 配置失败', 'error')
  }
}

async function handleSaveConfig() {
  savingConfig.value = true
  try {
    await updatePaasConfig({ ...configForm })
    ui.notify('PaaS 集成配置已加密保存', 'success')
    configModalOpen.value = false
    await loadOverview()
  } catch (err) {
    ui.notify((err as Error).message || '保存失败', 'error')
  } finally {
    savingConfig.value = false
  }
}

async function handleTestConnectivity() {
  testingConfig.value = true
  try {
    testResult.value = await testPaasConnectivity()
  } catch (err) {
    ui.notify((err as Error).message || '连通性测试失败', 'error')
  } finally {
    testingConfig.value = false
  }
}

async function handleDeploy(appUuid: string) {
  if (!appUuid) return
  actionBusyUuid.value = appUuid
  try {
    const res = await triggerCoolifyDeploy(appUuid)
    ui.notify(`${res.message} (${res.deployment_uuid || appUuid})`, 'success')
    await loadOverview()
  } catch (err) {
    ui.notify((err as Error).message || '触发部署失败', 'error')
  } finally {
    actionBusyUuid.value = ''
  }
}

async function handleRestart(appUuid: string) {
  if (!appUuid) return
  actionBusyUuid.value = appUuid
  try {
    const res = await restartCoolifyApp(appUuid)
    ui.notify(res.message, 'success')
    await loadOverview()
  } catch (err) {
    ui.notify((err as Error).message || '重启失败', 'error')
  } finally {
    actionBusyUuid.value = ''
  }
}

async function handleDispatchActions(giteaRepo: string) {
  if (!giteaRepo.includes('/')) return
  const [owner, repo] = giteaRepo.split('/', 2)
  actionBusyUuid.value = giteaRepo
  try {
    await dispatchGiteaAction(owner, repo)
    ui.notify(`已触发 ${giteaRepo} Gitea Actions 流水线`, 'success')
    await loadOverview()
  } catch (err) {
    ui.notify((err as Error).message || '触发 Actions 失败', 'error')
  } finally {
    actionBusyUuid.value = ''
  }
}

async function openDeployments(appUuid: string) {
  activeDeployAppUuid.value = appUuid
  deploymentsLoading.value = true
  try {
    const res = await listCoolifyDeployments(appUuid)
    deployments.value = res.items
  } catch (err) {
    ui.notify((err as Error).message || '读取部署历史失败', 'error')
  } finally {
    deploymentsLoading.value = false
  }
}

onMounted(() => {
  void loadOverview()
})
</script>

<template>
  <div class="space-y-4">
    <!-- Top Pipeline Chain Bar -->
    <div class="surface-card p-4">
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div>
          <h3 class="text-sm font-semibold text-ink-strong">
            单节点 PaaS 交付链路 · Gitea → Gitea Actions → Coolify → Traefik
          </h3>
          <p class="mt-0.5 text-xs text-ink-subtle">
            统一纳管源码仓库、自动化 CI Runner、Coolify 容器构建与 Traefik 域名路由。
          </p>
        </div>
        <div class="flex items-center gap-2">
          <button type="button" class="btn btn-ghost btn-sm" :disabled="loading" @click="loadOverview">
            <RefreshCw class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" />
            <span>刷新状态</span>
          </button>
          <button
            v-if="isAdmin"
            type="button"
            data-testid="paas-config-btn"
            class="btn btn-secondary btn-sm"
            @click="openConfigModal"
          >
            <Settings class="h-3.5 w-3.5" />
            <span>集成配置</span>
          </button>
        </div>
      </div>

      <!-- Status Nodes -->
      <div class="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
        <div class="rounded-lg border border-line bg-surface-subtle p-3">
          <div class="flex items-center justify-between">
            <span class="flex items-center gap-1.5 text-xs font-semibold text-ink-strong">
              <GitBranch class="h-3.5 w-3.5 text-accent" />
              Gitea + Actions
            </span>
            <StatusBadge
              :tone="overview?.gitea.ok ? 'success' : 'warning'"
              :label="overview?.gitea.ok ? '已连接' : overview?.gitea.configured ? '异常' : '未配置'"
            />
          </div>
          <p class="mt-1 truncate font-mono text-[11px] text-ink-subtle">
            {{ overview?.urls.gitea || '未配置 OPS_GITEA_URL' }}
          </p>
        </div>

        <div class="rounded-lg border border-line bg-surface-subtle p-3">
          <div class="flex items-center justify-between">
            <span class="flex items-center gap-1.5 text-xs font-semibold text-ink-strong">
              <Server class="h-3.5 w-3.5 text-accent" />
              Coolify PaaS
            </span>
            <StatusBadge
              :tone="overview?.coolify.ok ? 'success' : 'warning'"
              :label="overview?.coolify.ok ? '已连接' : overview?.coolify.configured ? '异常' : '未配置'"
            />
          </div>
          <p class="mt-1 truncate font-mono text-[11px] text-ink-subtle">
            {{ overview?.urls.coolify || '未配置 OPS_COOLIFY_URL' }}
          </p>
        </div>

        <div class="rounded-lg border border-line bg-surface-subtle p-3">
          <div class="flex items-center justify-between">
            <span class="flex items-center gap-1.5 text-xs font-semibold text-ink-strong">
              <Activity class="h-3.5 w-3.5 text-accent" />
              Traefik 路由探活
            </span>
            <StatusBadge
              :tone="overview?.apps.some((a) => a.health.ok) ? 'success' : 'neutral'"
              :label="`${overview?.apps.filter((a) => a.health.ok).length ?? 0} / ${overview?.apps.length ?? 0} 在线`"
            />
          </div>
          <p class="mt-1 truncate font-mono text-[11px] text-ink-subtle">
            {{ overview?.urls.traefik_api || '域名 /healthz 主动探活模式' }}
          </p>
        </div>
      </div>
    </div>

    <!-- Managed PaaS Applications -->
    <div class="surface-card p-4 space-y-3">
      <div class="flex items-center justify-between">
        <h4 class="text-xs font-semibold uppercase tracking-wider text-ink-subtle">纳管 PaaS 应用与实时交付状态</h4>
      </div>

      <div v-if="!overview || overview.apps.length === 0" class="py-8 text-center text-xs text-ink-subtle">
        暂无绑定 Gitea / Coolify / Traefik 的应用。请在「应用档案 → 编辑 GitOps 绑定」中配置
        `gitea_repo`、`coolify_app_uuid` 或 `traefik_domain`。
      </div>

      <div v-else class="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div
          v-for="item in overview.apps"
          :key="item.app_id"
          class="rounded-lg border border-line bg-surface-subtle p-3.5 space-y-2.5"
        >
          <div class="flex items-start justify-between gap-2">
            <div>
              <div class="flex items-center gap-2">
                <span class="text-sm font-semibold text-ink-strong">{{ item.name }}</span>
                <span class="rounded bg-surface-elevated px-1.5 py-0.5 font-mono text-[10px] text-ink-subtle">
                  {{ item.code }}
                </span>
              </div>
              <div class="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-ink-subtle">
                <a
                  v-if="item.traefik_domain"
                  :href="item.health.url || `http://${item.traefik_domain}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="inline-flex items-center gap-1 font-mono text-accent hover:underline"
                >
                  <span>{{ item.traefik_domain }}</span>
                  <ExternalLink class="h-3 w-3" />
                </a>
                <span v-if="item.gitea_repo" class="font-mono">· {{ item.gitea_repo }}</span>
              </div>
            </div>
            <div class="flex items-center gap-1.5">
              <StatusBadge
                :tone="item.health.ok ? 'success' : 'warning'"
                :label="item.health.ok ? `HTTP ${item.health.status_code ?? 200}` : '未就绪'"
              />
              <StatusBadge
                :tone="item.coolify_status.includes('running') ? 'success' : 'neutral'"
                :label="item.coolify_status"
              />
            </div>
          </div>

          <!-- Recent Gitea Actions -->
          <div v-if="item.recent_actions.length > 0" class="space-y-1 border-t border-line/60 pt-2">
            <div class="text-[10px] font-medium text-ink-subtle">最近 Gitea Actions 运行</div>
            <div v-for="run in item.recent_actions" :key="run.id" class="flex items-center justify-between text-[11px]">
              <span class="truncate text-ink">{{ run.name }} ({{ run.head_branch }} · {{ run.head_sha }})</span>
              <StatusBadge
                :tone="run.conclusion === 'success' ? 'success' : run.status === 'running' ? 'info' : 'warning'"
                :label="run.conclusion || run.status || 'unknown'"
              />
            </div>
          </div>

          <!-- Actions Bar -->
          <div class="flex flex-wrap items-center justify-end gap-2 border-t border-line/60 pt-2">
            <button
              v-if="canOperate && item.gitea_repo"
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="actionBusyUuid === item.gitea_repo"
              @click="handleDispatchActions(item.gitea_repo)"
            >
              <Play class="h-3 w-3" />
              <span>触发 Actions</span>
            </button>
            <button
              v-if="item.coolify_app_uuid"
              type="button"
              class="btn btn-ghost btn-sm"
              @click="openDeployments(item.coolify_app_uuid)"
            >
              <span>部署记录</span>
            </button>
            <button
              v-if="canOperate && item.coolify_app_uuid"
              type="button"
              class="btn btn-secondary btn-sm"
              :disabled="actionBusyUuid === item.coolify_app_uuid"
              @click="handleRestart(item.coolify_app_uuid)"
            >
              <RotateCw class="h-3 w-3" />
              <span>重启</span>
            </button>
            <button
              v-if="canOperate && item.coolify_app_uuid"
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="actionBusyUuid === item.coolify_app_uuid"
              @click="handleDeploy(item.coolify_app_uuid)"
            >
              <Rocket class="h-3 w-3" />
              <span>Coolify 部署</span>
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Coolify Deployments List -->
    <div v-if="activeDeployAppUuid" class="surface-card p-4 space-y-2">
      <div class="flex items-center justify-between">
        <h4 class="text-xs font-semibold text-ink-strong">Coolify 部署记录 ({{ activeDeployAppUuid }})</h4>
        <button type="button" class="btn btn-ghost btn-sm" @click="activeDeployAppUuid = ''">关闭</button>
      </div>
      <div v-if="deploymentsLoading" class="py-4 text-xs text-ink-subtle">加载中...</div>
      <div v-else-if="deployments.length === 0" class="py-4 text-xs text-ink-subtle">暂无部署记录</div>
      <div v-else class="divide-y divide-line">
        <div
          v-for="dep in deployments"
          :key="dep.deployment_uuid"
          class="flex items-center justify-between py-2 text-xs"
        >
          <span class="font-mono text-ink">{{ dep.deployment_uuid }} ({{ dep.commit || '-' }})</span>
          <StatusBadge :tone="dep.status === 'finished' ? 'success' : 'info'" :label="dep.status" />
        </div>
      </div>
    </div>

    <!-- Admin Config Modal -->
    <div v-if="configModalOpen" class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div class="surface-card w-full max-w-lg space-y-4 p-5">
        <div class="flex items-center justify-between border-b border-line pb-2">
          <h3 class="text-sm font-semibold text-ink-strong">PaaS / GitOps 集成配置</h3>
          <button type="button" class="btn btn-ghost btn-sm" @click="configModalOpen = false">关闭</button>
        </div>
        <div class="space-y-3 text-xs">
          <div>
            <label class="mb-1 block text-ink-subtle">Gitea URL</label>
            <input v-model="configForm.gitea_url" class="input-field w-full" placeholder="http://localhost:3001" />
          </div>
          <div>
            <label class="mb-1 block text-ink-subtle">Gitea API Token</label>
            <input
              v-model="configForm.gitea_token"
              type="password"
              class="input-field w-full"
              placeholder="留空或保持 ****** 不修改"
            />
          </div>
          <div>
            <label class="mb-1 block text-ink-subtle">Coolify URL</label>
            <input v-model="configForm.coolify_url" class="input-field w-full" placeholder="http://localhost:18000" />
          </div>
          <div>
            <label class="mb-1 block text-ink-subtle">Coolify API Token</label>
            <input
              v-model="configForm.coolify_token"
              type="password"
              class="input-field w-full"
              placeholder="留空或保持 ****** 不修改"
            />
          </div>
          <div>
            <label class="mb-1 block text-ink-subtle">Traefik API URL (可选)</label>
            <input
              v-model="configForm.traefik_api_url"
              class="input-field w-full"
              placeholder="http://localhost:8080"
            />
          </div>
        </div>
        <div v-if="testResult" class="rounded border border-line bg-surface-subtle p-2.5 text-[11px] space-y-1">
          <div>Gitea: {{ testResult.gitea.ok ? '正常' : '失败' }} — {{ testResult.gitea.detail }}</div>
          <div>Coolify: {{ testResult.coolify.ok ? '正常' : '失败' }} — {{ testResult.coolify.detail }}</div>
          <div>Traefik: {{ testResult.traefik.ok ? '正常' : '未连接' }} — {{ testResult.traefik.detail }}</div>
        </div>
        <div class="flex items-center justify-end gap-2 pt-2">
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            :disabled="testingConfig"
            @click="handleTestConnectivity"
          >
            {{ testingConfig ? '测试中...' : '测试连通性' }}
          </button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="savingConfig" @click="handleSaveConfig">
            {{ savingConfig ? '保存中...' : '保存配置' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
