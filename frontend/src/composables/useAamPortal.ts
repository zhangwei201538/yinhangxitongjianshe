import { reactive, ref } from 'vue'
import {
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
import { useAamClients } from '@/composables/useAamClients'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

export function useAamPortal() {
  const ui = useUiStore()
  const auth = useAuthStore()
  const loading = ref(false)
  const selectedClientId = ref('')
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
    mfa_enforce_dual_control: false,
    mfa_enforce_high_risk_login: false,
  })
  const mfaStatus = ref<AamMfaStatus | null>(null)
  const mfaWizardOpen = ref(false)
  const mfaEnrollData = ref<{ secret: string; otpauth_uri: string; rotation_pending?: boolean } | null>(null)
  const mfaCodeInput = ref('')
  const mfaResetPassword = ref('')
  const mfaRotateOtp = ref('')
  const auditVerifyResult = ref<AamAuditVerifyResult | null>(null)
  const keys = ref<AamSigningKeyItem[]>([])
  const sessions = ref<AamSessionItem[]>([])
  const sessionsRestricted = ref(false)
  const audits = ref<AamAuditItem[]>([])
  const auditFilter = ref('')
  const rotateConfirmOpen = ref(false)
  const testTokenForm = reactive({
    client_id: 'bank-dev-release-hub',
    username: 'chenyu.cs',
    role: 'operator',
    ttl_minutes: 15,
  })
  const testTokenResult = ref<{ access_token: string; id: number; session_ref: string; expires_in: number } | null>(
    null,
  )

  async function loadAll(): Promise<void> {
    loading.value = true
    sessionsRestricted.value = false
    const canInspectSessions = !auth.user || auth.isAdmin || auth.isAuditor || auth.isSecAdmin
    try {
      const [ov, cl, rb, po, ks, ss, au, mfa] = await Promise.all([
        fetchAamOverview(),
        listAamClients(),
        listAamRbac(),
        getAamPolicies(),
        listAamKeys(),
        canInspectSessions
          ? listAamSessions().catch(() => {
              sessionsRestricted.value = true
              return { items: [] }
            })
          : Promise.resolve().then(() => {
              sessionsRestricted.value = true
              return { items: [] }
            }),
        listAamAudit(auditFilter.value || undefined),
        typeof getAamMfaStatus === 'function' ? getAamMfaStatus().catch(() => null) : Promise.resolve(null),
      ])
      overview.value = ov
      clients.value = cl.items
      if (!selectedClientId.value && cl.items.length > 0) selectedClientId.value = cl.items[0].client_id
      rbacItems.value = rb.items
      if (rb.enforcement_note) rbacEnforcementNote.value = rb.enforcement_note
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

  const clientCtrl = useAamClients(loadAll)

  async function handleSaveRbac(): Promise<void> {
    try {
      rbacItems.value = (await saveAamRbac(rbacItems.value)).items
      ui.notify('RBAC 权限矩阵已保存', 'success')
    } catch (err) {
      ui.notify((err as Error).message || '保存 RBAC 矩阵失败', 'error')
    }
  }

  async function handleSavePolicies(): Promise<void> {
    try {
      Object.assign(policy, await updateAamPolicies({ ...policy, mfa_methods: ['totp'] }))
      ui.notify('MFA 与会话策略已保存', 'success')
    } catch (err) {
      ui.notify((err as Error).message || '保存策略失败', 'error')
    }
  }

  async function handleEnrollMfa(): Promise<void> {
    try {
      const payload = mfaStatus.value?.confirmed
        ? { current_password: mfaResetPassword.value, current_otp: mfaRotateOtp.value.trim() }
        : undefined
      mfaEnrollData.value = await enrollAamMfa(payload)
      mfaCodeInput.value = ''
      ui.notify(
        mfaEnrollData.value.rotation_pending
          ? '已生成待轮换新 TOTP 密钥（旧因子在新验证码通过前保持有效）'
          : '已生成 TOTP 密钥，请在认证器录入后输入 6 位验证码确认',
        'info',
      )
    } catch (err) {
      ui.notify((err as Error).message || '发起 MFA 绑定/轮换失败', 'error')
    }
  }

  async function handleVerifyMfa(): Promise<void> {
    try {
      const res = await verifyAamMfa(mfaCodeInput.value.trim())
      mfaEnrollData.value = null
      mfaCodeInput.value = ''
      mfaResetPassword.value = ''
      mfaRotateOtp.value = ''
      ui.notify(res.rotated ? 'TOTP MFA 轮换已生效，既有会话已吊销，请重新登录' : 'TOTP MFA 绑定已生效', 'success')
      if (!res.rotated) {
        await loadAll()
      }
    } catch (err) {
      ui.notify((err as Error).message || 'MFA 验证码无效', 'error')
    }
  }

  async function handleResetMfa(): Promise<void> {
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

  async function handleVerifyAuditChain(): Promise<void> {
    try {
      auditVerifyResult.value = await verifyAamAuditChain()
      ui.notify(
        auditVerifyResult.value.ok
          ? `审计链校验通过（共 ${auditVerifyResult.value.checked} 条）`
          : `审计链异常：首个断点 #${auditVerifyResult.value.first_break_id}`,
        auditVerifyResult.value.ok ? 'success' : 'error',
      )
    } catch (err) {
      ui.notify((err as Error).message || '校验审计链失败', 'error')
    }
  }

  async function handlePurgeDemo(): Promise<void> {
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

  async function handleRotateSigningKey(): Promise<void> {
    try {
      const res = await rotateAamKey()
      rotateConfirmOpen.value = false
      ui.notify(`RS256 签名密钥已轮换：${res.kid}`, 'success')
      await loadAll()
    } catch (err) {
      ui.notify((err as Error).message || '轮换签名密钥失败', 'error')
    }
  }

  async function handleRevokeSession(sessionPk: number): Promise<void> {
    try {
      const res = await revokeAamSession(sessionPk)
      ui.notify(`会话 ${res.session_ref || `SESS-${sessionPk}`} 已强制下线`, 'success')
      await loadAll()
    } catch (err) {
      ui.notify((err as Error).message || '强制下线失败', 'error')
    }
  }

  async function handleIssueTestToken(): Promise<void> {
    try {
      testTokenResult.value = await issueAamTestToken({ ...testTokenForm })
      ui.notify('测试 RS256 令牌已签发', 'success')
      await loadAll()
    } catch (err) {
      ui.notify((err as Error).message || '签发测试令牌失败', 'error')
    }
  }

  async function handleAuditFilterChange(): Promise<void> {
    audits.value = (await listAamAudit(auditFilter.value || undefined)).items
  }

  return {
    loading,
    selectedClientId,
    overview,
    clients,
    rbacItems,
    rbacEnforcementNote,
    policy,
    mfaStatus,
    mfaWizardOpen,
    mfaEnrollData,
    mfaCodeInput,
    mfaResetPassword,
    mfaRotateOtp,
    auditVerifyResult,
    keys,
    sessions,
    sessionsRestricted,
    audits,
    auditFilter,
    rotateConfirmOpen,
    testTokenForm,
    testTokenResult,
    loadAll,
    ...clientCtrl,
    handleSaveRbac,
    handleSavePolicies,
    handleEnrollMfa,
    handleVerifyMfa,
    handleResetMfa,
    handleVerifyAuditChain,
    handlePurgeDemo,
    handleRotateSigningKey,
    handleRevokeSession,
    handleIssueTestToken,
    handleAuditFilterChange,
  }
}
