<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '@/api/client'
import {
  SECRET_KIND_LABELS,
  listSecretAssets,
  verifySecretAsset,
  type SecretAssetItem,
  type SecretAssetKind,
  type SecretVerifyResult,
} from '@/api/secrets'
import { fmtTime } from '@/utils/time'

const props = defineProps<{
  canVerify: boolean
  isAuditorOnly: boolean
}>()

const KIND_OPTIONS: Array<{ value: SecretAssetKind; label: string }> = (
  Object.entries(SECRET_KIND_LABELS) as Array<[SecretAssetKind, string]>
).map(([value, label]) => ({ value, label }))

const loading = ref(false)
const unavailable = ref(false)
const unavailableReason = ref('')
const items = ref<SecretAssetItem[]>([])
const total = ref(0)

const filterKind = ref('')
const filterEnv = ref('')
const filterWindow = ref('')

const selectedAsset = ref<SecretAssetItem | null>(null)
const verifyingId = ref<string | number | null>(null)
const verifyResults = ref<Record<string, SecretVerifyResult>>({})

function kindLabel(kind: string): string {
  return SECRET_KIND_LABELS[kind as SecretAssetKind] || kind
}

export interface ExpiryBadge {
  label: string
  tone: 'is-red' | 'is-warn' | 'is-info' | 'is-ok' | 'is-muted'
}

function getExpiryBadge(expiresAt: string | null | undefined, nowMs = Date.now()): ExpiryBadge {
  if (!expiresAt) return { label: '未设置', tone: 'is-muted' }
  const target = Date.parse(expiresAt)
  if (Number.isNaN(target)) return { label: '未知', tone: 'is-muted' }
  const diffDays = (target - nowMs) / (1000 * 60 * 60 * 24)
  if (diffDays < 0) return { label: '已过期', tone: 'is-red' }
  if (diffDays <= 1) return { label: 'T-1', tone: 'is-red' }
  if (diffDays <= 7) return { label: 'T-7', tone: 'is-warn' }
  if (diffDays <= 30) return { label: 'T-30', tone: 'is-info' }
  return { label: '正常', tone: 'is-ok' }
}

const VERIFY_LABELS: Record<SecretVerifyResult['result'], { label: string; tone: string }> = {
  ok: { label: '验活通过', tone: 'is-ok' },
  failed: { label: '验活失败', tone: 'is-red' },
  unconfigured: { label: '未配置探针', tone: 'is-warn' },
}

// Explicit allow-list of redacted metadata fields rendered in the detail drawer.
const selectedMetadataRows = computed(() => {
  const a = selectedAsset.value
  if (!a) return []
  return [
    { label: '资产 ID', value: String(a.id) },
    { label: '名称', value: a.name },
    { label: '类型 (kind)', value: `${kindLabel(a.kind)} (${a.kind})` },
    { label: '环境', value: a.environment || '—' },
    { label: '负责人', value: a.owner || '—' },
    { label: '提供方 / 引用', value: `${a.provider || '—'} / ${a.provider_ref || '—'}` },
    { label: '版本', value: a.version || '—' },
    { label: '指纹（脱敏）', value: a.fingerprint || '—' },
    { label: '生效时间 (not_before)', value: a.not_before ? fmtTime(a.not_before) : '—' },
    { label: '证书失效 (not_after)', value: a.not_after ? fmtTime(a.not_after) : '—' },
    { label: '权威到期时间 (expires_at)', value: a.expires_at ? fmtTime(a.expires_at) : '—' },
    { label: '轮换周期 (天)', value: a.rotation_days != null ? `${a.rotation_days} 天` : '—' },
    { label: '状态', value: a.status || '—' },
    { label: '上次轮换', value: a.last_rotated_at ? fmtTime(a.last_rotated_at) : '—' },
    { label: '上次验活', value: a.last_verified_at ? fmtTime(a.last_verified_at) : '—' },
    { label: '来源表引用', value: a.source_table_ref || '—' },
  ]
})

