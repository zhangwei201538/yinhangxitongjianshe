<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BankSubsystemShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankSubsystemShell.vue'
import { getSubsystemUrlByClientId } from '@/config/subsystems'
import {
  createAamClient,
  enrollAamMfa,
  fetchAamOverview,
  getAamMfaStatus,
  getAamPolicies,
  issueAamTestToken,
  listAamAudit,
  listAamClients,
  listAamKeys,
  listAamRbac,
  listAamSessions,
  purgeAamDemo,
  resetAamMfa,
  revokeAamSession,
  rotateAamKey,
  saveAamRbac,
  updateAamClient,
  updateAamPolicies,
  verifyAamAuditChain,
  verifyAamMfa,
  type AamAuditItem,
  type AamAuditVerifyResult,
  type AamMfaStatus,
  type AamOidcClientItem,
  type AamOverviewResponse,
  type AamPolicyConfig,
  type AamRbacItem,
  type AamSessionItem,
  type AamSigningKeyItem,
} from '@/api/aamPortal'

const GovernanceView = defineAsyncComponent(() => import('@/views/GovernanceView.vue'))
const UsersView = defineAsyncComponent(() => import('@/views/UsersView.vue'))
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type AamTab = 'overview' | 'apps' | 'access' | 'sso' | 'keys' | 'audit' | 'permissions' | 'users'

const route = useRoute()
const auth = useAuthStore()
const ui = useUiStore()
const isAdmin = computed(() => auth.isAdmin)

function resolveInitialTab(): AamTab {
  if (route.path === '/users') return 'users'
  if (route.path === '/permissions') return 'permissions'
  const q = route.query.tab
  if (
    q === 'overview' ||
    q === 'apps' ||
    q === 'access' ||
    q === 'sso' ||
    q === 'keys' ||
    q === 'audit' ||
    q === 'permissions' ||
    q === 'users'
  ) {
    return q
  }
  return 'overview'
}

const activeTab = ref<AamTab>(resolveInitialTab())
watch(
  () => [route.path, route.query.tab],
  () => {
    activeTab.value = resolveInitialTab()
  },
)
const loading = ref(false)
const selectedClientId = ref<string>('')

const overview = ref<AamOverviewResponse | null>(null)
const clients = ref<AamOidcClientItem[]>([])
const rbacItems = ref<AamRbacItem[]>([])
const rbacEnforcementNote = ref('参考模型，不参与运行时鉴权（运行时使用 users.role：viewer/operator/admin）')
const policy = reactive<AamPolicyConfig>({
  mfa_required: true,
  mfa_methods: ['totp'],
  pkce_s256_required: true,
  session_timeout_minutes: 30,
  idle_lock_minutes: 15,
  max_concurrent_sessions: 3,
  password_rotation_days: 90,
  password_rotation_enforced: false,
})
const mfaStatus = ref<AamMfaStatus | null>(null)
const mfaEnrollData = ref<{ secret: string; otpauth_uri: string } | null>(null)
const mfaCodeInput = ref('')
const mfaResetPassword = ref('')
const auditVerifyResult = ref<AamAuditVerifyResult | null>(null)
const keys = ref<AamSigningKeyItem[]>([])
const sessions = ref<AamSessionItem[]>([])
const audits = ref<AamAuditItem[]>([])
const auditFilter = ref('')

// Client create/edit form
const clientForm = reactive({
  editing: false,
  client_id: '',
  client_name: '',
  app_code: '',
  redirect_uris_text: 'http://localhost:8000/api/v1/auth/aam/callback',
  scopes: 'openid profile email roles',
  require_pkce: true,
  token_ttl_minutes: 30,
  owner: '平台研发部',
})
const issuedSecretBanner = ref('')

// Key rotation double confirmation
const rotateConfirmOpen = ref(false)

// Test token issuance
const testTokenForm = reactive({
  client_id: 'bank-dev-release-hub',
  username: 'chenyu.cs',
  role: 'operator',
  ttl_minutes: 15,
})
const testTokenResult = ref<{ access_token: string; session_id: string; expires_in: number } | null>(null)

