<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import DualControlModal, { type DualControlConfirmPayload } from '@/components/DualControlModal.vue'
import SshJitModal from '@/components/ssh/SshJitModal.vue'
import SshSftpDrawer from '@/components/ssh/SshSftpDrawer.vue'
import SshSnippetPanel from '@/components/ssh/SshSnippetPanel.vue'
import SshTerminalPane, { type SshPaneStatus } from '@/components/ssh/SshTerminalPane.vue'
import { setActiveSshSessionCount } from '@/composables/useSshSessionGuard'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'
import { canExecOn } from '@/utils/display'
import { isProdAsset } from '@/utils/prodEnv'
import type { Asset } from '@/api/types'

interface SshTabSession {
  id: string
  assetId: number | null
  selectedAssetId: number | null
  hostname: string
  connected: boolean
  connecting: boolean
  reconnecting: boolean
  sessionRevoked: boolean
  statusText: string
  approvalToken?: string
  changeTicket: string
}

const route = useRoute()
const auth = useAuthStore()
const cmdb = useCmdbStore()
const ui = useUiStore()

let tabSeq = 1
const tabs = ref<SshTabSession[]>([
  {
    id: `tab-${tabSeq}`,
    assetId: null,
    selectedAssetId: null,
    hostname: '',
    connected: false,
    connecting: false,
    reconnecting: false,
    sessionRevoked: false,
    statusText: '未连接',
    changeTicket: '',
  },
])
const activeTabId = ref(tabs.value[0].id)
const splitMode = ref(false)
const hostSearch = ref('')
const snippetOpen = ref(false)
const sftpOpen = ref(false)
const jitOpen = ref(false)
const jitExpiresAt = ref<number | null>(null)
const nowTs = ref(Date.now())
let jitTimer: number | null = null

const dualControlState = reactive({
  open: false,
  targetAssetId: null as number | null,
  targetTabId: '',
  targetHostname: '',
})

const paneRefs = new Map<string, InstanceType<typeof SshTerminalPane>>()
const quickCommands = ['help', 'uptime', 'uname -a', 'df -h', 'free -m', 'ip a', 'ls -la']

const execAssets = computed(() => cmdb.allAssets.filter((asset) => canExecOn(asset, auth.isOperator, auth.isAdmin)))
const visibleAssets = computed(() => {
  const keyword = hostSearch.value.trim().toLowerCase()
  if (!keyword) return execAssets.value
  return execAssets.value.filter(
    (asset) =>
      asset.hostname.toLowerCase().includes(keyword) ||
      asset.ip.toLowerCase().includes(keyword) ||
      (asset.group_name ?? '').toLowerCase().includes(keyword),
  )
})

const activeTab = computed(() => tabs.value.find((t) => t.id === activeTabId.value) ?? tabs.value[0])
const secondaryTab = computed(() => {
  if (!splitMode.value || tabs.value.length < 2) return null
  return tabs.value.find((t) => t.id !== activeTab.value?.id) ?? null
})
const renderedTabs = computed(() =>
  secondaryTab.value ? [activeTab.value, secondaryTab.value].filter(Boolean) : [activeTab.value].filter(Boolean),
)
const jitRemainingText = computed(() => {
  if (!jitExpiresAt.value) return ''
  const sec = Math.max(0, Math.floor((jitExpiresAt.value - nowTs.value) / 1000))
  if (sec <= 0) return '已到期'
  return `${Math.floor(sec / 60)}分${String(sec % 60).padStart(2, '0')}秒`
})

function setPaneRef(tabId: string, el: unknown): void {
  if (el) paneRefs.set(tabId, el as InstanceType<typeof SshTerminalPane>)
  else paneRefs.delete(tabId)
}

function requiresDualControl(asset: Asset): boolean {
  return isProdAsset(asset)
}

function isAssetConnected(assetId: number): boolean {
  return tabs.value.some((t) => t.assetId === assetId && t.connected)
}

