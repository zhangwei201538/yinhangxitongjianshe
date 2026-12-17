<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { navigateToSubsystem } from '@/config/subsystems'
import { Edit3, GitBranch, Globe, Layers, RefreshCw, Users } from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import AppAnnouncementModal from '@/components/apps/AppAnnouncementModal.vue'
import AppAnnouncementsPanel from '@/components/apps/AppAnnouncementsPanel.vue'
import AppArchitecturePanel from '@/components/apps/AppArchitecturePanel.vue'
import AppBindServersModal from '@/components/apps/AppBindServersModal.vue'
import AppBoundServersPanel from '@/components/apps/AppBoundServersPanel.vue'
import AppEditModal from '@/components/apps/AppEditModal.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
import { useLatestRequest } from '@/composables/usePolling'
import {
  deleteAppAnnouncement,
  getAppDetail,
  listAppAnnouncements,
  listAppMembers,
  listAppServers,
  updateAppArchitecture,
  uploadAppArchitecture,
  type AppAnnouncementItem,
  type BankApplication,
  type BoundServerItem,
  type MentionCandidateItem,
} from '@/api/bankPlatform'
import { getAccessToken } from '@/api/client'
import { useAppContextStore, type BankEnvScope } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const router = useRouter()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const detail = ref<BankApplication | null>(null)
const servers = ref<BoundServerItem[]>([])
const announcements = ref<AppAnnouncementItem[]>([])
const appMembers = ref<MentionCandidateItem[]>([])
const loading = ref(false)
const loadError = ref('')
const workspaceLatest = useLatestRequest()
const archImgLatest = useLatestRequest()

const serverEnvFilter = computed<BankEnvScope>({
  get: () => appContext.selectedEnv,
  set: (val) => appContext.setEnv(val),
})

// Architecture state
const archTab = ref<'mermaid' | 'image'>('mermaid')
const editingMermaid = ref(false)
const mermaidDraft = ref('')
const savingArch = ref(false)
const uploadingArch = ref(false)
const archBlobUrl = ref('')

const annModalOpen = ref(false)
const editingAnnouncement = ref<AppAnnouncementItem | null>(null)
const editAppModalOpen = ref(false)
const bindServersModalOpen = ref(false)

const canEditAppContent = computed(() => {
  if (auth.isAdmin) return true
  const roles = detail.value?.my_roles ?? appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.includes('dev') || roles.includes('ops')
})

const canManageAppProfile = computed(() => {
  if (auth.isAdmin) return true
  const roles = detail.value?.my_roles ?? appContext.selectedApp?.my_roles ?? []
  return roles.includes('ops')
})

// Modal flags already declared above

const filteredServers = computed(() => {
  if (serverEnvFilter.value === 'all') return servers.value
  return servers.value.filter((srv) => srv.env === serverEnvFilter.value)
})

const onlineServerCount = computed(() => servers.value.filter((s) => s.status === 'online').length)

function tierText(tier: string): string {
  const norm = (tier || '').toLowerCase()
  if (norm === 'tier1' || norm === 't1') return 'Tier-1 核心系统'
  if (norm === 'tier2' || norm === 't2') return 'Tier-2 重要系统'
  if (norm === 'tier3' || norm === 't3') return 'Tier-3 一般系统'
  return tier || 'Tier-2'
}

function revokeArchBlob(): void {
  if (archBlobUrl.value) {
    URL.revokeObjectURL(archBlobUrl.value)
    archBlobUrl.value = ''
  }
}

async function loadArchitectureImage(url: string, workspaceToken?: number): Promise<void> {
  const imgToken = archImgLatest.begin()
  revokeArchBlob()
  if (!url) return
  try {
    const headers: Record<string, string> = {}
    const token = getAccessToken()
    if (token) headers.Authorization = `Bearer ${token}`
    const resp = await fetch(url, { headers, credentials: 'same-origin' })
    if (!archImgLatest.isCurrent(imgToken)) return
    if (workspaceToken !== undefined && !workspaceLatest.isCurrent(workspaceToken)) return
    if (resp.ok) {
      const blob = await resp.blob()
      if (
        !archImgLatest.isCurrent(imgToken) ||
        (workspaceToken !== undefined && !workspaceLatest.isCurrent(workspaceToken))
      ) {
        return
      }
      revokeArchBlob()
      archBlobUrl.value = URL.createObjectURL(blob)
    }
  } catch {
    // Non-fatal in test/offline preview
  }
}