const tabs = computed<BankTabItem[]>(() => [
  { id: 'overview', label: '安全总览' },
  { id: 'apps', label: 'OIDC 应用接入', badge: clients.value.length },
  { id: 'access', label: 'RBAC 权限矩阵', badge: rbacItems.value.length },
  { id: 'sso', label: 'MFA 与会话策略' },
  { id: 'keys', label: '密钥与证书' },
  {
    id: 'audit',
    label: '登录审计',
    badge: overview.value?.kpis.blocked_events || 0,
    alert: (overview.value?.kpis.blocked_events || 0) > 0,
  },
  { id: 'permissions', label: '权限审批与授权' },
  ...(isAdmin.value ? [{ id: 'users', label: '用户管理' }] : []),
])

const sidebarItems = computed<BankSidebarItem[]>(() =>
  clients.value.map((c) => ({
    id: c.client_id,
    title: c.client_name,
    code: c.app_code || c.client_id,
    meta: c.owner,
    status: c.status === 'active' ? '已接入' : '停用',
  })),
)

async function loadAll() {
  loading.value = true
  try {
    const [ov, cl, rb, po, ks, ss, au, mfa] = await Promise.all([
      fetchAamOverview(),
      listAamClients(),
      listAamRbac(),
      getAamPolicies(),
      listAamKeys(),
      listAamSessions(),
      listAamAudit(auditFilter.value || undefined),
      typeof getAamMfaStatus === 'function' ? getAamMfaStatus().catch(() => null) : Promise.resolve(null),
    ])
    overview.value = ov
    clients.value = cl.items
    if (!selectedClientId.value && cl.items.length > 0) {
      selectedClientId.value = cl.items[0].client_id
    }
    rbacItems.value = rb.items
    if (rb.enforcement_note) {
      rbacEnforcementNote.value = rb.enforcement_note
    }
    Object.assign(policy, po)
    keys.value = ks.items
    sessions.value = ss.items
    audits.value = au.items
    mfaStatus.value = mfa
  } catch (err) {
    ui.notify((err as Error).message || '加载 AAM 数据失败', 'error')
  } finally {
    loading.value = false
  }
}

function handleSelectSidebar(id: string) {
  selectedClientId.value = id
  const found = clients.value.find((c) => c.client_id === id)
  if (activeTab.value === 'apps') {
    if (found) {
      startEditClient(found)
    }
    return
  }
  const targetUrl = getSubsystemUrlByClientId(id)
  if (targetUrl) {
    window.location.assign(targetUrl)
  }
}

function startNewClient() {
  clientForm.editing = false
  clientForm.client_id = ''
  clientForm.client_name = ''
  clientForm.app_code = ''
  clientForm.redirect_uris_text = 'http://localhost:8000/api/v1/auth/aam/callback'
  clientForm.scopes = 'openid profile email roles'
  clientForm.require_pkce = true
  clientForm.token_ttl_minutes = 30
  clientForm.owner = '平台研发部'
}

function startEditClient(c: AamOidcClientItem) {
  clientForm.editing = true
  clientForm.client_id = c.client_id
  clientForm.client_name = c.client_name
  clientForm.app_code = c.app_code
  clientForm.redirect_uris_text = (c.redirect_uris || []).join('\n')
  clientForm.scopes = c.scopes
  clientForm.require_pkce = c.require_pkce
  clientForm.token_ttl_minutes = c.token_ttl_minutes
  clientForm.owner = c.owner
}

async function submitClientForm() {
  const uris = clientForm.redirect_uris_text
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean)
  try {
    if (clientForm.editing) {
      await updateAamClient(clientForm.client_id, {
        client_name: clientForm.client_name,
        app_code: clientForm.app_code,
        redirect_uris: uris,
        scopes: clientForm.scopes,
        require_pkce: clientForm.require_pkce,
        token_ttl_minutes: clientForm.token_ttl_minutes,
        owner: clientForm.owner,
      })
      ui.notify('OIDC 客户端配置已更新', 'success')
    } else {
      const created = await createAamClient({
        client_id: clientForm.client_id,
        client_name: clientForm.client_name,
        app_code: clientForm.app_code,
        redirect_uris: uris,
        scopes: clientForm.scopes,
        require_pkce: clientForm.require_pkce,
        token_ttl_minutes: clientForm.token_ttl_minutes,
        owner: clientForm.owner,
      })
      if (created.client_secret) {
        issuedSecretBanner.value = `新客户端 ${created.client_id} 密钥（仅展示一次）：${created.client_secret}`
      }
      ui.notify('OIDC 客户端注册成功', 'success')
    }
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '保存 OIDC 客户端失败', 'error')
  }
}

