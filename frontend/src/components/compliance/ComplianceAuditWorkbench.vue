<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { verifyAamAuditChain } from '@/api/aamPortal'
import { api } from '@/api/client'
import { listMajorIncidents, type MajorIncidentReportItem } from '@/api/itsm'
import {
  fetchRecordingCast,
  fetchRegulatoryPreview,
  killSshSession,
  listActiveSshSessions,
  listSshRecordings,
  verifyWormArchive,
  type ActiveSshSessionItem,
  type SshRecordingItem,
} from '@/api/pamCompliance'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()
const authorized = computed(() => auth.canAccessAuditWorkbench)
const canKickSessions = computed(() => auth.canManageActiveSessions)

const recQuery = ref('')
const recordings = ref<SshRecordingItem[]>([])
const recNotice = ref('')
const activeSessions = ref<ActiveSshSessionItem[]>([])
const sessionNotice = ref('')
const chainResult = ref<{ ok: boolean; checked: number; first_break_id: number | null } | null>(null)
const wormArchiveId = ref('')
const wormResult = ref('')
const incidents = ref<MajorIncidentReportItem[]>([])
const selectedIncidentId = ref<string>('')
const regLoading = ref(false)
const regPreview = ref('')
const regNotice = ref('')

// Offline asciicast player state (strictly text output, zero v-html).
const playerEvents = ref<Array<[number, string, string]>>([])
const playerIndex = ref(0)
const playerPlaying = ref(false)
let playTimer: number | null = null

const playerText = computed(() =>
  playerEvents.value
    .slice(0, playerIndex.value)
    .filter((ev) => ev[1] === 'o')
    .map((ev) => ev[2])
    .join(''),
)

function stopPlayback(): void {
  if (playTimer !== null) window.clearInterval(playTimer)
  playTimer = null
  playerPlaying.value = false
}

function togglePlayback(): void {
  if (playerPlaying.value) {
    stopPlayback()
    return
  }
  if (playerIndex.value >= playerEvents.value.length) playerIndex.value = 0
  playerPlaying.value = true
  playTimer = window.setInterval(() => {
    if (playerIndex.value >= playerEvents.value.length) {
      stopPlayback()
      return
    }
    playerIndex.value += 1
  }, 120)
}

async function openRecording(item: SshRecordingItem): Promise<void> {
  stopPlayback()
  try {
    const cast = await fetchRecordingCast(item.session_id)
    playerEvents.value = Array.isArray(cast.events) ? cast.events : []
    playerIndex.value = Math.min(playerEvents.value.length, 5)
  } catch (err) {
    ui.notify((err as Error).message || '读取录像文件失败', 'error')
  }
}

async function loadRegulatoryPreview(incidentId: string): Promise<void> {
  if (!incidentId) {
    regPreview.value = ''
    regNotice.value = ''
    return
  }
  regLoading.value = true
  try {
    const regRes = await fetchRegulatoryPreview(incidentId)
    regPreview.value = regRes.content
    regNotice.value = regRes.source === 'unavailable' ? regRes.message || '未配置 / 待采集' : ''
  } finally {
    regLoading.value = false
  }
}

async function onIncidentChange(): Promise<void> {
  await loadRegulatoryPreview(selectedIncidentId.value)
}

async function loadAll(): Promise<void> {
  if (!authorized.value) return
  const [recRes, sessRes, incRes] = await Promise.all([
    listSshRecordings(recQuery.value),
    canKickSessions.value ? listActiveSshSessions() : Promise.resolve({ items: [], source: 'live' as const }),
    listMajorIncidents(),
  ])
  recordings.value = recRes.items
  recNotice.value = recRes.source === 'unavailable' ? recRes.message || '未配置 / 待采集' : ''
  activeSessions.value = sessRes.items
  sessionNotice.value = sessRes.source === 'unavailable' ? sessRes.message || '未配置 / 待采集' : ''

  incidents.value = incRes.items
  if (incRes.source === 'unavailable') {
    selectedIncidentId.value = ''
    regPreview.value = ''
    regNotice.value = incRes.message || '未配置 / 待采集'
    return
  }
  if (incidents.value.length === 0) {
    selectedIncidentId.value = ''
    regPreview.value = ''
    regNotice.value = ''
    return
  }
  const stillExists = incidents.value.some((item) => String(item.id) === selectedIncidentId.value)
  if (!stillExists) selectedIncidentId.value = String(incidents.value[0].id)
  await loadRegulatoryPreview(selectedIncidentId.value)
}

async function handleVerifyChain(): Promise<void> {
  try {
    chainResult.value = await verifyAamAuditChain()
    ui.notify(
      chainResult.value.ok
        ? `审计哈希链校验通过（共 ${chainResult.value.checked} 条）`
        : `审计哈希链存在断点 #${chainResult.value.first_break_id}`,
      chainResult.value.ok ? 'success' : 'error',
    )
  } catch (err) {
    ui.notify((err as Error).message || '核验失败', 'error')
  }
}