function statusDotClass(status: string): string {
  if (status === 'online') return 'bg-status-success'
  if (status === 'warning') return 'bg-status-warning'
  if (status === 'critical') return 'bg-status-danger'
  return 'bg-ink-subtle'
}

function onPaneStatus(status: SshPaneStatus): void {
  const tab = tabs.value.find((t) => t.id === status.tabId)
  if (!tab) return
  tab.connected = status.connected
  tab.connecting = status.connecting
  tab.reconnecting = status.reconnecting
  tab.sessionRevoked = status.sessionRevoked
  tab.statusText = status.statusText
}

function activePane() {
  return paneRefs.get(activeTab.value.id)
}

async function confirmSwitchIfBusy(tab: SshTabSession, targetAssetId: number): Promise<boolean> {
  if (!tab.connected && !tab.connecting) return true
  if (tab.assetId === targetAssetId) return true
  const target = cmdb.allAssets.find((item) => item.id === targetAssetId)
  return ui.confirmDialog({
    title: '切换 SSH 连接',
    message: tab.connected
      ? `当前标签仍连接在另一台主机上。确认断开现有会话并连接到「${target?.hostname ?? '目标节点'}」吗？`
      : `正在建立连接，确认中止当前连接并连接到「${target?.hostname ?? '目标节点'}」吗？`,
    confirmText: '断开并切换',
    danger: true,
  })
}

async function startConnect(tab: SshTabSession, asset: Asset, approvalToken?: string): Promise<void> {
  tab.assetId = asset.id
  tab.selectedAssetId = asset.id
  tab.hostname = asset.hostname
  tab.approvalToken = approvalToken
  await nextTick()
  await paneRefs.get(tab.id)?.connect(asset.id, approvalToken, false, tab.changeTicket)
}

async function connect(
  switchConfirmed = false,
  tab = activeTab.value,
  targetAssetId = tab.selectedAssetId ?? tab.assetId,
): Promise<void> {
  if (!targetAssetId) return
  const asset = cmdb.allAssets.find((item) => item.id === targetAssetId)
  if (!asset || !canExecOn(asset, auth.isOperator, auth.isAdmin)) {
    ui.notify('当前角色无权连接该节点终端', 'error')
    return
  }
  if (tab.connecting && tab.assetId === asset.id) return
  if (!switchConfirmed && !(await confirmSwitchIfBusy(tab, asset.id))) return
  if (requiresDualControl(asset) && !tab.approvalToken) {
    dualControlState.open = true
    dualControlState.targetAssetId = asset.id
    dualControlState.targetTabId = tab.id
    dualControlState.targetHostname = asset.hostname
    return
  }
  await startConnect(tab, asset, tab.approvalToken)
}

async function connectManual(assetId: number): Promise<void> {
  const asset = cmdb.allAssets.find((item) => item.id === assetId)
  if (!asset || !canExecOn(asset, auth.isOperator, auth.isAdmin)) {
    ui.notify('当前角色无权连接该节点终端', 'error')
    return
  }
  const tab = activeTab.value
  const switching = (tab.connected || tab.connecting) && tab.assetId !== null && tab.assetId !== assetId
  if (switching && !(await confirmSwitchIfBusy(tab, assetId))) return
  tab.approvalToken = undefined
  await connect(true, tab, assetId)
}

async function openInNewTab(assetId: number): Promise<void> {
  const asset = cmdb.allAssets.find((item) => item.id === assetId)
  if (!asset || !canExecOn(asset, auth.isOperator, auth.isAdmin)) {
    ui.notify('当前角色无权连接该节点终端', 'error')
    return
  }
  tabSeq += 1
  const newTab: SshTabSession = {
    id: `tab-${tabSeq}`,
    assetId: asset.id,
    selectedAssetId: asset.id,
    hostname: asset.hostname,
    connected: false,
    connecting: false,
    reconnecting: false,
    sessionRevoked: false,
    statusText: '未连接',
    changeTicket: '',
  }
  tabs.value.push(newTab)
  activeTabId.value = newTab.id
  await nextTick()
  await connect(true, newTab, asset.id)
}