async function rotateClientSecret(clientId: string) {
  try {
    const updated = await updateAamClient(clientId, { rotate_secret: true })
    if (updated.client_secret) {
      issuedSecretBanner.value = `客户端 ${clientId} 新密钥（仅展示一次）：${updated.client_secret}`
    }
    ui.notify('客户端密钥已轮换', 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '密钥轮换失败', 'error')
  }
}

async function handleSaveRbac() {
  try {
    const res = await saveAamRbac(rbacItems.value)
    rbacItems.value = res.items
    ui.notify('RBAC 权限矩阵已保存', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '保存 RBAC 矩阵失败', 'error')
  }
}

async function handleSavePolicies() {
  try {
    const updated = await updateAamPolicies({ ...policy, mfa_methods: ['totp'] })
    Object.assign(policy, updated)
    ui.notify('MFA 与会话策略已保存', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '保存策略失败', 'error')
  }
}

async function handleEnrollMfa() {
  try {
    mfaEnrollData.value = await enrollAamMfa()
    mfaCodeInput.value = ''
    ui.notify('已生成 TOTP 密钥，请在认证器录入后输入 6 位验证码确认', 'info')
  } catch (err) {
    ui.notify((err as Error).message || '发起 MFA 绑定失败', 'error')
  }
}

async function handleVerifyMfa() {
  try {
    await verifyAamMfa(mfaCodeInput.value.trim())
    mfaEnrollData.value = null
    mfaCodeInput.value = ''
    ui.notify('TOTP MFA 绑定已生效', 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || 'MFA 验证码无效', 'error')
  }
}

async function handleResetMfa() {
  try {
    await resetAamMfa({ current_password: mfaResetPassword.value })
    mfaResetPassword.value = ''
    mfaEnrollData.value = null
    ui.notify('MFA 凭据已重置', 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '重置 MFA 失败', 'error')
  }
}

async function handleVerifyAuditChain() {
  try {
    auditVerifyResult.value = await verifyAamAuditChain()
    if (auditVerifyResult.value.ok) {
      ui.notify(`审计链校验通过（共 ${auditVerifyResult.value.checked} 条）`, 'success')
    } else {
      ui.notify(`审计链异常：首个断点 #${auditVerifyResult.value.first_break_id}`, 'error')
    }
  } catch (err) {
    ui.notify((err as Error).message || '校验审计链失败', 'error')
  }
}

async function handlePurgeDemo() {
  try {
    const dry = await purgeAamDemo(false)
    if (dry.sessions_to_delete === 0 && dry.audits_to_delete === 0) {
      ui.notify('当前无演示种子数据需要清理', 'info')
      return
    }
    const res = await purgeAamDemo(true)
    ui.notify(`已清理演示会话 ${res.deleted_sessions} 条、演示审计 ${res.deleted_audits} 条`, 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '清理演示数据失败', 'error')
  }
}

async function handleRotateSigningKey() {
  try {
    const res = await rotateAamKey()
    rotateConfirmOpen.value = false
    ui.notify(`RS256 签名密钥已轮换：${res.kid}`, 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '轮换签名密钥失败', 'error')
  }
}

async function handleRevokeSession(sessionId: string) {
  try {
    await revokeAamSession(sessionId)
    ui.notify(`会话 ${sessionId} 已强制下线`, 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '强制下线失败', 'error')
  }
}

async function handleIssueTestToken() {
  try {
    testTokenResult.value = await issueAamTestToken({ ...testTokenForm })
    ui.notify('测试 RS256 令牌已签发', 'success')
    await loadAll()
  } catch (err) {
    ui.notify((err as Error).message || '签发测试令牌失败', 'error')
  }
}

