<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  fetchQualityGates,
  fetchTestEnvReservations,
  submitUatSignoff,
  type GateCheckStatus,
  type TestEnvReservation,
  type TestGateRecord,
} from '@/api/qaGate'
import TestEnvBoard from '@/components/qa/TestEnvBoard.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  appCode?: string
}>()

const emit = defineEmits<{
  (e: 'release-request', gate: TestGateRecord): void
}>()

const auth = useAuthStore()
const ui = useUiStore()
const canWrite = computed(() => auth.can('operator'))

const loading = ref(false)
const gateSource = ref<'live' | 'unconfigured'>('unconfigured')
const envSource = ref<'live' | 'unconfigured'>('unconfigured')
const statusMessage = ref('')
const gates = ref<TestGateRecord[]>([])
const envs = ref<TestEnvReservation[]>([])
const selectedId = ref<number | null>(null)

const signoffForm = reactive({
  status: 'approved' as 'approved' | 'rejected',
  business_owner: auth.user?.username || '',
  qa_owner: auth.user?.username || '',
  opinion: '',
})
const signing = ref(false)

const STATUS_META: Record<GateCheckStatus, { label: string; tone: string }> = {
  passed: { label: '通过', tone: 'is-ok' },
  failed: { label: '未通过（阻断）', tone: 'is-bad' },
  unconfigured: { label: '未配置 / 未采集', tone: 'is-warn' },
  skipped: { label: '已跳过（未校验）', tone: 'is-warn' },
  pending: { label: '待执行', tone: 'is-neutral' },
}

const selectedGate = computed(() => gates.value.find((g) => g.id === selectedId.value) ?? gates.value[0] ?? null)

const isReleaseBlocked = computed(() => {
  const g = selectedGate.value
  if (!g) return true
  return !g.release_allowed
})

function vulnText(critical: number | null, high: number | null, status: GateCheckStatus): string {
  if (status === 'unconfigured' || critical === null || high === null) return '未配置 / 未采集'
  return `Critical: ${critical} / High: ${high}`
}

async function loadAll() {
  loading.value = true
  try {
    const [gRes, eRes] = await Promise.all([fetchQualityGates(props.appCode), fetchTestEnvReservations()])
    gates.value = gRes.items
    gateSource.value = gRes.source
    statusMessage.value = gRes.message || ''
    envs.value = eRes.items
    envSource.value = eRes.source
    if (gRes.items.length > 0 && (selectedId.value === null || !gRes.items.some((i) => i.id === selectedId.value))) {
      selectedId.value = gRes.items[0].id
    }
  } finally {
    loading.value = false
  }
}

async function handleUatSignoff() {
  const g = selectedGate.value
  if (!g) return
  if (!signoffForm.business_owner.trim()) {
    ui.notify('请填写业务负责人', 'error')
    return
  }
  if (!signoffForm.qa_owner.trim()) {
    ui.notify('请填写测试负责人', 'error')
    return
  }
  if (!signoffForm.opinion.trim()) {
    ui.notify('请填写 UAT 验收结论说明', 'error')
    return
  }
  signing.value = true
  try {
    await submitUatSignoff(g.id, {
      application: g.app_code,
      version: g.version_ref,
      image_digest: g.image_digest || undefined,
      business_owner: signoffForm.business_owner.trim(),
      qa_owner: signoffForm.qa_owner.trim(),
      status: signoffForm.status,
      opinion: signoffForm.opinion.trim(),
    })
    signoffForm.opinion = ''
    ui.notify('UAT 验收签字已提交留痕', 'success')
    await loadAll()
  } catch (err) {
    ui.notify(err instanceof Error ? err.message : '提交 UAT 签字失败', 'error')
  } finally {
    signing.value = false
  }
}

watch(
  () => props.appCode,
  () => void loadAll(),
)
onMounted(() => void loadAll())
</script>

