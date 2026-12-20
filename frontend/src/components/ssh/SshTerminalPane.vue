<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { parseWsControlEvent, shouldReconnectWs, WS_SESSION_REVOKED_CODE, wsCloseMessage } from '@/utils/wsSession'

export interface SshPaneStatus {
  tabId: string
  assetId: number | null
  connected: boolean
  connecting: boolean
  reconnecting: boolean
  sessionRevoked: boolean
  statusText: string
}

const props = defineProps<{
  tabId: string
  assetId: number | null
  hostname: string
  dualControlToken?: string
  changeTicket?: string
}>()

const emit = defineEmits<{
  (e: 'status-change', status: SshPaneStatus): void
}>()

const ui = useUiStore()
const container = ref<HTMLDivElement | null>(null)
const connected = ref(false)
const connecting = ref(false)
const reconnecting = ref(false)
const sessionRevoked = ref(false)
const gateDenied = ref(false)
const statusText = ref('未连接')

let connectEpoch = 0
let manualDisconnect = false
let reconnectAttempt = 0
let reconnectTimer: number | null = null
let terminal: Terminal | null = null
let fitAddon: FitAddon | null = null
let socket: WebSocket | null = null
let resizeObserver: ResizeObserver | null = null
let resizeTimer: number | null = null
let disposed = false

const MAX_RECONNECT_ATTEMPTS = 4

function emitStatus(): void {
  emit('status-change', {
    tabId: props.tabId,
    assetId: connected.value || connecting.value ? props.assetId : null,
    connected: connected.value,
    connecting: connecting.value,
    reconnecting: reconnecting.value,
    sessionRevoked: sessionRevoked.value,
    statusText: statusText.value,
  })
}