function closeTab(tabId: string): void {
  if (tabs.value.length <= 1) return
  paneRefs.get(tabId)?.disconnect(false)
  const idx = tabs.value.findIndex((t) => t.id === tabId)
  tabs.value = tabs.value.filter((t) => t.id !== tabId)
  if (activeTabId.value === tabId) {
    activeTabId.value = tabs.value[Math.max(0, idx - 1)].id
  }
  if (tabs.value.length < 2) splitMode.value = false
}

function selectOnly(assetId: number): void {
  const tab = activeTab.value
  tab.selectedAssetId = assetId
  if (!tab.connected && !tab.connecting) {
    tab.assetId = assetId
    tab.hostname = cmdb.allAssets.find((a) => a.id === assetId)?.hostname || ''
  }
}

async function onDualControlConfirmed(payload: DualControlConfirmPayload): Promise<void> {
  dualControlState.open = false
  const tab = tabs.value.find((t) => t.id === dualControlState.targetTabId)
  const asset = cmdb.allAssets.find((a) => a.id === dualControlState.targetAssetId)
  if (!tab || !asset) return
  await startConnect(tab, asset, payload.approvalToken)
}

function disconnect(silent = false): void {
  activePane()?.disconnect(silent)
}

function sendQuickCommand(command: string): void {
  activePane()?.sendInput(`${command}\r`)
}

function insertSnippet(command: string): void {
  // Intentionally omit trailing \r so operators can inspect before executing.
  activePane()?.sendInput(command)
}

function sendCtrlC(): void {
  activePane()?.sendInput('\x03')
}

function clearTerminal(): void {
  activePane()?.clearTerminal()
}

function onJitGranted(payload: { expiresAt: number }): void {
  jitExpiresAt.value = payload.expiresAt
  nowTs.value = Date.now()
  if (jitTimer !== null) window.clearInterval(jitTimer)
  jitTimer = window.setInterval(() => {
    nowTs.value = Date.now()
  }, 1000)
}

async function initializeSelection(): Promise<void> {
  const raw = Array.isArray(route.query.asset_id) ? route.query.asset_id[0] : route.query.asset_id
  const wanted = Number(raw)
  const validWanted = Number.isFinite(wanted) && wanted > 0 ? wanted : null
  if (validWanted && execAssets.value.some((a) => a.id === validWanted)) {
    selectOnly(validWanted)
    ui.notify('已选中目标节点，点击「连接」建立 SSH 会话', 'info')
  } else if (!activeTab.value.selectedAssetId) {
    const first = execAssets.value.find((a) => a.status !== 'offline') ?? execAssets.value[0]
    if (first) selectOnly(first.id)
  }
}

watch(
  () => route.query.asset_id,
  () => void initializeSelection(),
)
onMounted(async () => {
  await cmdb.loadAllAssets()
  await initializeSelection()
})
const activeConnectedCount = computed(() => tabs.value.filter((t) => t.connected || t.connecting).length)
watch(activeConnectedCount, (count) => setActiveSshSessionCount(count), { immediate: true })

onBeforeUnmount(() => {
  setActiveSshSessionCount(0)
  if (jitTimer !== null) window.clearInterval(jitTimer)
})
</script>

