<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BankSubsystemShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankSubsystemShell.vue'

const AuditView = defineAsyncComponent(() => import('@/views/AuditView.vue'))
const ReleaseSettingsView = defineAsyncComponent(() => import('@/views/ReleaseSettingsView.vue'))
const ChangeRequestPanel = defineAsyncComponent(() => import('@/components/itsm/ChangeRequestPanel.vue'))
const MajorIncidentCard = defineAsyncComponent(() => import('@/components/itsm/MajorIncidentCard.vue'))
const QualityGatePanel = defineAsyncComponent(() => import('@/components/qa/QualityGatePanel.vue'))
const ReleaseJourneyTimeline = defineAsyncComponent(() => import('@/components/metrics/ReleaseJourneyTimeline.vue'))
const ComplianceAuditWorkbench = defineAsyncComponent(
  () => import('@/components/compliance/ComplianceAuditWorkbench.vue'),
)
import {
  freezeReleaseBundle,
  listPipelineRuns,
  listRegistryImages,
  listReleaseBundles,
  opsApprovePipelineRun,
  qaSignoffPipelineRun,
  runQaSecondaryDiff,
  type PipelineRunItem,
  type ReleaseBundleItem,
} from '@/api/bankPlatform'
import { api } from '@/api/client'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type AuditTab =
  | 'overview'
  | 'tickets'
  | 'itsm'
  | 'qa-gate'
  | 'journey'
  | 'diff'
  | 'sod'
  | 'bundles'
  | 'knowledge'
  | 'audit-logs'
  | 'auditor-workbench'
  | 'settings'

interface AuditLogEntry {
  id: number
  username: string
  module: string
  action: string
  target: string
  detail: string
  client_ip: string
  created_at: string
}

interface DiffReport {
  verdict: string
  summary: {
    doc_keys_count: number
    matched_count: number
    mismatched_count: number
    missing_in_platform_count: number
    undocumented_changes_count: number
  }
  diffs: {
    mismatched: Array<Record<string, unknown>>
    missing_in_platform: Array<Record<string, unknown>>
    undocumented_changes: Array<Record<string, unknown>>
  }
}

const route = useRoute()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()
const canAccessAuditorWorkbench = computed(() => Boolean(auth.canAccessAuditWorkbench))

function resolveInitialTab(): AuditTab {
  const path = route?.path || ''
  if (path === '/audit') return 'audit-logs'
  if (path === '/settings') return 'settings'
  const q = route?.query?.tab
  if (q === 'auditor-workbench' && canAccessAuditorWorkbench.value) return 'auditor-workbench'
  if (
    q === 'overview' ||
    q === 'tickets' ||
    q === 'itsm' ||
    q === 'qa-gate' ||
    q === 'journey' ||
    q === 'diff' ||
    q === 'sod' ||
    q === 'bundles' ||
    q === 'knowledge' ||
    q === 'audit-logs' ||
    q === 'settings'
  ) {
    return q
  }
  return 'overview'
}

const activeTab = ref<AuditTab>(resolveInitialTab())
watch(
  () => [route?.path, route?.query?.tab],
  () => {
    activeTab.value = resolveInitialTab()
  },
)
const pipelineRuns = ref<PipelineRunItem[]>([])
const bundles = ref<ReleaseBundleItem[]>([])
const auditLogs = ref<AuditLogEntry[]>([])

const diffForm = reactive({
  version_ref: 'v1.0.0',
  target_env: 'preprod' as 'preprod' | 'prod',
  change_doc_text: 'APP_ENV=preprod\nLOG_LEVEL=INFO',
})
const diffReport = ref<DiffReport | null>(null)
const sodComment = ref('核验通过，符合行内投产合规要求')

const tabs = computed<BankTabItem[]>(() => [
  { id: 'overview', label: '治理总览' },
  { id: 'tickets', label: '投产变更单', badge: pipelineRuns.value.length },
  { id: 'diff', label: 'AI 变量比对' },
  { id: 'sod', label: '三权分立审批' },
  { id: 'bundles', label: '冻结发布包', badge: bundles.value.length },
  { id: 'itsm', label: 'ITSM 变更与故障' },
  { id: 'qa-gate', label: 'QA 准入门禁' },
  { id: 'journey', label: '发布全景' },
  { id: 'knowledge', label: '规范知识库与审计' },
  { id: 'audit-logs', label: '全局审计日志' },
  ...(canAccessAuditorWorkbench.value ? [{ id: 'auditor-workbench', label: '安全审计员专域' }] : []),
  { id: 'settings', label: '发布审核设置' },
])