async function loadAssets(): Promise<void> {
  loading.value = true
  unavailable.value = false
  unavailableReason.value = ''
  try {
    const res = await listSecretAssets({
      kind: filterKind.value || undefined,
      environment: filterEnv.value || undefined,
      expiring_within_days: filterWindow.value || undefined,
      page: 1,
      page_size: 100,
    })
    items.value = Array.isArray(res?.items) ? res.items : []
    total.value = typeof res?.total === 'number' ? res.total : items.value.length
  } catch (err) {
    items.value = []
    total.value = 0
    if (err instanceof ApiError && (err.status === 404 || err.status === 501 || err.status === 503)) {
      unavailable.value = true
      unavailableReason.value = `接口暂未就绪（HTTP ${err.status}），未展示任何模拟数据。`
    } else {
      unavailable.value = true
      unavailableReason.value = err instanceof Error ? err.message : '秘钥与证书台账加载失败'
    }
  } finally {
    loading.value = false
  }
}

async function handleVerify(asset: SecretAssetItem): Promise<void> {
  if (!props.canVerify) return
  const key = String(asset.id)
  verifyingId.value = asset.id
  try {
    const res = await verifySecretAsset(asset.id)
    verifyResults.value = { ...verifyResults.value, [key]: res }
  } catch (err) {
    verifyResults.value = {
      ...verifyResults.value,
      [key]: {
        result: 'failed',
        reason: err instanceof Error ? err.message : '验活请求失败',
        checked_at: new Date().toISOString(),
      },
    }
  } finally {
    verifyingId.value = null
  }
}

function openDetail(asset: SecretAssetItem): void {
  selectedAsset.value = asset
}

function closeDetail(): void {
  selectedAsset.value = null
}

onMounted(() => {
  void loadAssets()
})
</script>

