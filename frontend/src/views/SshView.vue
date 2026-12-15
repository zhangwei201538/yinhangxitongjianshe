<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'
import { canExecOn } from '@/utils/display'
import {
  parseWsSessionRevoked,
  shouldReconnectWs,
  WS_SESSION_REVOKED_CODE,
  wsCloseMessage,
} from '@/utils/wsSession'

const route = useRoute()
const auth = useAuthStore()
const cmdb = useCmdbStore()
const ui = useUiStore()

const hostSearch = ref('')
const selectedAssetId = ref<number | null>(null)
/** Asset id of the currently open SSH session (distinct from mere selection). */
const connectedAssetId = ref<number | null>(null)
/** Asset id of the connection currently being established, if any. */
const connectingAssetId = ref<number | null>(null)
const connected = ref(false)
const connecting = ref(false)
const sessionRevoked = ref(false)
const statusText = ref('未连接')
const container = ref<HTMLDivElement | null>(null)
// 连接归属校验：每次 connect() 递增，慢打开的旧连接回调据此放弃写入。
let connectEpoch = 0

let terminal: Terminal | null = null
let fitAddon: FitAddon | null = null
let socket: WebSocket | null = null
let resizeObserver: ResizeObserver | null = null
let resizeTimer: number | null = null
let disposed = false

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

function statusDotClass(status: string): string {
  if (status === 'online') return 'bg-emerald-400'
  if (status === 'warning') return 'bg-amber-400'
  if (status === 'critical') return 'bg-rose-500'
  if (status === 'unknown') return 'bg-slate-400'
  return 'bg-slate-500'
}

function fit(): void {
  if (!fitAddon || !terminal) return
  try {
    fitAddon.fit()
  } catch {
    // Container may be detached during route transitions.
  }
}

function scheduleFit(): void {
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  resizeTimer = window.setTimeout(() => {
    resizeTimer = null
    fit()
  }, 150)
}

function sendFrame(payload: Record<string, unknown>): void {
  if (!socket || socket.readyState !== WebSocket.OPEN) return
  socket.send(JSON.stringify(payload))
}

function sendResize(): void {
  if (!terminal) return
  sendFrame({ type: 'resize', cols: terminal.cols, rows: terminal.rows })
}

function writeSystem(message: string, color = '\x1b[1;36m'): void {
  terminal?.write(`\r\n${color}[${message}]\x1b[0m\r\n`)
}

function disconnect(silent = true): void {
  connectEpoch += 1
  if (socket) {
    socket.onclose = null
    socket.onmessage = null
    socket.onerror = null
    socket.onopen = null
    socket.close()
    socket = null
  }
  connecting.value = false
  connected.value = false
  connectedAssetId.value = null
  connectingAssetId.value = null
  if (!silent) statusText.value = '未连接'
}

/** 当前活跃连接（已连接或建立中）的目标资产 id。 */
function activeConnectionAssetId(): number | null {
  return connectedAssetId.value ?? (connecting.value ? connectingAssetId.value : null)
}

/** 已有活跃/建立中连接时，切换目标前需要用户显式确认，避免误杀会话。 */
async function confirmSwitch(targetAssetId?: number): Promise<boolean> {
  // During the WS-ticket request `connecting` is true but `socket` is not assigned
  // yet; a fast switch in that window must still ask for confirmation.
  if (!socket && !connecting.value) return true
  const target = cmdb.allAssets.find((item) => item.id === (targetAssetId ?? selectedAssetId.value))
  const targetName = target?.hostname ?? '目标节点'
  const ok = await ui.confirmDialog({
    title: '切换 SSH 连接',
    message: connected.value
      ? `当前仍连接在另一台主机上。确认断开现有会话并连接到「${targetName}」吗？`
      : `正在建立连接，确认中止当前连接并连接到「${targetName}」吗？`,
    confirmText: '断开并切换',
    danger: true,
  })
  return ok
}

