<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  Boxes,
  CalendarClock,
  GitBranch,
  Globe,
  Image as ImageIcon,
  Layers,
  Megaphone,
  Network,
  Pin,
  Plus,
  RefreshCw,
  Server,
  Terminal,
  Upload,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useLatestRequest } from '@/composables/usePolling'
import {
  createAppAnnouncement,
  getAppDetail,
  listAppAnnouncements,
  listAppServers,
  updateAppArchitecture,
  uploadAppArchitecture,
  type AppAnnouncementItem,
  type BankApplication,
  type BankEnv,
  type BoundServerItem,
} from '@/api/bankPlatform'
import { getAccessToken } from '@/api/client'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { statusLabel } from '@/utils/display'
import { fmtTime } from '@/utils/time'

interface ParsedMermaidNode {
  id: string
  label: string
  x: number
  y: number
}

interface ParsedMermaidEdge {
  from: string
  to: string
  label?: string
}

const router = useRouter()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const detail = ref<BankApplication | null>(null)
const servers = ref<BoundServerItem[]>([])
const announcements = ref<AppAnnouncementItem[]>([])
const loading = ref(false)
const loadError = ref('')
const workspaceLatest = useLatestRequest()
const archImgLatest = useLatestRequest()

const serverEnvFilter = ref<'all' | BankEnv>('all')

// Architecture state
const archTab = ref<'mermaid' | 'image'>('mermaid')
const editingMermaid = ref(false)
const mermaidDraft = ref('')
const savingArch = ref(false)
const uploadingArch = ref(false)
const archFileInputRef = ref<HTMLInputElement | null>(null)
const archBlobUrl = ref('')

// Announcement modal
const annModalOpen = ref(false)
const savingAnn = ref(false)
const annForm = reactive({
  title: '',
  content: '',
  planned_update_time: '',
  env: 'prod' as BankEnv | 'all',
  severity: 'info' as 'info' | 'warning' | 'critical',
  is_pinned: false,
})

const canEditAppContent = computed(() => {
  if (auth.isAdmin) return true
  const roles = detail.value?.my_roles ?? appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.includes('dev') || roles.includes('ops')
})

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

function serverStatusTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'online') return 'success'
  if (status === 'warning') return 'warning'
  if (status === 'critical' || status === 'offline') return 'danger'
  return 'neutral'
}

function severityMeta(severity: string): { label: string; tone: 'info' | 'warning' | 'danger' } {
  if (severity === 'critical') return { label: '重要/高危', tone: 'danger' }
  if (severity === 'warning') return { label: '变更预警', tone: 'warning' }
  return { label: '维护通知', tone: 'info' }
}

/** Parse basic offline Mermaid flowchart syntax into SVG nodes/edges (zero CDN dependency). */
const parsedMermaid = computed<{ nodes: ParsedMermaidNode[]; edges: ParsedMermaidEdge[] }>(() => {
  const src = (editingMermaid.value ? mermaidDraft.value : detail.value?.architecture_mermaid) || ''
  const lines = src
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith('flowchart') && !l.startsWith('graph') && !l.startsWith('%%'))

  const nodeLabels = new Map<string, string>()
  const edges: ParsedMermaidEdge[] = []

  const extractToken = (raw: string): { id: string; label: string } => {
    const cleaned = raw.trim()
    const match = cleaned.match(/^([A-Za-z0-9_-]+)\s*(?:\[\[([^\]]+)\]\]|\[\(([^)]+)\)\]|\(([^)]+)\)|\[([^\]]+)\]|\{([^}]+)\})?/)
    if (!match) return { id: cleaned, label: cleaned }
    const id = match[1]
    const label = (match[2] ?? match[3] ?? match[4] ?? match[5] ?? match[6] ?? id).replace(/^["']|["']$/g, '')
    return { id, label }
  }

  for (const line of lines) {
    const edgeMatch = line.match(/^(.+?)\s*--(?:>|[^>]*-->)\s*(.+)$/)
    if (edgeMatch) {
      const left = extractToken(edgeMatch[1])
      const right = extractToken(edgeMatch[2])
      if (left.id && right.id) {
        if (!nodeLabels.has(left.id) || left.label !== left.id) nodeLabels.set(left.id, left.label)
        if (!nodeLabels.has(right.id) || right.label !== right.id) nodeLabels.set(right.id, right.label)
        edges.push({ from: left.id, to: right.id })
      }
    }
  }

  const ids = Array.from(nodeLabels.keys())
  const cols = Math.min(4, Math.max(1, ids.length))
  const nodes: ParsedMermaidNode[] = ids.map((id, idx) => {
    const col = idx % cols
    const row = Math.floor(idx / cols)
    return {
      id,
      label: nodeLabels.get(id) ?? id,
      x: 40 + col * 195,
      y: 35 + row * 95,
    }
  })

  return { nodes, edges }
})