function clearReconnectTimer(): void {
  if (reconnectTimer !== null) {
    window.clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
}

function fit(): void {
  if (!fitAddon || !terminal) return
  try {
    fitAddon.fit()
  } catch {
    // Container may be detached during route/tab transitions.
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

function disconnect(silent = true, resetAttempts = true): void {
  manualDisconnect = true
  clearReconnectTimer()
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
  reconnecting.value = false
  if (resetAttempts) reconnectAttempt = 0
  if (!silent) statusText.value = '未连接'
  emitStatus()
}

function scheduleReconnect(targetAssetId: number): void {
  if (disposed || manualDisconnect || sessionRevoked.value || gateDenied.value) return
  if (reconnectAttempt >= MAX_RECONNECT_ATTEMPTS) {
    reconnecting.value = false
    statusText.value = '连接已断开（已达自动重连上限）'
    writeSystem(statusText.value, '\x1b[1;31m')
    emitStatus()
    return
  }
  reconnectAttempt += 1
  const delayMs = Math.min(16_000, 1000 * 2 ** (reconnectAttempt - 1))
  reconnecting.value = true
  statusText.value = `网络抖动，${Math.round(delayMs / 1000)}s 后尝试第 ${reconnectAttempt} 次重连...`
  writeSystem(statusText.value, '\x1b[1;33m')
  emitStatus()
  clearReconnectTimer()
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = null
    if (!disposed && !manualDisconnect && !sessionRevoked.value && !gateDenied.value) {
      void connect(targetAssetId, undefined, true, props.changeTicket)
    }
  }, delayMs)
}

async function connect(
  targetAssetId = props.assetId,
  approvalToken = props.dualControlToken,
  isRetry = false,
  changeTicket = props.changeTicket,
): Promise<void> {
  if (!targetAssetId) return
  disconnect(true, !isRetry)
  manualDisconnect = false
  const epoch = ++connectEpoch
  connecting.value = true
  sessionRevoked.value = false
  gateDenied.value = false
  statusText.value = '正在建立 SSH 双向通道...'
  emitStatus()
  if (!isRetry) {
    terminal?.reset()
    terminal?.write('\x1b[1;36m[正在申请一次性 WS 票据并连接目标节点...]\x1b[0m\r\n')
  }
  try {
    const trimmedTicket = changeTicket?.trim()
    const wsOptions = {
      ...(approvalToken ? { dualControlToken: approvalToken } : {}),
      ...(trimmedTicket ? { changeTicket: trimmedTicket } : {}),
    }
    const ws =
      Object.keys(wsOptions).length > 0
        ? await api.openWs(`/ws/ssh/${targetAssetId}`, wsOptions)
        : await api.openWs(`/ws/ssh/${targetAssetId}`)
    if (disposed || epoch !== connectEpoch) {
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
      connecting.value = false
      reconnecting.value = false
      reconnectAttempt = 0
      statusText.value = `SSH 双向实时通道已建立 · ${props.hostname || targetAssetId}`
      fit()
      sendResize()
      terminal?.focus()
      emitStatus()
    }
    ws.onmessage = (event) => {
      const control = parseWsControlEvent(event.data)
      if (control?.event === 'session_revoked') {
        sessionRevoked.value = true
        connected.value = false
        reconnecting.value = false
        clearReconnectTimer()
        statusText.value = '会话已失效（已登出/权限变更）'
        writeSystem(control.message, '\x1b[1;31m')
        terminal?.write('\x1b[2m[连接已被服务端吊销，已阻断自动重连]\x1b[0m\r\n')
        ui.notify(control.message, 'error')
        emitStatus()
        return
      }
      if (control?.event === 'prod_gate_denied') {
        const readable = `${control.code}: ${control.message}`
        gateDenied.value = true
        connected.value = false
        connecting.value = false
        reconnecting.value = false
        clearReconnectTimer()
        statusText.value = `门禁拒绝 · ${readable}`
        writeSystem(readable, '\x1b[1;31m')
        terminal?.write('\x1b[2m[生产变更门禁已拒绝连接，已阻断自动重连]\x1b[0m\r\n')
        ui.notify(readable, 'error')
        emitStatus()
        return
      }
      if (control?.event === 'auth_ok') {
        statusText.value = '双人复核握手验证通过'
        emitStatus()
        return
      }
      terminal?.write(String(event.data))
    }
    ws.onclose = (event) => {
      if (epoch !== connectEpoch) return
      socket = null
      connected.value = false
      connecting.value = false
      if (sessionRevoked.value || gateDenied.value) {
        clearReconnectTimer()
        reconnecting.value = false
        emitStatus()
        return
      }
      const message = wsCloseMessage(event.code)
      if (message) {
        writeSystem(message, '\x1b[1;31m')
        statusText.value = event.code === WS_SESSION_REVOKED_CODE ? '会话已失效（已登出/权限变更）' : message
        if (event.code === WS_SESSION_REVOKED_CODE) {
          sessionRevoked.value = true
          ui.notify(message, 'error')
        }
        if (!shouldReconnectWs(event.code)) {
          clearReconnectTimer()
          reconnecting.value = false
          terminal?.write('\x1b[2m[服务端已拒绝或吊销连接，已阻断自动重连]\x1b[0m\r\n')
          emitStatus()
          return
        }
      } else {
        writeSystem('会话已断开', '\x1b[1;33m')
        statusText.value = '会话已断开'
      }
      emitStatus()
      // Only auto-reconnect on abnormal drops (not clean user close 1000 / auth rejection).
      if (!manualDisconnect && event.code !== 1000 && shouldReconnectWs(event.code)) {
        scheduleReconnect(targetAssetId)
      }
    }
    ws.onerror = () => {
      if (epoch !== connectEpoch) return
      socket = null
      connected.value = false
      connecting.value = false
      statusText.value = '连接错误'
      emitStatus()
    }
  } catch (error) {
    if (epoch !== connectEpoch) return
    socket = null
    connecting.value = false
    connected.value = false
    statusText.value = '连接失败'
    emitStatus()
    ui.notify((error as Error).message, 'error')
  }
}

function sendInput(data: string): void {
  if (!connected.value) return
  sendFrame({ type: 'input', data })
  terminal?.focus()
}

function clearTerminal(): void {
  terminal?.clear()
}

onMounted(() => {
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
})

onBeforeUnmount(() => {
  disposed = true
  clearReconnectTimer()
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  resizeObserver?.disconnect()
  resizeObserver = null
  disconnect()
  terminal?.dispose()
  terminal = null
  fitAddon = null
})

defineExpose({ connect, disconnect, sendInput, clearTerminal, fit })
</script>

<template>
  <div class="ssh-terminal-box ssh-terminal-height min-h-[360px] rounded-card" :data-testid="`ssh-pane-${props.tabId}`">
    <div ref="container" class="ssh-xterm"></div>
  </div>
</template>

<style scoped>
.ssh-terminal-height {
  height: calc(100vh - 16rem);
  height: calc(100dvh - 16rem);
}
</style>