async function handleKick(sessionId: string): Promise<void> {
  const ok = await ui.confirmDialog({
    title: '强制踢出在线 SSH 会话',
    message: `确认立即中断会话 ${sessionId} 吗？该操作将写入审计哈希链。`,
    confirmText: '强制踢出',
    danger: true,
  })
  if (!ok) return
  try {
    await killSshSession(sessionId)
    ui.notify(`已强制下线会话 ${sessionId}`, 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '踢出操作失败', 'error')
  }
}

async function handleExportWorm(): Promise<void> {
  try {
    await api.download('/compliance/worm/export', 'worm-audit-archive.zip')
    ui.notify('已发起下载：WORM 合规归档（worm-audit-archive.zip）', 'info')
  } catch (err) {
    ui.notify((err as Error).message || 'WORM 归档接口暂未接入', 'error')
  }
}

async function handleVerifyWorm(): Promise<void> {
  if (!wormArchiveId.value.trim()) {
    ui.notify('请输入归档文件名', 'warning')
    return
  }
  try {
    const res = await verifyWormArchive(wormArchiveId.value.trim())
    if (res.ok) {
      const filesPart = typeof res.files_checked === 'number' ? ` · 已核验 ${res.files_checked} 个文件` : ''
      wormResult.value = `校验通过 · SHA256=${res.archive_sha256 || '未返回摘要'}${filesPart}`
    } else {
      wormResult.value = `校验失败 · ${res.error || '归档完整性异常'}`
    }
  } catch (err) {
    wormResult.value = `校验请求失败 · ${(err as Error).message || '校验接口暂不可用'}`
  }
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
}

onMounted(() => {
  void loadAll()
})
onBeforeUnmount(() => stopPlayback())
</script>