async function loadAppWorkspace(): Promise<void> {
  const appId = appContext.selectedAppId
  const token = workspaceLatest.begin()
  archImgLatest.begin()
  if (!appId) {
    detail.value = null
    servers.value = []
    announcements.value = []
    appMembers.value = []
    revokeArchBlob()
    return
  }

  loading.value = true
  loadError.value = ''
  try {
    const [appRes, srvRes, annRes] = await Promise.all([
      getAppDetail(appId),
      listAppServers(appId),
      listAppAnnouncements(appId),
    ])
    if (!workspaceLatest.isCurrent(token)) return
    detail.value = appRes
    servers.value = srvRes
    announcements.value = annRes
    archTab.value = appRes.architecture_type === 'image' ? 'image' : 'mermaid'
    mermaidDraft.value = appRes.architecture_mermaid || ''
    editingMermaid.value = false
    void listAppMembers(appId)
      .then((membersRes) => {
        if (workspaceLatest.isCurrent(token)) {
          appMembers.value = membersRes
        }
      })
      .catch(() => {
        if (workspaceLatest.isCurrent(token)) {
          appMembers.value = []
        }
      })
    if (appRes.architecture_image_url) {
      await loadArchitectureImage(appRes.architecture_image_url, token)
    } else {
      revokeArchBlob()
    }
  } catch (err) {
    if (workspaceLatest.isCurrent(token)) {
      loadError.value = (err as Error).message || '加载应用档案失败'
    }
  } finally {
    if (workspaceLatest.isCurrent(token)) {
      loading.value = false
    }
  }
}

function cancelEditMermaid(): void {
  mermaidDraft.value = detail.value?.architecture_mermaid || ''
  editingMermaid.value = false
}

async function saveMermaidArchitecture(): Promise<void> {
  if (!detail.value || savingArch.value) return
  savingArch.value = true
  try {
    const res = await updateAppArchitecture(detail.value.id, {
      architecture_type: 'mermaid',
      architecture_mermaid: mermaidDraft.value,
    })
    detail.value.architecture_type = res.architecture_type
    detail.value.architecture_mermaid = res.architecture_mermaid
    archTab.value = 'mermaid'
    editingMermaid.value = false
    ui.notify('Mermaid 系统架构图已保存', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '保存架构图失败', 'error')
  } finally {
    savingArch.value = false
  }
}

async function handleArchImageUpload(file: File): Promise<void> {
  if (!file || !detail.value) return

  uploadingArch.value = true
  try {
    const res = await uploadAppArchitecture(detail.value.id, file)
    detail.value.architecture_type = 'image'
    detail.value.architecture_image_url = res.architecture_image_url
    archTab.value = 'image'
    await loadArchitectureImage(res.architecture_image_url)
    ui.notify('系统架构图图片上传成功', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '上传架构图片失败', 'error')
  } finally {
    uploadingArch.value = false
  }
}

function openCreateAnnouncement(): void {
  editingAnnouncement.value = null
  annModalOpen.value = true
}

function openEditAnnouncement(ann: AppAnnouncementItem): void {
  editingAnnouncement.value = ann
  annModalOpen.value = true
}

function handleAnnouncementCreated(created: AppAnnouncementItem): void {
  announcements.value = [created, ...announcements.value]
  annModalOpen.value = false
  editingAnnouncement.value = null
}

function handleAnnouncementSaved(updated: AppAnnouncementItem): void {
  announcements.value = announcements.value.map((item) => (item.id === updated.id ? updated : item))
  annModalOpen.value = false
  editingAnnouncement.value = null
}