async function connect(switchConfirmed = false): Promise<void> {
  if (!selectedAssetId.value) return
  const asset = cmdb.allAssets.find((item) => item.id === selectedAssetId.value)
  if (!asset || !canExecOn(asset, auth.isOperator, auth.isAdmin)) {
    ui.notify('当前角色无权连接该节点终端', 'error')
    return
  }
  const activeTarget = activeConnectionAssetId()
  // Already establishing this exact target: ignore duplicate clicks.
  if (connecting.value && activeTarget === asset.id) return
  // Switching away from a live/connecting target requires explicit confirmation
  // (covers the toolbar "连接 / 重连" button, not only the per-host buttons).
  if (!switchConfirmed && activeTarget !== null && activeTarget !== asset.id) {
    if (!(await confirmSwitch(asset.id))) return
  }
  // 先释放旧连接（disconnect 会推进 epoch），再领取本次连接自己的 epoch；
  // 若顺序颠倒，本次连接会被 disconnect 的递增立刻作废，守卫会当场关闭新 socket。
  disconnect()
  const epoch = ++connectEpoch
  connecting.value = true
  connectingAssetId.value = asset.id
  sessionRevoked.value = false
  statusText.value = '正在建立 SSH 双向通道...'
  terminal?.reset()
  terminal?.write('\x1b[1;36m[正在申请一次性 WS 票据并连接目标节点...]\x1b[0m\r\n')
  try {
    const ws = await api.openWs(`/ws/ssh/${asset.id}`)
    if (disposed || epoch !== connectEpoch) {
      // Unmounted or superseded while awaiting the WS ticket: release the socket.
      ws.close()
      return
    }
    socket = ws
    ws.onopen = () => {
      if (disposed || epoch !== connectEpoch) {
        ws.close()
        return
      }
      connected.value = true
      connectedAssetId.value = asset.id
      connecting.value = false
      connectingAssetId.value = null
      statusText.value = `SSH 双向实时通道已建立 · ${asset.hostname}`
      fit()
      sendResize()
      terminal?.focus()
    }
    ws.onmessage = (event) => {
      const revoked = parseWsSessionRevoked(event.data)
      if (revoked) {
        sessionRevoked.value = true
        connected.value = false
        connectedAssetId.value = null
        statusText.value = '会话已失效（已登出/权限变更）'
        writeSystem(revoked, '\x1b[1;31m')
        terminal?.write('\x1b[2m[连接已关闭，请重新选择节点或点击重连]\x1b[0m\r\n')
        ui.notify(revoked, 'error')
        return
      }
      terminal?.write(String(event.data))
    }
    ws.onclose = (event) => {
      if (epoch !== connectEpoch) return
      socket = null
      connected.value = false
      connectedAssetId.value = null
      connecting.value = false
      connectingAssetId.value = null
      if (sessionRevoked.value) return
      const message = wsCloseMessage(event.code)
      if (message) {
        writeSystem(message, '\x1b[1;31m')
        statusText.value = event.code === WS_SESSION_REVOKED_CODE ? '会话已失效（已登出/权限变更）' : message
        if (event.code === WS_SESSION_REVOKED_CODE) {
          // Also surface as a global toast: a concurrent REST 401 may redirect away from
          // this page immediately after the server closes the terminal.
          ui.notify(message, 'error')
        }
        if (!shouldReconnectWs(event.code)) {
          // SSH never auto-reconnects; make the terminal state explicit.
          terminal?.write('\x1b[2m[连接已关闭，请重新选择节点或点击重连]\x1b[0m\r\n')
        }
      } else {
        writeSystem('会话已断开', '\x1b[1;33m')
        statusText.value = '会话已断开'
      }
    }
    ws.onerror = () => {
      if (epoch !== connectEpoch) return
      socket = null
      connected.value = false
      connectedAssetId.value = null
      connecting.value = false
      connectingAssetId.value = null
      statusText.value = '连接错误'
    }
  } catch (error) {
    if (epoch !== connectEpoch) return
    socket = null
    connecting.value = false
    connectingAssetId.value = null
    connected.value = false
    connectedAssetId.value = null
    statusText.value = '连接失败'
    ui.notify((error as Error).message, 'error')
  }
}