const sidebarItems = computed<BankSidebarItem[]>(() =>
  appContext.authorizedApps.map((app) => ({
    id: String(app.id),
    title: app.name,
    code: app.code,
    meta: app.tier,
    status: '受控',
  })),
)

const activeApp = computed(() => appContext.selectedApp)

async function loadData() {
  const appId = appContext.selectedAppId
  if (!appId) return
  try {
    const [runs, bnds, audits] = await Promise.all([
      listPipelineRuns({ app_id: appId }),
      listReleaseBundles(appId),
      api.get<AuditLogEntry[]>('/audit/logs?limit=50').catch(() => []),
    ])
    pipelineRuns.value = runs
    bundles.value = bnds
    auditLogs.value = Array.isArray(audits) ? audits : []
    if (runs[0]?.version_ref) {
      diffForm.version_ref = runs[0].version_ref
    }
  } catch (err) {
    ui.notify((err as Error).message || '加载发布审核数据失败', 'error')
  }
}

function handleSelectSidebar(id: string) {
  const numId = Number(id)
  if (!Number.isNaN(numId)) {
    appContext.selectApp(numId)
  }
}

async function handleRunDiff() {
  if (!activeApp.value) return
  try {
    const res = await runQaSecondaryDiff({
      app_id: activeApp.value.id,
      version_ref: diffForm.version_ref,
      target_env: diffForm.target_env,
      change_doc: diffForm.change_doc_text,
    })
    diffReport.value = res as unknown as DiffReport
    ui.notify(`二次比对完成：${diffReport.value.verdict}`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '执行变量比对失败', 'error')
  }
}

async function handleFreezeBundle() {
  if (!activeApp.value) return
  try {
    const imgs = await listRegistryImages(activeApp.value.id)
    const imageRecordId = imgs[0]?.id
    if (!imageRecordId) {
      ui.notify('当前应用暂无可冻结的镜像记录，请先在研发交付中心登记镜像', 'warning')
      return
    }
    await freezeReleaseBundle({
      app_id: activeApp.value.id,
      version_ref: diffForm.version_ref,
      image_record_id: imageRecordId,
      change_summary: `${activeApp.value.code} ${diffForm.version_ref} 冻结发布包`,
      change_doc: diffForm.change_doc_text,
    })
    ui.notify('冻结发布包已生成并完成 SHA256 签名', 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '冻结发布包失败', 'error')
  }
}

async function handleQaSignoff(runId: number) {
  try {
    await qaSignoffPipelineRun(runId, { comment: sodComment.value })
    ui.notify(`变更单 #${runId} 质量签核通过`, 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '质量签核被门禁拦截', 'error')
    await loadData()
  }
}

async function handleOpsApprove(runId: number) {
  try {
    await opsApprovePipelineRun(runId, { comment: sodComment.value })
    ui.notify(`变更单 #${runId} 运维终审放行成功`, 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '运维终审被门禁拦截', 'error')
    await loadData()
  }
}

onMounted(async () => {
  await appContext.refreshApps()
  await loadData()
})

watch(
  () => appContext.selectedAppId,
  () => {
    void loadData()
  },
)
</script>