const mermaidNodeMap = computed<Record<string, ParsedMermaidNode>>(() => {
  const map: Record<string, ParsedMermaidNode> = {}
  for (const node of parsedMermaid.value.nodes) {
    map[node.id] = node
  }
  return map
})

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

function triggerImageUpload(): void {
  archFileInputRef.value?.click()
}

async function handleArchImageUpload(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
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
    input.value = ''
  }
}

function openCreateAnnouncement(): void {
  annForm.title = ''
  annForm.content = ''
  annForm.planned_update_time = ''
  annForm.env = appContext.selectedEnv || 'prod'
  annForm.severity = 'info'
  annForm.is_pinned = false
  annModalOpen.value = true
}

async function submitAnnouncement(): Promise<void> {
  if (!detail.value || savingAnn.value) return
  if (!annForm.title.trim()) {
    ui.notify('请输入公告标题', 'warning')
    return
  }
  savingAnn.value = true
  try {
    const created = await createAppAnnouncement(detail.value.id, {
      title: annForm.title.trim(),
      content: annForm.content.trim(),
      planned_update_time: annForm.planned_update_time ? new Date(annForm.planned_update_time).toISOString() : null,
      env: annForm.env,
      severity: annForm.severity,
      is_pinned: annForm.is_pinned,
    })
    announcements.value = [created, ...announcements.value]
    annModalOpen.value = false
    ui.notify('应用维护公告已发布', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '发布公告失败', 'error')
  } finally {
    savingAnn.value = false
  }
}

function jumpToServerObservability(srv: BoundServerItem): void {
  void router.push({ path: '/observability', query: { asset_id: String(srv.server_id) } })
}

function jumpToServerSsh(srv: BoundServerItem): void {
  void router.push({ path: '/ssh', query: { asset_id: String(srv.server_id) } })
}