/** 用户主动点击主机/连接按钮：活跃连接目标不同时先确认。 */
async function connectManual(assetId: number): Promise<void> {
  if (!assetId) return
  if (selectedAssetId.value !== assetId && !canConnectTo(assetId)) {
    ui.notify('当前角色无权连接该节点终端', 'error')
    return
  }
  // Switching is decided by the active connection target, not by mere selection:
  // selecting another row without connecting must not trigger a dialog later.
  const activeTarget = activeConnectionAssetId()
  const switching = activeTarget !== null && activeTarget !== assetId
  // Confirm before mutating the selection: cancelling keeps the current host
  // selected and its live session untouched.
  if (switching && !(await confirmSwitch(assetId))) return
  selectedAssetId.value = assetId
  await connect(true)
}

function canConnectTo(assetId: number): boolean {
  const asset = cmdb.allAssets.find((item) => item.id === assetId)
  return Boolean(asset && canExecOn(asset, auth.isOperator, auth.isAdmin))
}

function selectOnly(assetId: number): void {
  selectedAssetId.value = assetId
}

function sendQuickCommand(command: string): void {
  if (!connected.value) return
  sendFrame({ type: 'input', data: `${command}\r` })
}

function sendCtrlC(): void {
  if (!connected.value) return
  sendFrame({ type: 'input', data: '\x03' })
}

function clearTerminal(): void {
  terminal?.clear()
}