<template>
  <section class="qg-root" data-testid="quality-gate-panel">
    <div class="qg-panel">
      <div class="bank-card-head">
        <div>
          <h2>QA 质量门禁与供应链准入</h2>
          <span class="bank-card-meta">自动化测试覆盖率、SAST/SCA/镜像漏洞、SBOM 验签与 UAT 验收签字单</span>
        </div>
        <button type="button" class="bank-btn is-sm" @click="loadAll">刷新门禁</button>
      </div>

      <div
        v-if="gateSource === 'unconfigured'"
        class="qg-unconfigured-banner"
        role="status"
        data-testid="qa-unconfigured-banner"
      >
        {{ statusMessage || '未配置 / 未采集：后端 QA 门禁与外部扫描器暂未接入，严禁显示为通过。' }}
      </div>

      <div v-if="gates.length === 0" class="qg-empty-grid">
        <div class="qg-metric-card is-warn">
          <span class="qg-metric-label">自动化测试覆盖率</span>
          <strong>未采集</strong>
        </div>
        <div class="qg-metric-card is-warn">
          <span class="qg-metric-label">SAST 静态扫描</span>
          <strong>未配置</strong>
        </div>
        <div class="qg-metric-card is-warn">
          <span class="qg-metric-label">镜像漏洞（Critical / High）</span>
          <strong>未采集</strong>
        </div>
        <div class="qg-metric-card is-warn">
          <span class="qg-metric-label">UAT 验收签字单</span>
          <strong>待校验</strong>
        </div>
        <div class="qg-block-footer">
          <span class="bank-badge is-bad">生产放行已阻断（门禁数据缺失）</span>
          <button type="button" class="bank-btn is-primary" disabled data-testid="qa-release-btn">
            放行生产发布（未满足准入）
          </button>
        </div>
      </div>

      <template v-else-if="selectedGate">
        <div class="qg-selector">
          <button
            v-for="g in gates"
            :key="g.id"
            type="button"
            class="bank-btn is-sm"
            :class="{ 'is-primary': g.id === selectedGate.id }"
            @click="selectedId = g.id"
          >
            {{ g.app_code }} · {{ g.version_ref }}
          </button>
        </div>

        <div class="qg-metrics-grid">
          <div class="qg-metric-card">
            <span class="qg-metric-label">测试计划 / 通过率</span>
            <strong>{{ selectedGate.pass_rate === null ? '未采集' : `${selectedGate.pass_rate}%` }}</strong>
            <span class="bank-muted bank-text-xs">{{ selectedGate.test_plan_name || '未绑定计划' }}</span>
          </div>
          <div class="qg-metric-card">
            <span class="qg-metric-label">代码覆盖率</span>
            <strong>{{
              selectedGate.coverage_percent === null ? '未采集' : `${selectedGate.coverage_percent}%`
            }}</strong>
            <span class="bank-muted bank-text-xs">单元测试状态：未采集</span>
          </div>
          <div class="qg-metric-card" :class="{ 'is-bad': selectedGate.sast_status === 'failed' }">
            <span class="qg-metric-label">SAST 扫描（{{ selectedGate.sast_tool || '未配置工具' }}）</span>
            <span class="bank-badge" :class="STATUS_META[selectedGate.sast_status].tone">
              {{ STATUS_META[selectedGate.sast_status].label }}
            </span>
          </div>
          <div class="qg-metric-card" :class="{ 'is-bad': (selectedGate.image_vulns.critical ?? 0) > 0 }">
            <span class="qg-metric-label">镜像漏洞</span>
            <strong>{{
              vulnText(
                selectedGate.image_vulns.critical,
                selectedGate.image_vulns.high,
                selectedGate.image_vulns.status,
              )
            }}</strong>
          </div>
          <div class="qg-metric-card" :class="{ 'is-bad': (selectedGate.sca_vulns.critical ?? 0) > 0 }">
            <span class="qg-metric-label">SCA 依赖漏洞</span>
            <strong>{{
              vulnText(selectedGate.sca_vulns.critical, selectedGate.sca_vulns.high, selectedGate.sca_vulns.status)
            }}</strong>
          </div>
          <div class="qg-metric-card">
            <span class="qg-metric-label">SBOM / 签名验签</span>
            <span class="bank-badge" :class="STATUS_META[selectedGate.sbom_status].tone">
              SBOM：{{ STATUS_META[selectedGate.sbom_status].label }}
            </span>
            <span class="bank-badge" :class="STATUS_META[selectedGate.signature_status].tone">
              签名：{{ STATUS_META[selectedGate.signature_status].label }}
            </span>
          </div>
        </div>

        <div v-if="selectedGate.blockers.length > 0" class="qg-blocker-box" role="alert" data-testid="qa-blocker-list">
          <strong>阻断原因：</strong>
          <ul>
            <li v-for="(b, idx) in selectedGate.blockers" :key="idx">{{ b }}</li>
          </ul>
          <p v-if="selectedGate.unwaived_findings?.length" class="bank-mt-8" data-testid="qa-unwaived-findings">
            未豁免 Finding ID：<span class="bank-mono">{{ selectedGate.unwaived_findings.join(', ') }}</span>
          </p>
        </div>

        <div class="qg-uat-card">
          <div class="bank-card-row">
            <h3>UAT 验收签字单</h3>
            <span
              class="bank-badge"
              :class="
                selectedGate.uat_signoff.status === 'approved'
                  ? 'is-ok'
                  : selectedGate.uat_signoff.status === 'rejected'
                    ? 'is-bad'
                    : 'is-warn'
              "
            >
              {{
                selectedGate.uat_signoff.status === 'approved'
                  ? '已签字通过'
                  : selectedGate.uat_signoff.status === 'rejected'
                    ? '已驳回'
                    : '待签字 / 未采集'
              }}
            </span>
          </div>
          <dl class="bank-kv-grid bank-mt-8">
            <div class="bank-kv">
              <span>绑定制品摘要 (Digest)</span>
              <b class="bank-mono" data-testid="qa-gate-digest">{{
                selectedGate.image_digest || '缺失镜像摘要（严格模式阻断）'
              }}</b>
            </div>
            <div class="bank-kv">
              <span>签字人</span>
              <b>{{ selectedGate.uat_signoff.signer || '待签字' }}</b>
            </div>
            <div class="bank-kv">
              <span>签字时间</span>
              <b class="bank-mono">{{ selectedGate.uat_signoff.signed_at || '—' }}</b>
            </div>
            <div class="bank-kv">
              <span>验收结论</span>
              <b>{{ selectedGate.uat_signoff.conclusion || '暂无说明' }}</b>
            </div>
          </dl>

          <form
            v-if="canWrite"
            class="qg-signoff-form bank-mt-10"
            data-testid="qa-uat-form"
            @submit.prevent="handleUatSignoff"
          >
            <input
              v-model="signoffForm.business_owner"
              class="bank-input"
              aria-label="业务负责人"
              data-testid="qa-uat-business-owner"
              placeholder="业务负责人 *"
            />
            <input
              v-model="signoffForm.qa_owner"
              class="bank-input"
              aria-label="测试负责人"
              data-testid="qa-uat-qa-owner"
              placeholder="测试负责人 *"
            />
            <select v-model="signoffForm.status" class="bank-select bank-w-130" aria-label="验收结论">
              <option value="approved">签字通过</option>
              <option value="rejected">驳回整改</option>
            </select>
            <input
              v-model="signoffForm.opinion"
              class="bank-input bank-flex-grow-input"
              data-testid="qa-uat-opinion"
              placeholder="填写 UAT 验收结论与遗留风险说明 *"
            />
            <button type="submit" class="bank-btn is-primary" :disabled="signing">在线签字</button>
          </form>
        </div>

        <div class="qg-block-footer">
          <span class="bank-badge" :class="isReleaseBlocked ? 'is-bad' : 'is-ok'">
            {{ isReleaseBlocked ? '存在非通过或未采集项，禁止放行生产' : '全部准入门禁校验通过' }}
          </span>
          <button
            type="button"
            class="bank-btn is-primary"
            :disabled="isReleaseBlocked"
            data-testid="qa-release-btn"
            @click="emit('release-request', selectedGate)"
          >
            {{ isReleaseBlocked ? '放行生产发布（已阻断）' : '放行生产发布' }}
          </button>
        </div>
      </template>
    </div>

    <TestEnvBoard :envs="envs" :source="envSource" />
  </section>