<template>
  <section class="bank-section" aria-label="秘钥与证书台账" data-testid="aam-secrets-tab">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">只读安全资产台账 · 仅元数据脱敏展示</p>
        <h1>秘钥与证书台账</h1>
      </div>
      <button type="button" class="bank-btn" data-testid="secrets-refresh-btn" @click="loadAssets">刷新</button>
    </div>

    <div class="bank-alert-box is-note" role="note" data-testid="secrets-readonly-note">
      <span>
        本台账严格只读，永不展示或读取任何明文、密文或私钥材料。
        <template v-if="isAuditorOnly">当前为审计员只读视图，验活操作仅限管理员/安全管理员。</template>
      </span>
    </div>

    <div class="bank-panel secrets-filters">
      <label class="bank-field">
        <span>资产类型</span>
        <select v-model="filterKind" data-testid="secrets-filter-kind" @change="loadAssets">
          <option value="">全部类型</option>
          <option v-for="opt in KIND_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
        </select>
      </label>
      <label class="bank-field">
        <span>环境</span>
        <select v-model="filterEnv" data-testid="secrets-filter-env" @change="loadAssets">
          <option value="">全部环境</option>
          <option value="dev">dev</option>
          <option value="preprod">preprod</option>
          <option value="prod">prod</option>
        </select>
      </label>
      <label class="bank-field">
        <span>到期窗口</span>
        <select v-model="filterWindow" data-testid="secrets-filter-window" @change="loadAssets">
          <option value="">全部</option>
          <option value="1">1 天内 (T-1)</option>
          <option value="7">7 天内 (T-7)</option>
          <option value="30">30 天内 (T-30)</option>
          <option value="90">90 天内</option>
        </select>
      </label>
      <div class="secrets-total bank-muted">共 {{ total }} 项</div>
    </div>

    <div v-if="unavailable" class="bank-panel bank-empty-state" role="status" data-testid="secrets-unavailable">
      <strong>未接入 / 暂不可用</strong>
      <p class="bank-muted">{{ unavailableReason }}</p>
    </div>

    <div v-else class="bank-panel">
      <div v-if="loading" class="bank-muted" data-testid="secrets-loading">正在加载秘钥与证书台账…</div>
      <div v-else-if="items.length === 0" class="bank-muted" data-testid="secrets-empty">
        未登记任何秘钥或证书资产。
      </div>
      <table v-else class="bank-table" aria-label="秘钥与证书资产列表">
        <thead>
          <tr>
            <th>名称</th>
            <th>类型</th>
            <th>环境</th>
            <th>状态</th>
            <th>到期时间 / 徽章</th>
            <th>负责人</th>
            <th>验活结果</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.id" :data-testid="`secret-row-${item.id}`">
            <td>
              <strong>{{ item.name }}</strong>
              <div class="mono bank-muted">{{ item.fingerprint ? item.fingerprint.slice(0, 16) : '—' }}</div>
            </td>
            <td>{{ kindLabel(item.kind) }}</td>
            <td class="mono">{{ item.environment || '—' }}</td>
            <td>
              <span class="bank-badge is-muted">{{ item.status || '—' }}</span>
            </td>
            <td>
              <span
                class="bank-badge"
                :class="getExpiryBadge(item.expires_at).tone"
                :data-testid="`secret-expiry-${item.id}`"
              >
                {{ getExpiryBadge(item.expires_at).label }}
              </span>
              <span class="mono bank-muted expiry-date">{{ item.expires_at ? fmtTime(item.expires_at) : '—' }}</span>
            </td>
            <td>{{ item.owner || '—' }}</td>
            <td :data-testid="`secret-verify-result-${item.id}`">
              <template v-if="verifyResults[String(item.id)]">
                <span class="bank-badge" :class="VERIFY_LABELS[verifyResults[String(item.id)].result].tone">
                  {{ VERIFY_LABELS[verifyResults[String(item.id)].result].label }}
                </span>
                <div class="bank-muted verify-reason">{{ verifyResults[String(item.id)].reason }}</div>
              </template>
              <span v-else class="bank-muted">{{
                item.last_verified_at ? fmtTime(item.last_verified_at) : '未验活'
              }}</span>
            </td>
            <td class="secret-actions">
              <button
                type="button"
                class="bank-link-btn"
                :data-testid="`secret-detail-btn-${item.id}`"
                @click="openDetail(item)"
              >
                详情
              </button>
              <button
                v-if="canVerify"
                type="button"
                class="bank-btn"
                :disabled="verifyingId === item.id"
                :data-testid="`secret-verify-btn-${item.id}`"
                @click="handleVerify(item)"
              >
                {{ verifyingId === item.id ? '验活中…' : '验活' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <aside
      v-if="selectedAsset"
      class="secrets-drawer"
      role="dialog"
      aria-label="秘钥与证书脱敏详情"
      data-testid="secrets-detail-drawer"
    >
      <div class="secrets-drawer-head">
        <h2>{{ selectedAsset.name }}（脱敏元数据）</h2>
        <button type="button" class="bank-btn" data-testid="secrets-drawer-close" @click="closeDetail">关闭</button>
      </div>
      <dl class="secrets-meta-grid">
        <div v-for="row in selectedMetadataRows" :key="row.label" class="secrets-meta-item">
          <dt class="bank-muted">{{ row.label }}</dt>
          <dd class="mono bank-break">{{ row.value }}</dd>
        </div>
      </dl>
    </aside>
  </section>
</template>

<style scoped src="@/components/aam/aamShared.css"></style>
<style scoped>
.secrets-filters {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr)) auto;
  gap: 12px;
  align-items: end;
}

.secrets-total {
  font-size: 13px;
  padding-bottom: 6px;
}

.is-note {
  border-color: #6b7280;
  background: #f9fafb;
}

.bank-empty-state {
  text-align: center;
  padding: 28px 16px;
}

.bank-badge.is-warn {
  background: #fffbeb;
  color: #92400e;
  border: 1px solid #f59e0b;
}

.bank-badge.is-info {
  background: #eff6ff;
  color: #1e40af;
  border: 1px solid #3b82f6;
}

.bank-badge.is-muted {
  background: #f3f4f6;
  color: #374151;
  border: 1px solid #d1d5db;
}

.expiry-date {
  margin-left: 6px;
  font-size: 12px;
}

.verify-reason {
  font-size: 12px;
  margin-top: 2px;
}

.secret-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.secrets-drawer {
  border: 2px solid #111111;
  background: #ffffff;
  padding: 16px;
}

.secrets-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e5e7eb;
  padding-bottom: 10px;
  margin-bottom: 12px;
}

.secrets-drawer-head h2 {
  margin: 0;
  font-size: 16px;
}

.secrets-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 16px;
  margin: 0;
}

.secrets-meta-item dt {
  font-size: 12px;
}

.secrets-meta-item dd {
  margin: 2px 0 0;
  font-size: 13px;
}

@media (max-width: 900px) {
  .secrets-filters,
  .secrets-meta-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