function assetIdFromRoute(): number | null {
  const raw = Array.isArray(route.query.asset_id) ? route.query.asset_id[0] : route.query.asset_id
  const parsed = Number(raw)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

/** 进入页面只选中，不再自动连接首台主机；URL 带 asset_id 时也仅预选中并提示点击连接。 */
async function initializeSelection(): Promise<void> {
  const wanted = assetIdFromRoute()
  if (wanted && cmdb.allAssets.some((asset) => asset.id === wanted && canExecOn(asset, auth.isOperator, auth.isAdmin))) {
    selectedAssetId.value = wanted
    ui.notify(`已选中目标节点，点击「连接」建立 SSH 会话`, 'info')
  } else if (!selectedAssetId.value) {
    const first = execAssets.value.find((asset) => asset.status !== 'offline') ?? execAssets.value[0]
    selectedAssetId.value = first ? first.id : null
  }
  await nextTick()
  fit()
}

watch(
  () => route.query.asset_id,
  async () => {
    if (disposed) return
    await initializeSelection()
  },
)

onMounted(async () => {
  if (!container.value) return
  terminal = new Terminal({
    cursorBlink: true,
    fontSize: 13,
    fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', Consolas, monospace",
    theme: {
      background: '#030706',
      foreground: '#00ff66',
      cursor: '#00ff66',
      black: '#000000',
      brightGreen: '#00ff66',
      green: '#00b34a',
    },
    scrollback: 5000,
    convertEol: false,
  })
  fitAddon = new FitAddon()
  terminal.loadAddon(fitAddon)
  terminal.open(container.value)
  terminal.onData((data) => {
    if (connected.value) sendFrame({ type: 'input', data })
  })
  terminal.onResize(() => sendResize())
  resizeObserver = new ResizeObserver(scheduleFit)
  resizeObserver.observe(container.value)
  fit()

  await cmdb.loadAllAssets()
  if (disposed) return
  await initializeSelection()
})

onBeforeUnmount(() => {
  disposed = true
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  resizeObserver?.disconnect()
  resizeObserver = null
  disconnect()
  terminal?.dispose()
  terminal = null
  fitAddon = null
})
</script>

<template>
  <section class="grid grid-cols-1 gap-4 p-4 sm:p-6 lg:grid-cols-12 lg:gap-5">
    <div class="glass-card space-y-2 rounded-xl p-4 min-w-0 lg:col-span-3">
      <h3 class="mb-1 text-xs font-semibold uppercase text-brand-200">选择目标节点</h3>
      <input
        v-model="hostSearch"
        class="cyber-input w-full rounded-lg px-3 py-1.5 text-xs"
        placeholder="搜索主机名 / IP / 分组..."
        aria-label="搜索主机"
      />
      <div class="max-h-[480px] space-y-1.5 overflow-y-auto">
        <div v-if="visibleAssets.length === 0" class="py-6 text-center text-xs text-slate-400">没有匹配的主机</div>
        <div
          v-for="asset in visibleAssets"
          :key="asset.id"
          class="flex items-center gap-1.5"
        >
          <button
            type="button"
            class="min-w-0 flex-1 rounded-lg border p-2.5 text-left text-xs transition"
            :class="connectedAssetId === asset.id ? 'border-emerald-400/80 bg-emerald-500/15' : selectedAssetId === asset.id ? 'border-brand-400/60 bg-brand-500/5' : 'border-slate-800 hover:border-brand-500/40'"
            @click="selectOnly(asset.id)"
          >
            <div class="flex items-center justify-between">
              <span class="truncate font-semibold text-slate-100">{{ asset.hostname }}</span>
              <span class="flex shrink-0 items-center gap-1.5">
                <span v-if="connectedAssetId === asset.id" class="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-300">已连接</span>
                <span v-else-if="selectedAssetId === asset.id" class="rounded bg-brand-500/15 px-1.5 py-0.5 text-[10px] text-brand-300">当前选中</span>
                <span class="h-2 w-2 rounded-full" :class="statusDotClass(asset.status)"></span>
              </span>
            </div>
            <div class="mt-0.5 flex items-center justify-between font-mono text-[11px] text-slate-400">
              <span class="truncate">{{ asset.ip }}:{{ asset.port }} · {{ asset.auth_type }}</span>
              <span v-if="asset.auth_type === 'local'" class="shrink-0 text-amber-400"> 仅Admin</span>
            </div>
          </button>
          <button
            type="button"
            class="shrink-0 rounded-lg bg-emerald-500/15 px-2.5 py-2 text-[11px] text-emerald-300 hover:bg-emerald-500/30"
            :aria-label="`连接到 ${asset.hostname}`"
            @click="connectManual(asset.id)"
          >
            连接
          </button>
        </div>
      </div>
    </div>

    <div class="flex flex-col gap-3 min-w-0 lg:col-span-9">
      <div class="glass-card flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5">
        <div class="flex items-center gap-2 text-xs">
          <span class="pulse-dot" :class="connected ? 'bg-emerald-400 text-emerald-400' : 'bg-rose-500 text-rose-500'"></span>
          <span class="font-mono text-emerald-300">{{ statusText }}</span>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="command in quickCommands"
            :key="command"
            type="button"
            class="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 font-mono text-[11px] text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
            :disabled="!connected"
            @click="sendQuickCommand(command)"
          >
            {{ command }}
          </button>
          <button
            type="button"
            class="rounded bg-amber-500/15 px-2 py-1 text-[11px] text-amber-300 disabled:opacity-40"
            :disabled="!connected"
            @click="sendCtrlC"
          >
            Ctrl+C
          </button>
          <button type="button" class="rounded bg-slate-700 px-2 py-1 text-[11px] text-slate-200" @click="clearTerminal">清屏</button>
          <button
            type="button"
            class="rounded bg-brand-500/20 px-2 py-1 text-[11px] text-brand-200 disabled:opacity-40"
            :disabled="!selectedAssetId"
            @click="connect()"
          >
            连接 / 重连
          </button>
          <button
            type="button"
            class="rounded bg-rose-500/20 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/30 disabled:opacity-40"
            :disabled="!connected && !connecting"
            @click="disconnect(false)"
          >
            断开连接
          </button>
        </div>
      </div>

      <div class="ssh-terminal-box h-[calc(100vh-15rem)] min-h-[420px] rounded-xl">
        <div ref="container" class="ssh-xterm"></div>
      </div>
      <div class="text-[10px] text-slate-400">
        xterm.js 真终端 · 输入/resize 使用带类型 WebSocket 帧 · 全部指令写入审计日志
      </div>
    </div>
  </section>
</template>