watch(
  () => appContext.selectedAppId,
  () => {
    void loadAppWorkspace()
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
        <button type="button" class="btn btn-secondary btn-sm" @click="router.push('/cmdb')">
          前往 CMDB 新增应用
        </button>
      </div>

      <div
        v-if="appContext.authorizedApps.length === 0"
        class="surface-card p-10 text-center text-xs text-ink-muted"
      >
        暂无已授权业务系统，可通过右上角头像菜单「申请应用权限」或由管理员在 CMDB 纳管新应用。
      </div>

      <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        <button
          v-for="app in appContext.authorizedApps"
          :key="app.id"
          type="button"
          class="surface-card flex flex-col gap-2.5 p-4 text-left transition-colors hover:border-brand-600/50 hover:bg-surface-hover"
          @click="appContext.selectApp(app.id)"
        >
          <div class="flex items-start justify-between gap-2">
            <div>
              <div class="flex items-center gap-2">
                <Boxes class="h-4 w-4 text-ink-brand" />
                <span class="text-sm font-semibold text-ink-strong">{{ app.name }}</span>
              </div>
              <div class="tabular-mono mt-0.5 text-[11px] text-ink-subtle">
                {{ app.code }} · {{ app.department || '未设置部门' }}
              </div>
            </div>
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
        </button>
      </div>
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
          <button type="button" class="btn btn-secondary btn-sm" @click="router.push('/registries')">
            <Layers class="h-3.5 w-3.5" />
            <span>三环境镜像仓库</span>
          </button>
        </div>

        <div class="grid grid-cols-1 gap-2.5 lg:grid-cols-3">
          <div class="rounded-control border border-line bg-surface-raised p-2.5">
            <div class="flex items-center justify-between">
              <span class="env-pill env-pill-dev">DEV 开发镜像库</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-xs text-ink">
              {{ detail.dev_registry || `sim://dev-registry.bank.local/${detail.code}` }}
            </div>
          </div>
          <div class="rounded-control border border-line bg-surface-raised p-2.5">
            <div class="flex items-center justify-between">
              <span class="env-pill env-pill-preprod">PREPROD 模拟生产库</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-xs text-ink">
              {{ detail.preprod_registry || `sim://preprod-registry.bank.local/${detail.code}` }}
            </div>
          </div>
          <div class="rounded-control border border-line bg-surface-raised p-2.5">
            <div class="flex items-center justify-between">
              <span class="env-pill env-pill-prod">PROD 生产镜像库</span>
            </div>
            <div class="tabular-mono mt-1.5 break-all text-xs text-ink">
              {{ detail.prod_registry || `sim://prod-registry.bank.local/${detail.code}` }}
            </div>
          </div>
        </div>
      </div>

      <!-- Architecture Diagram + Announcements Grid -->
      <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <!-- Architecture Diagram Panel (100% Offline) -->
        <div class="surface-card flex flex-col gap-3 p-4 xl:col-span-7">
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-2.5">
            <div class="flex items-center gap-2">
              <Network class="h-4 w-4 text-ink-brand" />
              <h3 class="text-sm font-semibold text-ink-strong">系统架构图谱（离线内网预览）</h3>
            </div>
            <div class="flex items-center gap-2">
              <div class="result-tabs">
                <button
                  type="button"
                  class="result-tab"
                  :class="{ 'result-tab-active': archTab === 'mermaid' }"
                  @click="archTab = 'mermaid'"
                >
                  Mermaid 拓扑
                </button>
                <button
                  type="button"
                  class="result-tab"
                  :class="{ 'result-tab-active': archTab === 'image' }"
                  @click="archTab = 'image'"
                >
                  图片/SVG 架构图
                </button>
              </div>
            </div>
          </div>

          <template v-if="archTab === 'mermaid'">
            <div class="flex items-center justify-between gap-2">
              <span class="text-[11px] text-ink-subtle">本地离线矢量拓扑解析，零外部 CDN 脚本依赖</span>
              <div v-if="canEditAppContent" class="flex items-center gap-1.5">
                <button
                  v-if="!editingMermaid"
                  type="button"
                  class="btn btn-secondary btn-sm"
                  @click="editingMermaid = true"
                >
                  编辑 Mermaid 代码
                </button>
                <template v-else>
                  <button type="button" class="btn btn-ghost btn-sm" @click="cancelEditMermaid">取消</button>
                  <button
                    type="button"
                    class="btn btn-primary btn-sm"
                    :disabled="savingArch"
                    @click="saveMermaidArchitecture"
                  >
                    {{ savingArch ? '保存中...' : '保存架构图' }}
                  </button>
                </template>
              </div>
            </div>

            <textarea
              v-if="editingMermaid"
              v-model="mermaidDraft"
              rows="5"
              class="cyber-input w-full px-3 py-2 font-mono text-xs"
              placeholder="flowchart LR&#10;  GW[网关] --> APP[应用集群]&#10;  APP --> DB[(达梦数据库)]"
            ></textarea>

            <!-- Offline SVG Render of Parsed Nodes/Edges -->
            <div
              v-if="parsedMermaid.nodes.length > 0"
              class="overflow-x-auto rounded-card border border-line bg-surface-raised p-3"
            >
              <svg
                :viewBox="`0 0 ${Math.max(460, Math.min(4, parsedMermaid.nodes.length) * 200 + 20)} ${Math.ceil(parsedMermaid.nodes.length / 4) * 95 + 25}`"
                class="h-44 w-full min-w-[420px]"
                role="img"
                aria-label="系统架构图离线拓扑"
              >
                <defs>
                  <marker id="bank-arch-arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">
                    <polygon points="0 0, 8 3, 0 6" fill="var(--color-brand)" />
                  </marker>
                </defs>
                <line
                  v-for="(edge, eIdx) in parsedMermaid.edges"
                  :key="`edge-${eIdx}`"
                  :x1="(mermaidNodeMap[edge.from]?.x ?? 0) + 75"
                  :y1="(mermaidNodeMap[edge.from]?.y ?? 0) + 22"
                  :x2="(mermaidNodeMap[edge.to]?.x ?? 0) + 75"
                  :y2="(mermaidNodeMap[edge.to]?.y ?? 0) + 22"
                  stroke="var(--color-brand)"
                  stroke-width="1.6"
                  marker-end="url(#bank-arch-arrow)"
                />
                <g v-for="node in parsedMermaid.nodes" :key="node.id">
                  <rect
                    :x="node.x"
                    :y="node.y"
                    width="150"
                    height="44"
                    rx="6"
                    fill="var(--color-surface)"
                    stroke="var(--color-brand)"
                    stroke-width="1.4"
                  />
                  <text
                    :x="node.x + 75"
                    :y="node.y + 26"
                    text-anchor="middle"
                    font-size="11"
                    font-weight="600"
                    fill="var(--color-text-strong)"
                  >
                    {{ node.label.length > 16 ? `${node.label.slice(0, 15)}…` : node.label }}
                  </text>
                </g>
              </svg>
            </div>

            <pre
              v-if="detail?.architecture_mermaid"
              class="code-block max-h-40 text-[11px]"
            >{{ editingMermaid ? mermaidDraft : detail.architecture_mermaid }}</pre>
            <div v-else-if="!editingMermaid" class="rounded-control border border-dashed border-line py-8 text-center text-xs text-ink-subtle">
              暂未配置 Mermaid 架构图，可点击「编辑 Mermaid 代码」补充或切换上传图片。
            </div>
          </template>

          <template v-else>
            <div class="flex items-center justify-between gap-2">
              <span class="text-[11px] text-ink-subtle">支持上传 PNG / SVG / JPG 格式（最大 10MB）</span>
              <div v-if="canEditAppContent">
                <input
                  ref="archFileInputRef"
                  type="file"
                  accept=".png,.svg,.jpg,.jpeg"
                  class="hidden"
                  @change="handleArchImageUpload"
                />
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  :disabled="uploadingArch"
                  @click="triggerImageUpload"
                >
                  <Upload class="h-3.5 w-3.5" />
                  <span>{{ uploadingArch ? '上传中...' : '上传架构图片/SVG' }}</span>
                </button>
              </div>
            </div>

            <div
              v-if="archBlobUrl || detail?.architecture_image_url"
              class="flex items-center justify-center rounded-card border border-line bg-surface-raised p-4"
            >
              <img
                :src="archBlobUrl || detail?.architecture_image_url"
                alt="应用系统架构图"
                class="max-h-72 rounded object-contain"
              />
            </div>
            <div v-else class="flex flex-col items-center gap-2 rounded-control border border-dashed border-line py-10 text-xs text-ink-subtle">
              <ImageIcon class="h-6 w-6" />
              <span>尚未上传架构图片</span>
            </div>
          </template>
        </div>

        <!-- Announcements & Maintenance Schedule -->
        <div class="surface-card flex flex-col gap-3 p-4 xl:col-span-5">
          <div class="flex items-center justify-between gap-2 border-b border-line pb-2.5">
            <div class="flex items-center gap-2">
              <Megaphone class="h-4 w-4 text-ink-brand" />
              <h3 class="text-sm font-semibold text-ink-strong">应用公告与维护排期</h3>
            </div>
            <button
              v-if="canEditAppContent"
              type="button"
              class="btn btn-primary btn-sm"
              @click="openCreateAnnouncement"
            >
              <Plus class="h-3.5 w-3.5" />
              <span>发布维护公告</span>
            </button>
          </div>

          <div class="max-h-80 space-y-2.5 overflow-y-auto">
            <div
              v-if="announcements.length === 0"
              class="rounded-control border border-dashed border-line py-8 text-center text-xs text-ink-subtle"
            >
              暂无维护窗口或变更公告
            </div>
            <div
              v-for="ann in announcements"
              :key="ann.id"
              class="rounded-card border border-line bg-surface-raised p-3"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex items-center gap-1.5">
                  <Pin v-if="ann.is_pinned" class="h-3.5 w-3.5 text-ink-brand" />
                  <StatusBadge :tone="severityMeta(ann.severity).tone" :label="severityMeta(ann.severity).label" />
                  <span class="env-pill" :class="ann.env === 'all' ? 'border-line bg-surface text-ink-muted' : `env-pill-${ann.env}`">
                    {{ ann.env.toUpperCase() }}
                  </span>
                </div>
                <span class="tabular-mono text-[10px] text-ink-subtle">{{ fmtTime(ann.created_at) }}</span>
              </div>
              <div class="mt-1.5 text-xs font-semibold text-ink-strong">{{ ann.title }}</div>
              <p v-if="ann.content" class="mt-1 whitespace-pre-wrap text-[11px] leading-relaxed text-ink-muted">
                {{ ann.content }}
              </p>
              <div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-subtle">
                <span v-if="ann.planned_update_time" class="flex items-center gap-1 text-ink-brand">
                  <CalendarClock class="h-3.5 w-3.5" />
                  <span>预计更新窗口：{{ fmtTime(ann.planned_update_time) }}</span>
                </span>
                <span>发布人: {{ ann.created_by || 'system' }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Bound CMDB Servers Table -->
      <div class="table-shell">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-raised px-4 py-2.5">
          <div class="flex items-center gap-2">
            <Server class="h-4 w-4 text-ink-brand" />
            <h3 class="text-sm font-semibold text-ink-strong">关联 CMDB 服务器清单</h3>
          </div>
          <div class="flex items-center gap-1.5">
            <button
              type="button"
              class="rounded-control border px-2.5 py-1 text-[11px] font-medium"
              :class="serverEnvFilter === 'all' ? 'border-brand-600 bg-brand-600 text-white' : 'border-line bg-surface text-ink-muted'"
              @click="serverEnvFilter = 'all'"
            >
              全部 ({{ servers.length }})
            </button>
            <button
              v-for="envKey in (['dev', 'preprod', 'prod'] as BankEnv[])"
              :key="envKey"
              type="button"
              class="env-pill cursor-pointer"
              :class="serverEnvFilter === envKey ? `env-pill-${envKey} ring-1 ring-current` : 'border-line bg-surface text-ink-subtle'"
              @click="serverEnvFilter = envKey"
            >
              {{ envKey.toUpperCase() }}
            </button>
          </div>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2.5 font-semibold">主机名 / IP:端口</th>
                <th class="px-4 py-2.5 font-semibold">环境 / PaaS 分组</th>
                <th class="px-4 py-2.5 font-semibold">状态</th>
                <th class="px-4 py-2.5 font-semibold">CPU / 内存 / 磁盘</th>
                <th class="px-4 py-2.5 text-right font-semibold">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="filteredServers.length === 0">
                <td colspan="5" class="px-4 py-8 text-center text-ink-subtle">
                  当前应用暂无绑定的 CMDB 服务器节点
                </td>
              </tr>
              <tr v-for="srv in filteredServers" :key="srv.binding_id" class="hover:bg-surface-hover/60">
                <td class="px-4 py-2.5">
                  <div class="font-semibold text-ink-strong">{{ srv.hostname }}</div>
                  <div class="tabular-mono text-[11px] text-ink-subtle">{{ srv.ip }}:{{ srv.port }}</div>
                </td>
                <td class="px-4 py-2.5">
                  <div class="flex items-center gap-1.5">
                    <span class="env-pill" :class="`env-pill-${srv.env}`">{{ srv.env.toUpperCase() }}</span>
                    <span class="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                      {{ srv.role_label || srv.group_name || '通用节点' }}
                    </span>
                  </div>
                </td>
                <td class="px-4 py-2.5">
                  <StatusBadge :tone="serverStatusTone(srv.status)" :label="statusLabel(srv.status)" />
                </td>
                <td class="tabular-mono px-4 py-2.5 text-[11px] text-ink-muted">
                  CPU {{ srv.cpu_usage }}% · MEM {{ srv.mem_usage }}% · DSK {{ srv.disk_usage }}%
                </td>
                <td class="space-x-1.5 whitespace-nowrap px-4 py-2.5 text-right">
                  <button type="button" class="btn btn-secondary btn-sm" @click="jumpToServerObservability(srv)">
                    监控
                  </button>
                  <button
                    v-if="auth.isOperator"
                    type="button"
                    class="btn btn-secondary btn-sm"
                    @click="jumpToServerSsh(srv)"
                  >
                    <Terminal class="h-3 w-3" />
                    <span>Web SSH</span>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <!-- Create Announcement Modal -->
    <BaseModal
      v-if="annModalOpen"
      title="发布应用维护排期与变更公告"
      width-class="max-w-lg"
      :close-on-overlay="false"
      @close="annModalOpen = false"
    >
      <form id="app-ann-form" class="space-y-3 text-ink" @submit.prevent="submitAnnouncement">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">公告标题 *</label>
          <input
            v-model="annForm.title"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            placeholder="例如：【投产窗口】v2.4.0 例行版本升级"
          />
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">适用环境</label>
            <select v-model="annForm.env" class="cyber-input w-full px-3 py-1.5 text-xs">
              <option value="prod">prod</option>
              <option value="preprod">preprod</option>
              <option value="dev">dev</option>
              <option value="all">全部环境</option>
            </select>
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">级别</label>
            <select v-model="annForm.severity" class="cyber-input w-full px-3 py-1.5 text-xs">
              <option value="info">维护通知</option>
              <option value="warning">变更预警</option>
              <option value="critical">紧急通告</option>
            </select>
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">预计更新窗口</label>
            <input v-model="annForm.planned_update_time" type="datetime-local" class="cyber-input w-full px-2.5 py-1.5 text-xs" />
          </div>
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">公告详情与影响范围</label>
          <textarea
            v-model="annForm.content"
            rows="3"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            placeholder="说明变更影响、预计耗时与值守联系方式..."
          ></textarea>
        </div>
        <label class="flex items-center gap-2 text-xs text-ink">
          <input v-model="annForm.is_pinned" type="checkbox" class="accent-brand-600" />
          <span>置顶展示在应用工作台</span>
        </label>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="annModalOpen = false">取消</button>
        <button type="submit" form="app-ann-form" class="btn btn-primary btn-sm" :disabled="savingAnn">
          {{ savingAnn ? '发布中...' : '确认发布' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>