<template>
  <BankSubsystemShell
    system-name="发布审核与合规中心"
    system-code="REL-AUDIT-03"
    brand-mark="审"
    :tabs="tabs"
    :active-tab="activeTab"
    sidebar-title="待审应用"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="appContext.selectedAppId ? String(appContext.selectedAppId) : undefined"
    @update:active-tab="(id) => (activeTab = id as AuditTab)"
    @select-sidebar="handleSelectSidebar"
  >
    <!-- 1. 治理总览 -->
    <section v-if="activeTab === 'overview'" class="bank-section" aria-label="发布审核总览">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">REL-AUDIT-03 · 受控域治理台</p>
          <h1>发布审核与合规总览 ({{ activeApp?.name || '—' }})</h1>
        </div>
        <span class="bank-seal">受控</span>
      </div>

      <div class="bank-kpi-grid">
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">投产变更单总数</span>
          <strong class="bank-kpi-value">{{ pipelineRuns.length }}</strong>
        </div>
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">待质量/运维签核</span>
          <strong class="bank-kpi-value is-red">
            {{ pipelineRuns.filter((r) => !['completed', 'failed', 'rolled_back'].includes(r.status)).length }}
          </strong>
        </div>
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">已冻结发布包 (SHA256)</span>
          <strong class="bank-kpi-value">{{ bundles.length }}</strong>
        </div>
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">SoD 三权分立链</span>
          <strong class="bank-kpi-value">研发 → 质量 → 运维</strong>
        </div>
      </div>

      <div v-if="activeApp" class="bank-panel">
        <h2>应用投产合规参数</h2>
        <dl class="bank-param-grid">
          <div>
            <dt>应用名称 / 编号</dt>
            <dd>{{ activeApp.name }} ({{ activeApp.code }})</dd>
          </div>
          <div>
            <dt>应用主责人 / 部门</dt>
            <dd>{{ activeApp.owner_username || '—' }} · {{ activeApp.department || '金融科技部' }}</dd>
          </div>
          <div>
            <dt>冻结门禁规则</dt>
            <dd>QA 二次比对无 BLOCK 差异后生成不可变 SHA256 冻结包</dd>
          </div>
          <div>
            <dt>越权拦截审计</dt>
            <dd>同人兼任开发/质量/运维签核强制 403 阻断并写入不可篡改审计日志</dd>
          </div>
        </dl>
      </div>
    </section>

    <!-- 2. 投产变更单 -->
    <section v-else-if="activeTab === 'tickets'" class="bank-section" aria-label="投产变更工单列表">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">变更窗口与流转台账</p>
          <h1>投产变更单 ({{ activeApp?.code || '—' }})</h1>
        </div>
      </div>
      <div class="bank-panel">
        <table class="bank-table" aria-label="发布审核数据表">
          <thead>
            <tr>
              <th>单号</th>
              <th>版本</th>
              <th>执行模式</th>
              <th>当前状态</th>
              <th>开发提交人</th>
              <th>质量签核人</th>
              <th>运维审批人</th>
              <th>开始时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in pipelineRuns" :key="run.id">
              <td class="mono">#{{ run.id }}</td>
              <td class="mono">{{ run.version_ref }}</td>
              <td class="mono">{{ run.execution_mode }}</td>
              <td>{{ run.status }}</td>
              <td>{{ run.submitted_by_username || run.triggered_by || '—' }}</td>
              <td>{{ run.qa_signed_by || '待签核' }}</td>
              <td>{{ run.ops_approved_by || '待审批' }}</td>
              <td class="mono">{{ fmtTime(run.started_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 3. AI 变量比对 -->
    <section v-else-if="activeTab === 'diff'" class="bank-section" aria-label="配置差异核验">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">变更文档 vs 平台三维变量库</p>
          <h1>测试二次比对与差异阻断</h1>
        </div>
      </div>
      <div class="bank-grid-2">
        <form class="bank-panel bank-form" @submit.prevent="handleRunDiff">
          <h2>比对参数</h2>
          <div class="bank-row-2">
            <label class="bank-field">
              <span>版本基线</span>
              <input v-model="diffForm.version_ref" required />
            </label>
            <label class="bank-field">
              <span>目标环境</span>
              <select v-model="diffForm.target_env">
                <option value="preprod">preprod</option>
                <option value="prod">prod</option>
              </select>
            </label>
          </div>
          <label class="bank-field">
            <span>变更文档变量清单（KEY=VALUE）</span>
            <textarea v-model="diffForm.change_doc_text" rows="5" />
          </label>
          <div class="bank-form-actions">
            <button type="submit" class="bank-btn bank-btn-primary">执行二次比对</button>
            <button type="button" class="bank-btn" @click="handleFreezeBundle">生成 SHA256 冻结包</button>
          </div>
        </form>

        <div class="bank-panel">
          <h2>比对结果</h2>
          <div v-if="diffReport" class="bank-stack">
            <div>
              <strong>裁决结果：</strong>
              <span class="bank-badge" :class="diffReport.verdict === 'PASS' ? 'is-ok' : 'is-red'">
                {{ diffReport.verdict }}
              </span>
            </div>
            <p class="mono">
              文档变量: {{ diffReport.summary.doc_keys_count }} · 匹配: {{ diffReport.summary.matched_count }} · 不一致:
              {{ diffReport.summary.mismatched_count }} · 缺失: {{ diffReport.summary.missing_in_platform_count }}
            </p>
          </div>
          <p v-else class="bank-muted">点击左侧“执行二次比对”查看变量一致性报告。</p>
        </div>
      </div>
    </section>

    <!-- 4. 三权分立审批 -->
    <section v-else-if="activeTab === 'sod'" class="bank-section" aria-label="SoD 三权分立审批门禁">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">开发提交 ≠ 质量签核 ≠ 运维放行</p>
          <h1>SoD 三权分立审批门禁</h1>
        </div>
      </div>
      <div class="bank-panel bank-alert-banner is-compact" role="note" data-testid="sod-four-eyes-banner">
        <strong>自提自批禁止（SoD 四眼原则）</strong>
        <p class="bank-muted bank-alert-desc">
          同一用户（含全局管理员）不得兼任同一发布单的开发提交、质量签核与运维放行；违规审批将由后端强制返回 403
          并写入审计链。
        </p>
      </div>
      <div class="bank-panel">
        <label class="bank-field bank-max-w-480 bank-mb-12">
          <span>审批意见</span>
          <input v-model="sodComment" />
        </label>
        <table class="bank-table" aria-label="发布审核数据表">
          <thead>
            <tr>
              <th>变更单</th>
              <th>版本</th>
              <th>提交人</th>
              <th>状态</th>
              <th>签核操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in pipelineRuns" :key="run.id">
              <td class="mono">#{{ run.id }}</td>
              <td class="mono">{{ run.version_ref }}</td>
              <td>{{ run.submitted_by_username || run.triggered_by || '—' }}</td>
              <td>{{ run.status }}</td>
              <td class="bank-actions">
                <button type="button" class="bank-btn" @click="handleQaSignoff(run.id)">质量签核 (QA)</button>
                <button type="button" class="bank-btn bank-btn-primary" @click="handleOpsApprove(run.id)">
                  运维终审 (Ops)
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 5. 冻结发布包 -->
    <section v-else-if="activeTab === 'bundles'" class="bank-section" aria-label="冻结发布包清单">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">不可变发布基线与 SHA256 校验</p>
          <h1>冻结发布包</h1>
        </div>
        <button type="button" class="bank-btn bank-btn-primary" @click="handleFreezeBundle">冻结当前版本</button>
      </div>
      <div class="bank-panel">
        <table class="bank-table" aria-label="发布审核数据表">
          <thead>
            <tr>
              <th>Bundle ID</th>
              <th>版本</th>
              <th>状态</th>
              <th>SHA256 校验摘要</th>
              <th>质量签核人</th>
              <th>签核时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in bundles" :key="b.id">
              <td class="mono">#{{ b.id }}</td>
              <td class="mono">{{ b.version_ref }}</td>
              <td class="mono">{{ b.status }}</td>
              <td class="mono">{{ b.bundle_sha256 }}</td>
              <td>{{ b.qa_signed_by }}</td>
              <td class="mono">{{ fmtTime(b.qa_signed_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 6. 规范知识库与审计 -->
    <section v-else-if="activeTab === 'knowledge'" class="bank-section" aria-label="发布审核知识库">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">越权/SoD 拦截强制留痕</p>
          <h1>合规审计日志</h1>
        </div>
      </div>
      <div class="bank-panel">
        <table class="bank-table" aria-label="发布审核数据表">
          <thead>
            <tr>
              <th>时间</th>
              <th>模块</th>
              <th>动作</th>
              <th>操作人</th>
              <th>目标</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in auditLogs" :key="a.id">
              <td class="mono">{{ fmtTime(a.created_at) }}</td>
              <td class="mono">{{ a.module }}</td>
              <td class="mono">{{ a.action }}</td>
              <td>{{ a.username }}</td>
              <td class="mono">{{ a.target }}</td>
              <td>{{ a.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <!-- 7. 全局审计日志 -->
    <section v-else-if="activeTab === 'audit-logs'" class="bank-section">
      <AuditView />
    </section>

    <!-- 8. 发布审核设置 -->
    <section v-else-if="activeTab === 'auditor-workbench'" class="bank-section">
      <ComplianceAuditWorkbench />
    </section>

    <section v-else-if="activeTab === 'settings'" class="bank-section">
      <ReleaseSettingsView />
    </section>

    <!-- 9. ITSM 变更与重大故障 -->
    <section v-else-if="activeTab === 'itsm'" class="bank-section" aria-label="ITSM 变更与重大故障">
      <ChangeRequestPanel />
      <MajorIncidentCard />
    </section>

    <!-- 10. QA 准入门禁 -->
    <section v-else-if="activeTab === 'qa-gate'" class="bank-section" aria-label="QA 质量门禁与 UAT 签字">
      <QualityGatePanel :app-code="activeApp?.code" />
    </section>

    <!-- 11. 版本端到端发布全景 -->
    <section v-else-if="activeTab === 'journey'" class="bank-section" aria-label="版本发布全景时间线">
      <ReleaseJourneyTimeline :app-code="activeApp?.code" />
    </section>
  </BankSubsystemShell>
</template>

<style scoped>
.bank-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.bank-page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  border-bottom: 2px solid #111111;
  padding-bottom: 10px;
}

.bank-kicker {
  margin: 0;
  font-size: 12px;
  font-weight: 700;
  color: #dc4446;
}

.bank-page-head h1 {
  margin: 2px 0 0;
  font-size: 20px;
  font-weight: 800;
  color: #111111;
}

.bank-seal {
  border: 2px solid #dc4446;
  color: #dc4446;
  font-weight: 800;
  padding: 2px 10px;
  font-size: 13px;
}

.bank-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.bank-kpi-card {
  border: 1px solid #d1d5db;
  border-top: 3px solid #111111;
  background: #ffffff;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bank-kpi-label {
  font-size: 12px;
  color: #4b5563;
  font-weight: 600;
}

.bank-kpi-value {
  font-size: 20px;
  font-weight: 800;
  color: #111111;
}

.bank-kpi-value.is-red {
  color: #dc4446;
}

.bank-panel {
  border: 1px solid #d1d5db;
  background: #ffffff;
  padding: 14px 16px;
  overflow-x: auto;
}

.bank-panel h2 {
  margin: 0 0 12px;
  font-size: 15px;
  font-weight: 700;
  color: #111111;
}

.bank-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.bank-param-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 16px;
  margin: 0;
}

.bank-param-grid dt {
  font-size: 12px;
  color: #4b5563;
  font-weight: 600;
}

.bank-param-grid dd {
  margin: 2px 0 0;
  font-size: 13px;
  color: #111111;
}

.bank-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.bank-table th,
.bank-table td {
  border-bottom: 1px solid #e5e7eb;
  padding: 8px 10px;
  text-align: left;
}

.bank-table th {
  background: #f9fafb;
  font-weight: 700;
  color: #111111;
  border-bottom: 1px solid #111111;
}

.bank-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.bank-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
}

.bank-field input,
.bank-field select,
.bank-field textarea {
  border: 1px solid #9ca3af;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 13px;
  width: 100%;
}

.bank-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.bank-form-actions,
.bank-actions {
  display: flex;
  gap: 8px;
}

.bank-btn {
  border: 1px solid #111111;
  background: #ffffff;
  color: #111111;
  border-radius: 4px;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.bank-btn-primary {
  background: #111111;
  color: #ffffff;
}

.bank-badge {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
}

.bank-badge.is-ok {
  background: #ecfdf5;
  color: #065f46;
  border: 1px solid #10b981;
}

.bank-badge.is-red {
  background: #fef2f2;
  color: #991b1b;
  border: 1px solid #dc4446;
}

.mono {
  font-family: 'Cascadia Code', Consolas, monospace;
}

.bank-muted {
  color: #6b7280;
}
</style>