<template>
  <section class="audit-wb" aria-label="安全审计员专域工作台" data-testid="compliance-audit-workbench">
    <div v-if="!authorized" class="audit-forbidden" role="alert" data-testid="audit-workbench-forbidden">
      <h2>无权访问安全审计员专域</h2>
      <p>依据银行三权分立原则，会话录像检索、在线会话强踢与 WORM 合规归档仅对「安全审计员 / 管理员」开放。</p>
    </div>

    <template v-else>
      <div class="audit-head">
        <div>
          <p class="audit-kicker">三权分立 · 独立安全审计员专域</p>
          <h1>会话录像回放、哈希链核验与监管快报</h1>
        </div>
        <div class="audit-actions">
          <button type="button" class="bank-btn bank-btn-primary" @click="handleVerifyChain">一键核验审计哈希链</button>
          <button type="button" class="bank-btn" @click="handleExportWorm">导出 WORM 归档</button>
          <button type="button" class="bank-btn" @click="loadAll">刷新</button>
        </div>
      </div>

      <div v-if="chainResult" class="audit-notice" :class="chainResult.ok ? 'is-ok' : 'is-bad'">
        哈希链核验结果：{{
          chainResult.ok ? `完好（共核验 ${chainResult.checked} 条）` : `异常断点 #${chainResult.first_break_id}`
        }}
      </div>

      <div class="audit-grid">
        <div class="audit-panel">
          <h2>SSH 会话录像检索与回放</h2>
          <div class="audit-row">
            <input v-model="recQuery" placeholder="按账号 / 主机搜索..." class="audit-input" />
            <button type="button" class="bank-btn" @click="loadAll">查询</button>
          </div>
          <div v-if="recNotice" class="audit-notice">{{ recNotice }}</div>
          <ul v-else-if="recordings.length" class="audit-list">
            <li v-for="rec in recordings" :key="rec.session_id" class="audit-list-item">
              <span>
                {{ rec.username }} @ {{ rec.asset_name }}
                <span v-if="rec.client_ip"> ({{ rec.client_ip }})</span>
                · {{ formatBytes(rec.size_bytes) }}
                <span v-if="rec.started_at" class="mono"> · {{ rec.started_at }}</span>
              </span>
              <button
                type="button"
                class="bank-btn"
                :data-testid="`ssh-replay-btn-${rec.session_id}`"
                @click="openRecording(rec)"
              >
                回放
              </button>
            </li>
          </ul>
          <div v-else class="audit-empty">暂无录像记录。</div>

          <div v-if="playerEvents.length" class="audit-player">
            <div class="audit-row">
              <button type="button" class="bank-btn" @click="togglePlayback">
                {{ playerPlaying ? '暂停' : '播放' }}
              </button>
              <input v-model.number="playerIndex" type="range" min="0" :max="playerEvents.length" class="audit-range" />
            </div>
            <pre class="audit-screen">{{ playerText }}</pre>
          </div>
        </div>

        <div class="audit-panel">
          <h2>在线会话监控与强踢</h2>
          <p v-if="!canKickSessions" class="audit-meta">仅系统管理员/安全保密员可查看与强制下线在线会话</p>
          <div v-if="sessionNotice" class="audit-notice">{{ sessionNotice }}</div>
          <ul v-else-if="activeSessions.length" class="audit-list">
            <li v-for="sess in activeSessions" :key="sess.session_id" class="audit-list-item">
              <span class="mono">
                {{ sess.username }} [{{ sess.role || 'unknown' }}] ·
                {{ sess.asset_id !== null ? `资产 #${sess.asset_id}` : '未绑定资产' }}
                <span v-if="sess.asset_auth_type"> · {{ sess.asset_auth_type }}</span>
                <span v-if="sess.connected_at"> · {{ sess.connected_at }}</span>
              </span>
              <button
                v-if="canKickSessions"
                type="button"
                class="bank-btn bank-btn-danger"
                @click="handleKick(sess.session_id)"
              >
                强踢
              </button>
            </li>
          </ul>
          <div v-else-if="canKickSessions" class="audit-empty">当前无在线会话。</div>

          <h2 class="audit-subhead">WORM 归档校验</h2>
          <div class="audit-row">
            <input
              v-model="wormArchiveId"
              placeholder="归档文件名（如 compliance-bundle-....zip）"
              class="audit-input"
              data-testid="worm-archive-input"
            />
            <button type="button" class="bank-btn" data-testid="worm-verify-btn" @click="handleVerifyWorm">
              校验完整性
            </button>
          </div>
          <div v-if="wormResult" class="audit-meta" data-testid="worm-verify-result">{{ wormResult }}</div>
        </div>
      </div>

      <div class="audit-panel">
        <div class="audit-head">
          <h2>30 分钟监管快报预览</h2>
          <select
            v-if="incidents.length"
            v-model="selectedIncidentId"
            class="audit-input"
            aria-label="选择重大故障"
            data-testid="regulatory-incident-select"
            @change="onIncidentChange"
          >
            <option v-for="inc in incidents" :key="inc.id" :value="String(inc.id)">
              {{ inc.incident_code || `#${inc.id}` }} · {{ inc.title }}
            </option>
          </select>
        </div>
        <div v-if="regNotice" class="audit-notice">{{ regNotice }}</div>
        <div v-else-if="incidents.length === 0" class="audit-empty">暂无重大故障报告，无法生成监管快报</div>
        <div v-else-if="regLoading" class="audit-empty">正在生成监管快报预览...</div>
        <pre v-else-if="regPreview" class="audit-report">{{ regPreview }}</pre>
        <div v-else class="audit-empty">当前暂无待上报监管快报。</div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.audit-wb {
  display: flex;
  flex-direction: column;
  gap: 14px;
  max-width: 100%;
  overflow-x: hidden;
}
.audit-forbidden {
  background: #fef2f2;
  border: 1px solid #b91c1c;
  color: #991b1b;
  border-radius: 6px;
  padding: 20px;
}
.audit-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.audit-kicker {
  margin: 0;
  font-size: 11px;
  font-weight: 700;
  color: #8e1b1d;
}
.audit-head h1 {
  margin: 2px 0 0;
  font-size: 18px;
  font-weight: 800;
}
.audit-actions,
.audit-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.audit-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 14px;
}
.audit-panel {
  background: #fff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 14px;
  min-width: 0;
  overflow-x: auto;
}
.audit-panel h2 {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 800;
}
.audit-subhead {
  margin-top: 14px;
}
.audit-input {
  flex: 1;
  min-width: 140px;
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 12px;
}
.audit-range {
  flex: 1;
}
.audit-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
  margin-top: 8px;
}
.audit-notice.is-ok {
  background: #f0fdf4;
  border-color: #16a34a;
  color: #166534;
}
.audit-notice.is-bad {
  background: #fef2f2;
  border-color: #b91c1c;
  color: #991b1b;
}
.audit-list {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.audit-list-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 8px;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.audit-player {
  margin-top: 10px;
}
.audit-screen {
  margin-top: 8px;
  background: #0a0f0d;
  color: #00ff66;
  padding: 10px;
  border-radius: 4px;
  font-size: 12px;
  max-height: 200px;
  overflow: auto;
  white-space: pre-wrap;
}
.audit-report {
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 10px;
  font-size: 12px;
  white-space: pre-wrap;
  max-height: 240px;
  overflow: auto;
}
.audit-empty,
.audit-meta {
  font-size: 12px;
  color: #6b7280;
  margin-top: 8px;
}
</style>
