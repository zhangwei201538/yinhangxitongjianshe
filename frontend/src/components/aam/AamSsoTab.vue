<script setup lang="ts">
import type {
  AamMfaStatus,
  AamOidcClientItem,
  AamOverviewResponse,
  AamPolicyConfig,
  AamSessionItem,
} from '@/api/aamPortal'

defineProps<{
  overview: AamOverviewResponse | null
  mfaStatus: AamMfaStatus | null
  mfaEnrollData: { secret: string; otpauth_uri: string } | null
  clients: AamOidcClientItem[]
  sessions: AamSessionItem[]
  sessionsRestricted?: boolean
  rbacEnforcementNote: string
  isAdmin: boolean
  testTokenResult: { access_token: string; id: number; session_ref: string; expires_in: number } | null
}>()

const policy = defineModel<AamPolicyConfig>('policy', { required: true })
const testTokenForm = defineModel<{ client_id: string; username: string; role: string; ttl_minutes: number }>(
  'testTokenForm',
  { required: true },
)

const mfaCodeInput = defineModel<string>('mfaCodeInput', { required: true })
const mfaResetPassword = defineModel<string>('mfaResetPassword', { required: true })
const mfaRotateOtp = defineModel<string>('mfaRotateOtp', { default: '' })

const emit = defineEmits<{
  savePolicies: []
  openMfaWizard: []
  enrollMfa: []
  verifyMfa: []
  resetMfa: []
  issueTestToken: []
  revokeSession: [sessionPk: number]
}>()
</script>

<template>
  <section class="bank-section">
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
      <form class="bank-panel bank-form" @submit.prevent="emit('savePolicies')">
        <h2>全局 MFA 与会话参数</h2>
        <label class="bank-checkbox">
          <input v-model="policy.mfa_required" :disabled="!isAdmin" type="checkbox" />
          <span>强制启用多因素认证（MFA）</span>
        </label>
        <label class="bank-checkbox">
          <input v-model="policy.pkce_s256_required" :disabled="!isAdmin" type="checkbox" />
          <span>全局强制 OIDC PKCE S256</span>
        </label>
        <label class="bank-checkbox">
          <input v-model="policy.mfa_enforce_dual_control" :disabled="!isAdmin" type="checkbox" />
          <span>双人复核审批强制校验 TOTP MFA（未绑定拒绝审批）</span>
        </label>
        <label class="bank-checkbox">
          <input v-model="policy.mfa_enforce_high_risk_login" :disabled="!isAdmin" type="checkbox" />
          <span>高危角色登录强制校验 TOTP MFA（管理员/三权角色）</span>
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
        <p class="bank-muted" data-testid="aam-password-policy-status">
          口令合规执行状态：
          <strong>{{ policy.password_rotation_enforced ? '已强制执行' : '仅配置阈值（尚未强制执行）' }}</strong>
          <template v-if="policy.password_rotation_enforced">
            — 已启用口令到期强制修改（每 {{ policy.password_rotation_days }} 天）及历史口令禁复用校验。
          </template>
          <template v-else> — 当前仅保存周期阈值，尚未启用自动到期拦截。 </template>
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
          <button type="button" class="bank-btn bank-btn-primary" @click="emit('openMfaWizard')">
            打开 MFA 绑定向导
          </button>
          <button type="button" class="bank-btn" @click="emit('enrollMfa')">
            {{ mfaEnrollData ? '重新生成密钥' : '快捷生成密钥' }}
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
            <div class="bank-form-actions bank-align-end">
              <button type="button" class="bank-btn bank-btn-primary" @click="emit('verifyMfa')">验证并激活</button>
            </div>
          </div>
        </div>
        <div v-if="mfaStatus?.confirmed" class="bank-form">
          <div class="bank-row-2">
            <label class="bank-field">
              <span>当前登录密码（轮换或解除绑定需校验）</span>
              <input v-model="mfaResetPassword" type="password" placeholder="输入当前密码" />
            </label>
            <label class="bank-field">
              <span>现有 6 位动态口令（轮换 MFA 必填）</span>
              <input v-model="mfaRotateOtp" maxlength="6" placeholder="输入现有 6 位数字" />
            </label>
          </div>
          <div class="bank-form-actions">
            <button type="button" class="bank-btn" @click="emit('enrollMfa')">发起 MFA 安全轮换</button>
            <button type="button" class="bank-btn bank-btn-danger" @click="emit('resetMfa')">重置 MFA</button>
          </div>
        </div>
      </div>

      <form v-if="isAdmin" class="bank-panel bank-form" @submit.prevent="emit('issueTestToken')">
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
            @click="emit('revokeSession', testTokenResult.id)"
          >
            立即吊销该测试令牌
          </button>
        </div>
        <div v-if="testTokenResult" class="bank-code-box">
          <div><strong>会话编号:</strong> {{ testTokenResult.session_ref }}</div>
          <div class="mono bank-break">{{ testTokenResult.access_token }}</div>
        </div>
      </form>
    </div>

    <div class="bank-panel">
      <h2>活跃与已吊销 SSO 会话</h2>
      <p v-if="sessionsRestricted" class="bank-muted" data-testid="aam-sessions-restricted">
        仅安全审计与管理员角色可查看全量会话记录。
      </p>
      <table v-else class="bank-table">
        <thead>
          <tr>
            <th>会话编号</th>
            <th>行员</th>
            <th>角色</th>
            <th>接入应用</th>
            <th>来源 IP</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in sessions" :key="s.id">
            <td class="mono">{{ s.session_ref }}</td>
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
                @click="emit('revokeSession', s.id)"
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
</template>

<style scoped src="./aamShared.css"></style>