async function removeAnnouncement(ann: AppAnnouncementItem): Promise<void> {
  if (!detail.value) return
  const confirmed = await ui.confirmDialog({
    title: '删除维护公告',
    message: `确认删除公告「${ann.title}」？删除后不可恢复。`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!confirmed) return
  try {
    await deleteAppAnnouncement(detail.value.id, ann.id)
    announcements.value = announcements.value.filter((item) => item.id !== ann.id)
    ui.notify('维护公告已删除', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '删除维护公告失败', 'error')
  }
}

function jumpToServerObservability(srv: BoundServerItem): void {
  navigateToSubsystem('obs', `/monitor-collab?tab=observability&asset_id=${encodeURIComponent(String(srv.server_id))}`)
}

function jumpToServerSsh(srv: BoundServerItem): void {
  navigateToSubsystem('infra', `/ssh?asset_id=${encodeURIComponent(String(srv.server_id))}`)
}

function openEditAppModal(): void {
  if (!detail.value) return
  editAppModalOpen.value = true
}

function handleAppUpdated(updated: BankApplication): void {
  detail.value = updated
  editAppModalOpen.value = false
}

function openBindServersModal(): void {
  if (!detail.value) return
  bindServersModalOpen.value = true
}

function handleServersSaved(updated: BoundServerItem[]): void {
  servers.value = updated
  bindServersModalOpen.value = false
}

watch(
  () => appContext.selectedAppId,
  () => {
    detail.value = null
    servers.value = []
    announcements.value = []
    appMembers.value = []
    editingMermaid.value = false
    editAppModalOpen.value = false
    bindServersModalOpen.value = false
    annModalOpen.value = false
    editingAnnouncement.value = null
    revokeArchBlob()
    void loadAppWorkspace()
  },
  { immediate: true },
)

watch(
  () => appContext.selectedEnv,
  () => {
    if (appContext.selectedAppId) {
      void loadAppWorkspace()
    }
  },
)

watch(
  [() => route.query?.edit, () => detail.value?.id, () => canManageAppProfile.value],
  ([editFlag, appId, canManage]) => {
    if (editFlag === '1' && appId && canManage) {
      editAppModalOpen.value = true
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  revokeArchBlob()
})
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="应用中心"
      description="查看业务系统档案、三环境镜像仓库地址、关联 CMDB 服务器清单、离线架构图谱与维护窗口公告。"
    >
      <template #actions>
        <button
          v-if="appContext.selectedAppId"
          type="button"
          class="btn btn-secondary btn-sm"
          :disabled="loading"
          @click="loadAppWorkspace"
        >
          <RefreshCw class="h-3.5 w-3.5" />
          <span>{{ loading ? '刷新中...' : '刷新档案' }}</span>
        </button>
        <button
          v-if="appContext.selectedAppId"
          type="button"
          class="btn btn-primary btn-sm"
          @click="router.push('/dev-release')"
        >
          <GitBranch class="h-3.5 w-3.5" />
          <span>进入研发发布</span>
        </button>
      </template>
    </PageHeader>

    <!-- Global View Prompt & Quick App Cards -->
    <template v-if="appContext.selectedAppId === null">
      <div class="info-callout flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <Globe class="h-4 w-4 shrink-0 text-ink-brand" />
          <span>
            当前处于<strong>全局视角</strong>。请从左侧应用菜单选择业务系统，或直接点击下方已授权应用卡片进入详情工作台。
          </span>
        </div>
        <button
          v-if="auth.isOperator"
          type="button"
          class="btn btn-secondary btn-sm"
          @click="navigateToSubsystem('infra', '/cmdb')"
        >
          前往 CMDB 新增应用
        </button>
      </div>

      <AppPicker
        mode="grid"
        empty-text="暂无已授权业务系统，可通过右上角头像菜单「申请应用权限」或由管理员在 CMDB 纳管新应用。"
      >
        <template #card-meta="{ app }">
          <div class="flex items-center justify-between gap-2">
            <span class="tabular-mono text-[11px] text-ink-subtle">
              {{ app.department || '未设置部门' }}
            </span>
            <StatusBadge tone="info" :label="tierText(app.tier)" />
          </div>
          <p class="line-clamp-2 text-xs text-ink-muted">{{ app.description || '暂无应用描述' }}</p>
          <div class="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-[11px]">
            <span class="text-ink-subtle">负责人: {{ app.owner_username || '未指定' }}</span>
            <div class="flex gap-1">
              <span
                v-for="role in app.my_roles ?? []"
                :key="role"
                class="rounded bg-brand-600/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-ink-brand"
              >
                {{ role }}
              </span>
            </div>
          </div>
        </template>
      </AppPicker>
    </template>

    <!-- Selected Application Detail Workspace -->
    <template v-else>
      <div
        v-if="loadError"
        role="alert"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-status-danger"
      >
        {{ loadError }}
      </div>

      <!-- KPI & Identity Strip -->
      <div v-if="detail" class="bank-kpi-strip">
        <div class="bank-kpi-cell">
          <div class="text-[11px] text-ink-subtle">应用编码与等级</div>
          <div class="mt-1 flex items-center gap-2">
            <span class="tabular-mono text-sm font-bold text-ink-strong">{{ detail.code }}</span>
            <StatusBadge tone="info" :label="tierText(detail.tier)" />
          </div>
        </div>
        <div class="bank-kpi-cell">
          <div class="text-[11px] text-ink-subtle">归属部门与负责人</div>
          <div class="mt-1 text-sm font-semibold text-ink-strong">
            {{ detail.department || '未分配部门' }}
          </div>
          <div class="text-[11px] text-ink-muted">应用负责人: {{ detail.owner_username || '未指定' }}</div>
        </div>
        <div class="bank-kpi-cell">
          <div class="text-[11px] text-ink-subtle">我的应用角色与环境</div>
          <div class="mt-1 flex flex-wrap gap-1">
            <span
              v-for="r in detail.my_roles ?? []"
              :key="r"
              class="rounded bg-brand-600/10 px-1.5 py-0.5 font-mono text-[11px] font-semibold uppercase text-ink-brand"
            >
              {{ r }}
            </span>
            <span
              v-for="e in detail.my_envs ?? []"
              :key="e"
              class="env-pill"
              :class="`env-pill-${e}`"
            >
              {{ e.toUpperCase() }}
            </span>
          </div>
        </div>
        <div class="bank-kpi-cell">
          <div class="text-[11px] text-ink-subtle">关联 CMDB 节点</div>
          <div class="tabular-mono mt-1 text-lg font-bold text-ink-strong">
            {{ onlineServerCount }} / {{ servers.length }}
            <span class="text-xs font-normal text-ink-muted">在线</span>
          </div>
        </div>
      </div>

      <!-- Profile + Three Environment Registries -->
      <div v-if="detail" class="surface-card space-y-3 p-4">
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 class="text-sm font-semibold text-ink-strong">{{ detail.name }} · 系统档案</h3>
            <p class="mt-1 text-xs text-ink-muted">{{ detail.description || '暂无系统描述' }}</p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              v-if="canManageAppProfile"
              type="button"
              data-testid="edit-app-profile-btn"
              class="btn btn-secondary btn-sm"
              @click="openEditAppModal"
            >
              <Edit3 class="h-3.5 w-3.5" />
              <span>编辑档案</span>
            </button>
            <button type="button" class="btn btn-secondary btn-sm" @click="router.push('/registries')">
              <Layers class="h-3.5 w-3.5" />
              <span>三环境镜像仓库</span>
            </button>
          </div>
        </div>

        <div class="grid grid-cols-1 gap-2.5 lg:grid-cols-3">
          <div class="rounded-control border border-line bg-surface-raised p-2.5">
            <div class="flex items-center justify-between">
              <span class="env-pill env-pill-dev">DEV 开发镜像库</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-xs text-ink">
              {{ detail.dev_registry || '未配置' }}
            </div>
          </div>
          <div class="rounded-control border border-line bg-surface-raised p-2.5">
            <div class="flex items-center justify-between">
              <span class="env-pill env-pill-preprod">PREPROD 模拟生产库</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-xs text-ink">
              {{ detail.preprod_registry || '未配置' }}
            </div>
          </div>
          <div class="rounded-control border border-line bg-surface-raised p-2.5">
            <div class="flex items-center justify-between">
              <span class="env-pill env-pill-prod">PROD 生产镜像库</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-xs text-ink">
              {{ detail.prod_registry || '未配置' }}
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 gap-2.5 border-t border-line pt-3 lg:grid-cols-12">
          <div class="grid grid-cols-1 gap-2 sm:grid-cols-3 lg:col-span-7">
            <div class="rounded-control border border-line bg-surface-raised px-2.5 py-2 text-xs">
              <div class="text-[11px] text-ink-subtle">开发负责人 (Dev)</div>
              <div class="mt-0.5 font-semibold text-ink-strong">{{ detail.dev_owner || '未指定' }}</div>
            </div>
            <div class="rounded-control border border-line bg-surface-raised px-2.5 py-2 text-xs">
              <div class="text-[11px] text-ink-subtle">测试负责人 (QA)</div>
              <div class="mt-0.5 font-semibold text-ink-strong">{{ detail.qa_owner || '未指定' }}</div>
            </div>
            <div class="rounded-control border border-line bg-surface-raised px-2.5 py-2 text-xs">
              <div class="text-[11px] text-ink-subtle">运维负责人 (Ops)</div>
              <div class="mt-0.5 font-semibold text-ink-strong">
                {{ detail.ops_owner || detail.owner_username || '未指定' }}
              </div>
            </div>
          </div>
          <div class="rounded-control border border-line bg-surface-raised px-2.5 py-2 lg:col-span-5">
            <div class="flex items-center gap-1.5 text-[11px] text-ink-subtle">
              <Users class="h-3.5 w-3.5 text-ink-brand" />
              <span>授权应用成员 ({{ appMembers.length }})</span>
            </div>
            <div v-if="appMembers.length === 0" class="mt-1 text-[11px] text-ink-subtle">
              暂无已登记应用成员
            </div>
            <div v-else class="mt-1 flex flex-wrap gap-1.5">
              <span
                v-for="m in appMembers"
                :key="m.username"
                class="rounded border border-line bg-surface px-1.5 py-0.5 text-[11px] text-ink"
              >
                {{ m.username }}
                <span v-if="m.app_roles?.length" class="text-[10px] text-ink-subtle">({{ m.app_roles.join('/') }})</span>
                <span v-else-if="m.role" class="text-[10px] text-ink-subtle">({{ m.role }})</span>
              </span>
            </div>
          </div>
        </div>
      </div>

      <!-- Architecture Diagram + Announcements Grid -->
      <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <AppArchitecturePanel
          v-model:arch-tab="archTab"
          v-model:editing-mermaid="editingMermaid"
          v-model:mermaid-draft="mermaidDraft"
          :saved-mermaid="detail?.architecture_mermaid || ''"
          :arch-blob-url="archBlobUrl"
          :architecture-image-url="detail?.architecture_image_url || ''"
          :can-edit-app-content="canEditAppContent"
          :saving-arch="savingArch"
          :uploading-arch="uploadingArch"
          @cancel-edit-mermaid="cancelEditMermaid"
          @save-mermaid-architecture="saveMermaidArchitecture"
          @upload-arch-image="handleArchImageUpload"
        />

        <AppAnnouncementsPanel
          :announcements="announcements"
          :can-edit-app-content="canEditAppContent"
          @create="openCreateAnnouncement"
          @edit="openEditAnnouncement"
          @remove="removeAnnouncement"
        />
      </div>

      <AppBoundServersPanel
        v-model:server-env-filter="serverEnvFilter"
        :servers="servers"
        :filtered-servers="filteredServers"
        :can-manage-app-profile="canManageAppProfile"
        :is-operator="auth.isOperator"
        @bind-servers="openBindServersModal"
        @jump-observability="jumpToServerObservability"
        @jump-ssh="jumpToServerSsh"
      />
    </template>

    <AppAnnouncementModal
      v-if="annModalOpen && detail"
      :app-id="detail.id"
      :default-env="appContext.selectedEnv === 'all' ? 'prod' : appContext.selectedEnv"
      :editing="editingAnnouncement"
      @close="annModalOpen = false; editingAnnouncement = null"
      @created="handleAnnouncementCreated"
      @saved="handleAnnouncementSaved"
    />

    <AppEditModal
      v-if="editAppModalOpen && detail"
      :app="detail"
      @close="editAppModalOpen = false"
      @updated="handleAppUpdated"
    />

    <AppBindServersModal
      v-if="bindServersModalOpen && detail"
      :app-id="detail.id"
      :app-name="detail.name"
      :current-servers="servers"
      @close="bindServersModalOpen = false"
      @saved="handleServersSaved"
    />
  </section>
</template>