<template>
  <section class="grid max-w-full grid-cols-1 gap-4 overflow-x-hidden p-4 sm:p-6 lg:grid-cols-12 lg:gap-5">
    <div class="surface-card space-y-2 rounded-card p-4 min-w-0 lg:col-span-4">
      <div class="flex items-center justify-between gap-2">
        <h3 class="text-xs font-semibold uppercase text-ink-strong">选择目标节点</h3>
        <button type="button" class="btn btn-secondary btn-sm" @click="jitOpen = true">PAM JIT 提权</button>
      </div>
      <input
        v-model="hostSearch"
        class="cyber-input w-full rounded-control px-3 py-1.5 text-xs"
        placeholder="搜索主机名 / IP / 分组..."
        aria-label="搜索主机"
      />
      <div class="max-h-[420px] space-y-1.5 overflow-y-auto">
        <div v-if="visibleAssets.length === 0" class="py-6 text-center text-xs text-ink-muted">没有匹配的主机</div>
        <div v-for="asset in visibleAssets" :key="asset.id" class="flex items-center gap-1.5">
          <button
            type="button"
            class="min-w-0 flex-1 rounded-control border p-2.5 text-left text-xs transition"
            :class="
              isAssetConnected(asset.id)
                ? 'border-status-success bg-emerald-500/10'
                : activeTab.selectedAssetId === asset.id
                  ? 'border-brand-600 bg-brand-600/10'
                  : 'border-line hover:bg-surface-hover'
            "
            @click="selectOnly(asset.id)"
          >
            <div class="flex items-center justify-between gap-1.5">
              <span class="truncate font-semibold text-ink-strong">{{ asset.hostname }}</span>
              <span class="h-2 w-2 shrink-0 rounded-full" :class="statusDotClass(asset.status)"></span>
            </div>
            <div class="mt-0.5 flex flex-wrap items-center justify-between gap-1 font-mono text-[11px] text-ink-muted">
              <span class="truncate">{{ asset.ip }}:{{ asset.port }} · {{ asset.auth_type }}</span>
              <span class="flex shrink-0 items-center gap-1">
                <span v-if="isAssetConnected(asset.id)" class="status-badge status-badge-success">已连接</span>
                <span v-else-if="activeTab.selectedAssetId === asset.id" class="status-badge status-badge-info"
                  >当前选中</span
                >
                <span v-if="requiresDualControl(asset)" class="text-status-danger">双人复核</span>
                <span v-else-if="asset.auth_type === 'local'" class="text-status-warning">仅Admin</span>
              </span>
            </div>
          </button>
          <button
            type="button"
            class="btn btn-secondary btn-sm shrink-0"
            :aria-label="`连接到 ${asset.hostname}`"
            @click="connectManual(asset.id)"
          >
            连接
          </button>
          <button
            type="button"
            class="btn btn-secondary btn-sm shrink-0"
            :aria-label="`新标签打开 ${asset.hostname}`"
            :data-testid="`ssh-new-tab-${asset.id}`"
            @click="openInNewTab(asset.id)"
          >
            +标签
          </button>
        </div>
      </div>
    </div>

    <div class="flex flex-col gap-3 min-w-0 lg:col-span-8">
      <div
        v-if="jitExpiresAt"
        class="rounded-card border border-status-warning bg-amber-500/10 px-3 py-1.5 text-xs text-ink-strong"
        data-testid="ssh-jit-countdown"
      >
        PAM JIT 临时授权生效中 · 剩余有效期：<span class="font-mono font-bold">{{ jitRemainingText }}</span>
      </div>

      <div class="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="SSH 会话标签页">
        <div
          v-for="tab in tabs"
          :key="tab.id"
          class="flex items-center gap-1 rounded-control border px-2 py-1 text-xs"
          :class="
            tab.id === activeTabId ? 'border-brand-600 bg-brand-600/10 text-ink-strong' : 'border-line text-ink-muted'
          "
        >
          <button type="button" class="font-mono" :data-testid="`ssh-tab-${tab.id}`" @click="activeTabId = tab.id">
            {{ tab.hostname || '未选主机' }}{{ tab.connected ? ' ●' : '' }}
          </button>
          <button v-if="tabs.length > 1" type="button" class="px-1" aria-label="关闭标签" @click="closeTab(tab.id)">
            ×
          </button>
        </div>
        <button
          v-if="tabs.length > 1"
          type="button"
          class="btn btn-secondary btn-sm"
          data-testid="ssh-split-toggle"
          @click="splitMode = !splitMode"
        >
          {{ splitMode ? '取消分屏' : '分屏对比' }}
        </button>
      </div>

      <div class="surface-card flex flex-wrap items-center justify-between gap-2 rounded-card px-4 py-2.5">
        <div class="flex items-center gap-2 text-xs">
          <span
            class="pulse-dot"
            :class="activeTab.connected ? 'bg-emerald-600 text-emerald-600' : 'bg-rose-600 text-rose-600'"
          ></span>
          <span class="font-mono text-ink-strong">{{ activeTab.statusText }}</span>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <input
            v-model="activeTab.changeTicket"
            type="text"
            maxlength="64"
            class="cyber-input w-36 rounded-control px-2 py-1 font-mono text-xs"
            placeholder="变更单号（可选）"
            aria-label="ITSM 变更单号"
            data-testid="ssh-change-ticket-input"
          />
          <button
            v-for="command in quickCommands"
            :key="command"
            type="button"
            class="btn btn-secondary btn-sm font-mono disabled:opacity-40"
            :disabled="!activeTab.connected"
            @click="sendQuickCommand(command)"
          >
            {{ command }}
          </button>
          <button type="button" class="btn btn-secondary btn-sm" @click="snippetOpen = !snippetOpen">片段库</button>
          <button type="button" class="btn btn-secondary btn-sm" @click="sftpOpen = true">SFTP</button>
          <button
            type="button"
            class="btn btn-secondary btn-sm disabled:opacity-40"
            :disabled="!activeTab.connected"
            @click="sendCtrlC"
          >
            Ctrl+C
          </button>
          <button type="button" class="btn btn-secondary btn-sm" @click="clearTerminal">清屏</button>
          <button
            type="button"
            class="btn btn-primary btn-sm disabled:opacity-40"
            :disabled="!activeTab.selectedAssetId && !activeTab.assetId"
            @click="connect()"
          >
            连接 / 重连
          </button>
          <button
            type="button"
            class="btn btn-danger btn-sm disabled:opacity-40"
            :disabled="!activeTab.connected && !activeTab.connecting"
            @click="disconnect(false)"
          >
            断开连接
          </button>
        </div>
      </div>

      <SshSnippetPanel
        :open="snippetOpen"
        :connected="activeTab.connected"
        @close="snippetOpen = false"
        @insert="insertSnippet"
      />

      <div class="grid gap-3" :class="splitMode && secondaryTab ? 'grid-cols-1 xl:grid-cols-2' : 'grid-cols-1'">
        <SshTerminalPane
          v-for="tab in tabs"
          v-show="renderedTabs.some((t) => t.id === tab.id)"
          :key="tab.id"
          :ref="(el) => setPaneRef(tab.id, el)"
          :tab-id="tab.id"
          :asset-id="tab.assetId"
          :hostname="tab.hostname"
          :dual-control-token="tab.approvalToken"
          :change-ticket="tab.changeTicket"
          @status-change="onPaneStatus"
        />
      </div>
      <div class="text-[10px] text-ink-subtle">
        多标签 / 双终端分屏堡垒机 · 生产节点自动触发双人复核（首帧握手，绝不拼入 URL）· 4410 吊销自动阻断重连
      </div>
    </div>

    <SshSftpDrawer
      :open="sftpOpen"
      :asset-id="activeTab.assetId"
      :hostname="activeTab.hostname"
      @close="sftpOpen = false"
    />
    <SshJitModal
      :open="jitOpen"
      :asset-id="activeTab.assetId"
      :hostname="activeTab.hostname"
      @close="jitOpen = false"
      @granted="onJitGranted"
    />
    <DualControlModal
      :open="dualControlState.open"
      title="生产主机 SSH 双人复核"
      :description="`节点 ${dualControlState.targetHostname} 属于生产受控节点，需第二复核人核验通过后通过首帧安全握手建连。`"
      :applicant="auth.user?.username || ''"
      action="ssh:prod_login"
      :resource-id="dualControlState.targetHostname"
      @cancel="dualControlState.open = false"
      @confirm="onDualControlConfirmed"
    />
  </section>
</template>