</template>

<style scoped>
.qg-root {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.qg-panel {
  border: 1px solid #d1d5db;
  background: #ffffff;
}

.qg-unconfigured-banner {
  padding: 9px 14px;
  background: #fffbeb;
  border-bottom: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
  font-weight: 600;
}

.qg-selector {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  padding: 12px 14px 0;
}

.qg-empty-grid,
.qg-metrics-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  padding: 14px;
}

.qg-metric-card {
  border: 1px solid #d1d5db;
  border-top: 3px solid #111111;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: #fafafa;
}

.qg-metric-card.is-warn {
  border-top-color: #d97706;
  background: #fffbeb;
}

.qg-metric-card.is-bad {
  border-top-color: #b91c1c;
  background: #fef2f2;
}

.qg-metric-label {
  font-size: 11px;
  color: #4b5563;
  font-weight: 600;
}

.qg-blocker-box {
  margin: 0 14px 12px;
  padding: 10px 12px;
  background: #fef2f2;
  border: 1px solid #dc4446;
  color: #991b1b;
  font-size: 12px;
}

.qg-blocker-box ul {
  margin: 4px 0 0;
  padding-left: 18px;
  list-style: disc;
}

.qg-uat-card {
  margin: 0 14px 12px;
  padding: 12px;
  border: 1px solid #d1d5db;
  background: #fafafa;
}

.qg-signoff-form {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

.qg-block-footer {
  grid-column: 1 / -1;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-top: 1px solid #e5e7eb;
  background: #f9fafb;
}

@media (max-width: 900px) {
  .qg-empty-grid,
  .qg-metrics-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