async function handleAuditFilterChange() {
  const res = await listAamAudit(auditFilter.value || undefined)
  audits.value = res.items
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <BankSubsystemShell
    system-name="AAM 统一身份与认证中心"
    system-code="AAM-CORE-01"
    brand-mark="A"
    :tabs="tabs"
    :active-tab="activeTab"
    sidebar-title="接入子系统"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="selectedClientId"
    @update:active-tab="(id) => (activeTab = id as AamTab)"
    @select-sidebar="handleSelectSidebar"
  >
    <!-- 1. 安全总览 -->
    <section v-if="activeTab === 'overview'" class="bank-section">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">AAM-CORE-01 · 生产身份治理台</p>
          <h1>安全总览与 OIDC 协议端点</h1>
        </div>
        <div class="bank-form-actions">
          <span class="bank-badge" :class="overview?.data_source === 'live' ? 'is-ok' : 'is-red'">
            {{
              overview?.data_source === 'seeded_demo'
                ? '演示数据'
                : overview?.data_source === 'mixed'
                  ? '演示+真实混合'
                  : '真实数据'
            }}
          </span>
          <span class="bank-badge">
            MFA 覆盖：{{ overview?.mfa_enrolled_users ?? 0 }} 已绑定 / {{ overview?.mfa_unenrolled_users ?? 0 }} 未绑定
          </span>
          <button
            v-if="isAdmin && overview?.demo_seeded"
            type="button"
            class="bank-btn bank-btn-danger"
            @click="handlePurgeDemo"
          >
            清理演示数据
          </button>
          <button type="button" class="bank-btn" :disabled="loading" @click="loadAll">刷新状态</button>
        </div>
      </div>

      <div class="bank-kpi-grid">
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">已接入 OIDC 客户端</span>
          <strong class="bank-kpi-value">{{ overview?.kpis.active_clients ?? 0 }}</strong>
        </div>
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">活跃 SSO 会话</span>
          <strong class="bank-kpi-value">{{ overview?.kpis.active_sessions ?? 0 }}</strong>
        </div>
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">拦截/异常认证事件</span>
          <strong class="bank-kpi-value is-red">{{ overview?.kpis.blocked_events ?? 0 }}</strong>
        </div>
        <div class="bank-kpi-card">
          <span class="bank-kpi-label">当前签名密钥 KID</span>
          <strong class="bank-kpi-mono">{{ overview?.kpis.active_kid || '—' }}</strong>
        </div>
      </div>

      <div class="bank-panel">
        <h2>标准 OIDC Discovery 与协议端点</h2>
        <dl class="bank-param-grid">
          <div>
            <dt>Discovery 地址</dt>
            <dd class="mono">/.well-known/openid-configuration</dd>
          </div>
          <div>
            <dt>JWKS 公钥集</dt>
            <dd class="mono">/.well-known/jwks.json</dd>
          </div>
          <div>
            <dt>Authorize 端点 (PKCE S256)</dt>
            <dd class="mono">/oauth/authorize</dd>
          </div>
          <div>
            <dt>Token / UserInfo 端点</dt>
            <dd class="mono">/oauth/token · /oauth/userinfo</dd>
          </div>
        </dl>
      </div>

      <div class="bank-panel">
        <h2>近期认证与治理审计</h2>
        <table class="bank-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>事件类型</th>
              <th>操作人</th>
              <th>客户端</th>
              <th>状态</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in overview?.recent_audits || []" :key="item.id">
              <td class="mono">{{ fmtTime(item.created_at) }}</td>
              <td class="mono">{{ item.event_type }}</td>
              <td>{{ item.actor }}</td>
              <td class="mono">{{ item.client_id || '—' }}</td>
              <td>
                <span class="bank-badge" :class="item.status === 'success' ? 'is-ok' : 'is-red'">
                  {{ item.status }}
                </span>
              </td>
              <td>{{ item.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 2. OIDC 应用接入 -->
    <section v-else-if="activeTab === 'apps'" class="bank-section">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">OIDC / OAuth2 接入治理</p>
          <h1>OIDC 应用客户端管理</h1>
        </div>
        <button v-if="isAdmin" type="button" class="bank-btn bank-btn-primary" @click="startNewClient">
          新建 OIDC 客户端
        </button>
      </div>

      <div class="bank-alert-box" data-testid="aam-rbac-reference-banner">
        {{ rbacEnforcementNote }}
      </div>

      <div v-if="!isAdmin" class="bank-alert-box" data-testid="aam-readonly-banner">
        当前账号为只读权限，仅管理员可执行 AAM 客户端注册、密钥轮换与策略配置变更。
      </div>

      <div v-if="issuedSecretBanner" class="bank-alert-box"><strong>凭据提示：</strong>{{ issuedSecretBanner }}</div>

      <div class="bank-grid-2">
        <div class="bank-panel">
          <h2>已注册客户端列表</h2>
          <table class="bank-table">
            <thead>
              <tr>
                <th>Client ID</th>
                <th>应用名称</th>
                <th>PKCE S256</th>
                <th>TTL(分)</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in clients" :key="c.client_id">
                <td class="mono">{{ c.client_id }}</td>
                <td>{{ c.client_name }}</td>
                <td>{{ c.require_pkce ? '强制' : '可选' }}</td>
                <td>{{ c.token_ttl_minutes }}</td>
                <td class="bank-actions-cell">
                  <template v-if="isAdmin">
                    <button type="button" class="bank-link-btn" @click="startEditClient(c)">编辑</button>
                    <button type="button" class="bank-link-btn is-red" @click="rotateClientSecret(c.client_id)">
                      轮换密钥
                    </button>
                  </template>
                  <span v-else class="bank-muted">只读</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <form v-if="isAdmin" class="bank-panel bank-form" @submit.prevent="submitClientForm">
          <h2>{{ clientForm.editing ? `编辑客户端：${clientForm.client_id}` : '注册新 OIDC 客户端' }}</h2>
          <label class="bank-field">
            <span>Client ID</span>
            <input v-model="clientForm.client_id" :disabled="clientForm.editing" required placeholder="bank-new-app" />
          </label>
          <label class="bank-field">
            <span>应用名称</span>
            <input v-model="clientForm.client_name" required placeholder="例如：核心账务交付台" />
          </label>
          <label class="bank-field">
            <span>归属应用编号 / 责任部门</span>
            <div class="bank-row-2">
              <input v-model="clientForm.app_code" placeholder="CORE-APP" />
              <input v-model="clientForm.owner" placeholder="平台研发部" />
            </div>
          </label>
          <label class="bank-field">
            <span>回调地址白名单（每行一个）</span>
            <textarea v-model="clientForm.redirect_uris_text" rows="3" required />
          </label>
          <div class="bank-row-2">
            <label class="bank-field">
              <span>Scopes</span>
              <input v-model="clientForm.scopes" />
            </label>
            <label class="bank-field">
              <span>令牌有效期（分钟）</span>
              <input v-model.number="clientForm.token_ttl_minutes" type="number" min="5" max="1440" />
            </label>
          </div>
          <label class="bank-checkbox">
            <input v-model="clientForm.require_pkce" type="checkbox" />
            <span>强制要求 PKCE S256 校验</span>
          </label>
          <div class="bank-form-actions">
            <button type="submit" class="bank-btn bank-btn-primary">
              {{ clientForm.editing ? '保存客户端配置' : '创建 OIDC 客户端' }}
            </button>
          </div>
        </form>
      </div>
    </section>

    <!-- 3. RBAC 权限矩阵 -->
    <section v-else-if="activeTab === 'access'" class="bank-section">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">四角色职责分离（SoD）</p>
          <h1>RBAC 权限矩阵配置</h1>
        </div>
        <button v-if="isAdmin" type="button" class="bank-btn bank-btn-primary" @click="handleSaveRbac">
          保存权限矩阵
        </button>
      </div>

      <div class="bank-alert-box" data-testid="aam-rbac-reference-banner">
        {{ rbacEnforcementNote }}
      </div>

      <div v-if="!isAdmin" class="bank-alert-box" data-testid="aam-readonly-banner">
        当前账号为只读权限，仅管理员可修改 RBAC 权限矩阵。
      </div>

      <div class="bank-panel">
        <table class="bank-table">
          <thead>
            <tr>
              <th>角色编码</th>
              <th>角色名称</th>
              <th>权限集（逗号分隔）</th>
              <th>SoD 互斥角色</th>
              <th>职责说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in rbacItems" :key="item.role_code">
              <td class="mono">{{ item.role_code }}</td>
              <td><input v-model="item.role_name" :disabled="!isAdmin" class="bank-inline-input" /></td>
              <td>
                <input
                  :value="item.permissions.join(', ')"
                  :disabled="!isAdmin"
                  class="bank-inline-input mono"
                  @change="
                    item.permissions = ($event.target as HTMLInputElement).value
                      .split(',')
                      .map((s) => s.trim())
                      .filter(Boolean)
                  "
                />
              </td>
              <td>
                <input
                  :value="item.sod_conflicts.join(', ')"
                  :disabled="!isAdmin"
                  class="bank-inline-input mono"
                  @change="
                    item.sod_conflicts = ($event.target as HTMLInputElement).value
                      .split(',')
                      .map((s) => s.trim())
                      .filter(Boolean)
                  "
                />
              </td>
              <td><input v-model="item.description" :disabled="!isAdmin" class="bank-inline-input" /></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 4. MFA 与会话策略 + 测试令牌签发/吊销 -->
    <section v-else-if="activeTab === 'sso'" class="bank-section">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">会话安全与令牌调试台</p>
          <h1>MFA 与会话策略</h1>
        </div>
      </div>

      <div class="bank-alert-box" data-testid="aam-rbac-reference-banner">
        {{ rbacEnforcementNote }}
      </div>

      <div v-if="!isAdmin" class="bank-alert-box" data-testid="aam-readonly-banner">
        当前账号为只读权限，仅管理员可修改安全策略、签发测试令牌或强制下线会话。
      </div>

      <div class="bank-grid-2">
        <form class="bank-panel bank-form" @submit.prevent="handleSavePolicies">
          <h2>全局 MFA 与会话参数</h2>
          <label class="bank-checkbox">
            <input v-model="policy.mfa_required" :disabled="!isAdmin" type="checkbox" />
            <span>强制启用多因素认证（MFA）</span>
          </label>
          <label class="bank-checkbox">
            <input v-model="policy.pkce_s256_required" :disabled="!isAdmin" type="checkbox" />
            <span>全局强制 OIDC PKCE S256</span>
          </label>
          <div class="bank-row-2">
            <label class="bank-field">
              <span>会话超时（分钟）</span>
              <input
                v-model.number="policy.session_timeout_minutes"
                :disabled="!isAdmin"
                type="number"
                min="5"
                max="1440"
              />
            </label>
            <label class="bank-field">
              <span>空闲锁定（分钟）</span>
              <input v-model.number="policy.idle_lock_minutes" :disabled="!isAdmin" type="number" min="1" max="240" />
            </label>
          </div>
          <div class="bank-row-2">
            <label class="bank-field">
              <span>单人最大并发会话</span>
              <input
                v-model.number="policy.max_concurrent_sessions"
                :disabled="!isAdmin"
                type="number"
                min="1"
                max="20"
              />
            </label>
            <label class="bank-field">
              <span>口令轮换周期（天 · {{ policy.password_rotation_enforced ? '已执行' : '未执行' }}）</span>
              <input
                v-model.number="policy.password_rotation_days"
                :disabled="!isAdmin"
                type="number"
                min="15"
                max="365"
              />
            </label>
          </div>
          <p class="bank-muted">
            已绑定 MFA：{{ overview?.mfa_enrolled_users ?? 0 }} 人 · 未绑定：{{ overview?.mfa_unenrolled_users ?? 0 }}
            人（仅支持 TOTP）
          </p>
          <div v-if="isAdmin" class="bank-form-actions">
            <button type="submit" class="bank-btn bank-btn-primary">保存安全策略</button>
          </div>
        </form>

        <div class="bank-panel bank-form" data-testid="aam-mfa-panel">
          <h2>我的 TOTP MFA 绑定与重置</h2>
          <p class="bank-muted">
            当前状态：
            <strong v-if="mfaStatus?.confirmed">已绑定 TOTP</strong>
            <strong v-else>待绑定 MFA（策略开启后未绑定用户令牌 mfa_verified=false）</strong>
          </p>
          <div v-if="!mfaStatus?.confirmed" class="bank-form-actions">
            <button type="button" class="bank-btn bank-btn-primary" @click="handleEnrollMfa">
              {{ mfaEnrollData ? '重新生成密钥' : '生成 TOTP 绑定密钥' }}
            </button>
          </div>
          <div v-if="mfaEnrollData" class="bank-form">
            <label class="bank-field">
              <span>一次性 otpauth URI（请导入认证器）</span>
              <input :value="mfaEnrollData.otpauth_uri" readonly class="mono" />
            </label>
            <div class="bank-row-2">
              <label class="bank-field">
                <span>6 位动态口令</span>
                <input v-model="mfaCodeInput" maxlength="6" placeholder="输入 6 位数字" />
              </label>
              <div class="bank-form-actions" style="align-self: end">
                <button type="button" class="bank-btn bank-btn-primary" @click="handleVerifyMfa">验证并激活</button>
              </div>
            </div>
          </div>
          <div v-if="mfaStatus?.confirmed" class="bank-row-2">
            <label class="bank-field">
              <span>当前登录密码（解除绑定需校验）</span>
              <input v-model="mfaResetPassword" type="password" placeholder="输入当前密码" />
            </label>
            <div class="bank-form-actions" style="align-self: end">
              <button type="button" class="bank-btn bank-btn-danger" @click="handleResetMfa">重置 MFA</button>
            </div>
          </div>
        </div>

        <form v-if="isAdmin" class="bank-panel bank-form" @submit.prevent="handleIssueTestToken">
          <h2>测试令牌签发台（RS256）</h2>
          <label class="bank-field">
            <span>目标客户端</span>
            <select v-model="testTokenForm.client_id">
              <option v-for="c in clients" :key="c.client_id" :value="c.client_id">
                {{ c.client_name }} ({{ c.client_id }})
              </option>
            </select>
          </label>
          <div class="bank-row-2">
            <label class="bank-field">
              <span>模拟行员账号</span>
              <input v-model="testTokenForm.username" required />
            </label>
            <label class="bank-field">
              <span>角色</span>
              <select v-model="testTokenForm.role">
                <option value="dev">dev (研发)</option>
                <option value="qa">qa (质量)</option>
                <option value="ops">ops (运维)</option>
                <option value="admin">admin (管理员)</option>
              </select>
            </label>
          </div>
          <div class="bank-form-actions">
            <button type="submit" class="bank-btn bank-btn-primary">签发测试令牌</button>
            <button
              v-if="testTokenResult"
              type="button"
              class="bank-btn bank-btn-danger"
              @click="handleRevokeSession(testTokenResult.session_id)"
            >
              立即吊销该测试令牌
            </button>
          </div>
          <div v-if="testTokenResult" class="bank-code-box">
            <div><strong>Session ID:</strong> {{ testTokenResult.session_id }}</div>
            <div class="mono bank-break">{{ testTokenResult.access_token }}</div>
          </div>
        </form>
      </div>

      <div class="bank-panel">
        <h2>活跃与已吊销 SSO 会话</h2>
        <table class="bank-table">
          <thead>
            <tr>
              <th>Session ID</th>
              <th>行员</th>
              <th>角色</th>
              <th>接入应用</th>
              <th>来源 IP</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in sessions" :key="s.session_id">
              <td class="mono">{{ s.session_id }}</td>
              <td>{{ s.display_name }} ({{ s.username }})</td>
              <td class="mono">{{ s.role }}</td>
              <td class="mono">{{ s.client_id }}</td>
              <td class="mono">{{ s.ip_address }}</td>
              <td>
                <span class="bank-badge" :class="s.status === 'active' ? 'is-ok' : 'is-red'">
                  {{ s.status === 'active' ? '活跃' : '已下线' }}
                </span>
              </td>
              <td>
                <button
                  v-if="isAdmin && s.status === 'active'"
                  type="button"
                  class="bank-link-btn is-red"
                  @click="handleRevokeSession(s.session_id)"
                >
                  强制下线
                </button>
                <span v-else class="bank-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 5. 密钥与证书 -->
    <section v-else-if="activeTab === 'keys'" class="bank-section">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">RS256 签名密钥生命周期</p>
          <h1>密钥与证书管理</h1>
        </div>
        <button v-if="isAdmin" type="button" class="bank-btn bank-btn-danger" @click="rotateConfirmOpen = true">
          轮换 RS256 签名密钥
        </button>
      </div>

      <div class="bank-alert-box" data-testid="aam-rbac-reference-banner">
        {{ rbacEnforcementNote }}
      </div>

      <div v-if="!isAdmin" class="bank-alert-box" data-testid="aam-readonly-banner">
        当前账号为只读权限，仅管理员可执行 RS256 签名密钥轮换。
      </div>

      <div v-if="rotateConfirmOpen" class="bank-alert-box">
        <div>
          <strong>二次确认：</strong>轮换密钥将立即签发新的 2048-bit RSA 密钥对并将旧密钥标记为 retired（仍保留在 JWKS
          中用于平滑验签）。确认执行？
        </div>
        <div class="bank-form-actions">
          <button type="button" class="bank-btn bank-btn-danger" @click="handleRotateSigningKey">确认轮换</button>
          <button type="button" class="bank-btn" @click="rotateConfirmOpen = false">取消</button>
        </div>
      </div>

      <div class="bank-panel">
        <table class="bank-table">
          <thead>
            <tr>
              <th>Key ID (kid)</th>
              <th>算法</th>
              <th>SHA-256 指纹</th>
              <th>状态</th>
              <th>创建时间</th>
              <th>到期时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="k in keys" :key="k.kid">
              <td class="mono">{{ k.kid }}</td>
              <td class="mono">{{ k.algorithm }}</td>
              <td class="mono">{{ k.fingerprint_sha256.slice(0, 24) }}…</td>
              <td>
                <span class="bank-badge" :class="k.status === 'active' ? 'is-ok' : 'is-muted'">
                  {{ k.status }}
                </span>
              </td>
              <td class="mono">{{ fmtTime(k.created_at) }}</td>
              <td class="mono">{{ fmtTime(k.expires_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 6. 登录审计 -->
    <section v-else-if="activeTab === 'audit'" class="bank-section">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">不可篡改哈希链审计日志</p>
          <h1>登录与身份治理审计</h1>
        </div>
        <div class="bank-form-actions">
          <button v-if="isAdmin" type="button" class="bank-btn" @click="handleVerifyAuditChain">校验审计链</button>
          <span v-if="auditVerifyResult" class="bank-badge" :class="auditVerifyResult.ok ? 'is-ok' : 'is-red'">
            {{
              auditVerifyResult.ok
                ? `链完整 (${auditVerifyResult.checked} 条)`
                : `断点 #${auditVerifyResult.first_break_id}`
            }}
          </span>
          <select v-model="auditFilter" class="bank-select" @change="handleAuditFilterChange">
            <option value="">全部状态</option>
            <option value="success">成功 (success)</option>
            <option value="blocked">拦截 (blocked)</option>
            <option value="failed">失败 (failed)</option>
          </select>
        </div>
      </div>

      <div class="bank-panel">
        <table class="bank-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>时间</th>
              <th>事件</th>
              <th>操作人</th>
              <th>客户端</th>
              <th>状态</th>
              <th>摘要哈希</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in audits" :key="a.id">
              <td class="mono">#{{ a.id }}</td>
              <td class="mono">{{ fmtTime(a.created_at) }}</td>
              <td class="mono">{{ a.event_type }}</td>
              <td>{{ a.actor }}</td>
              <td class="mono">{{ a.client_id || '—' }}</td>
              <td>
                <span class="bank-badge" :class="a.status === 'success' ? 'is-ok' : 'is-red'">
                  {{ a.status }}
                </span>
              </td>
              <td class="mono">{{ (a.entry_hash || '').slice(0, 14) }}…</td>
              <td>{{ a.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <!-- 7. 权限申请审批与我的授权 -->
    <section v-else-if="activeTab === 'permissions'" class="bank-section">
      <GovernanceView :allowed-tabs="['permissions', 'my-grants']" />
    </section>

    <!-- 8. 行员用户管理 -->
    <section v-else-if="activeTab === 'users'" class="bank-section">
      <UsersView />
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
  font-size: 24px;
  font-weight: 800;
  color: #111111;
}

.bank-kpi-value.is-red {
  color: #dc4446;
}

.bank-kpi-mono {
  font-family: 'Cascadia Code', Consolas, monospace;
  font-size: 13px;
  color: #111111;
  word-break: break-all;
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
  vertical-align: middle;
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
  color: #111111;
}

.bank-field input,
.bank-field select,
.bank-field textarea,
.bank-select,
.bank-inline-input {
  border: 1px solid #9ca3af;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 13px;
  color: #111111;
  background: #ffffff;
  width: 100%;
}

.bank-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.bank-checkbox {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
}

.bank-form-actions {
  display: flex;
  gap: 8px;
  margin-top: 4px;
}

.bank-btn {
  border: 1px solid #111111;
  background: #ffffff;
  color: #111111;
  border-radius: 4px;
  padding: 6px 12px;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.bank-btn-primary {
  background: #111111;
  color: #ffffff;
}

.bank-btn-danger {
  background: #dc4446;
  color: #111111;
}

.bank-link-btn {
  background: none;
  border: none;
  color: #111111;
  font-weight: 700;
  text-decoration: underline;
  cursor: pointer;
  padding: 0 4px;
}

.bank-link-btn.is-red {
  color: #b91c1c;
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

.bank-badge.is-muted {
  background: #f3f4f6;
  color: #4b5563;
  border: 1px solid #d1d5db;
}

.bank-alert-box {
  border: 1px solid #dc4446;
  background: #fef2f2;
  color: #111111;
  padding: 10px 14px;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

.bank-code-box {
  background: #f9fafb;
  border: 1px solid #d1d5db;
  padding: 8px 10px;
  border-radius: 4px;
  font-size: 12px;
}

.bank-break {
  word-break: break-all;
}

.mono {
  font-family: 'Cascadia Code', Consolas, monospace;
}

.bank-muted {
  color: #6b7280;
}
</style>
