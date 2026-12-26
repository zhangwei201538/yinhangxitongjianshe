<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BankSubsystemShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankSubsystemShell.vue'
import AamAccessTab from '@/components/aam/AamAccessTab.vue'
import AamAuditTab from '@/components/aam/AamAuditTab.vue'
import AamDelegationsTab from '@/components/aam/AamDelegationsTab.vue'
import AamKeysTab from '@/components/aam/AamKeysTab.vue'
import AamMfaWizardModal from '@/components/aam/AamMfaWizardModal.vue'
import AamOverviewTab from '@/components/aam/AamOverviewTab.vue'
import AamTriadRolesTab from '@/components/aam/AamTriadRolesTab.vue'
import { useAamPortal } from '@/composables/useAamPortal'
import { getSubsystemUrlByClientId } from '@/config/subsystems'
import { useAuthStore } from '@/stores/auth'

const AamAppsTab = defineAsyncComponent(() => import('@/components/aam/AamAppsTab.vue'))
const AamIgaTab = defineAsyncComponent(() => import('@/components/aam/AamIgaTab.vue'))
const AamSecretsTab = defineAsyncComponent(() => import('@/components/aam/AamSecretsTab.vue'))
const AamSsoTab = defineAsyncComponent(() => import('@/components/aam/AamSsoTab.vue'))
const GovernanceView = defineAsyncComponent(() => import('@/views/GovernanceView.vue'))
const UsersView = defineAsyncComponent(() => import('@/views/UsersView.vue'))

type AamTab =
  | 'overview'
  | 'apps'
  | 'access'
  | 'triad'
  | 'iga'
  | 'sso'
  | 'delegations'
  | 'keys'
  | 'secrets'
  | 'audit'
  | 'permissions'
  | 'users'

const VALID_TABS = new Set<AamTab>([
  'overview',
  'apps',
  'access',
  'triad',
  'iga',
  'sso',
  'delegations',
  'keys',
  'secrets',
  'audit',
  'permissions',
  'users',
])

const route = useRoute()
const auth = useAuthStore()
const isAdmin = computed(() => auth.isAdmin)
const canViewSecrets = computed(() => auth.canViewSecrets)
const canVerifySecrets = computed(() => auth.canVerifySecrets)
const portal = useAamPortal()

function resolveInitialTab(): AamTab {
  if (route.path === '/users') return 'users'
  if (route.path === '/permissions') return 'permissions'
  const q = route.query.tab
  if (typeof q === 'string' && VALID_TABS.has(q as AamTab)) {
    if (q === 'secrets' && !canViewSecrets.value) return 'overview'
    return q as AamTab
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

const tabs = computed<BankTabItem[]>(() => [
  { id: 'overview', label: '安全总览' },
  { id: 'apps', label: 'OIDC 应用接入', badge: portal.clients.value.length },
  { id: 'access', label: 'RBAC 权限矩阵', badge: portal.rbacItems.value.length },
  { id: 'triad', label: '三权分立角色' },
  { id: 'iga', label: 'IGA 与机器身份' },
  { id: 'sso', label: 'MFA 与会话策略' },
  { id: 'delegations', label: '审批代理设置' },
  { id: 'keys', label: '密钥与证书' },
  ...(canViewSecrets.value ? [{ id: 'secrets', label: '秘钥与证书台账' }] : []),
  {
    id: 'audit',
    label: '登录审计',
    badge: portal.overview.value?.kpis.blocked_events || 0,
    alert: (portal.overview.value?.kpis.blocked_events || 0) > 0,
  },
  { id: 'permissions', label: '权限审批与授权' },
  ...(isAdmin.value ? [{ id: 'users', label: '用户管理' }] : []),
])

const sidebarItems = computed<BankSidebarItem[]>(() =>
  portal.clients.value.map((c) => ({
    id: c.client_id,
    title: c.client_name,
    code: c.app_code || c.client_id,
    meta: c.owner,
    status: c.status === 'active' ? '已接入' : '停用',
  })),
)

function handleSelectSidebar(id: string): void {
  portal.selectedClientId.value = id
  const found = portal.clients.value.find((c) => c.client_id === id)
  if (activeTab.value === 'apps') {
    if (found) portal.startEditClient(found)
    return
  }
  const targetUrl = getSubsystemUrlByClientId(id)
  if (targetUrl) window.location.assign(targetUrl)
}

onMounted(() => {
  void portal.loadAll()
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
    :active-sidebar-id="portal.selectedClientId.value"
    @update:active-tab="(id) => (activeTab = id as AamTab)"
    @select-sidebar="handleSelectSidebar"
  >
    <div
      v-if="isAdmin && portal.mfaStatus.value !== null && !portal.mfaStatus.value.confirmed && activeTab !== 'sso'"
      class="bank-panel bank-alert-banner is-flex"
      role="alert"
      data-testid="aam-admin-mfa-banner"
    >
      <div>
        <strong>安全提示：高权管理员账号尚未绑定 TOTP MFA</strong>
        <p class="bank-muted bank-alert-desc">
          当前账号（{{
            auth.user?.username || 'admin'
          }}）具有管理员权限，建议立即完成双因素认证绑定，以满足银行级高权操作合规要求。
        </p>
      </div>
      <button type="button" class="bank-btn bank-btn-primary" @click="portal.mfaWizardOpen.value = true">
        立即绑定 MFA
      </button>
    </div>

    <AamOverviewTab
      v-if="activeTab === 'overview'"
      :overview="portal.overview.value"
      :is-admin="isAdmin"
      :loading="portal.loading.value"
      @refresh="portal.loadAll"
      @purge-demo="portal.handlePurgeDemo"
    />
    <AamAppsTab
      v-else-if="activeTab === 'apps'"
      v-model:client-form="portal.clientForm"
      :clients="portal.clients.value"
      :rbac-enforcement-note="portal.rbacEnforcementNote.value"
      :issued-secret-banner="portal.issuedSecretBanner.value"
      :is-admin="isAdmin"
      @start-new="portal.startNewClient"
      @start-edit="portal.startEditClient"
      @rotate-secret="portal.rotateClientSecret"
      @submit-form="portal.submitClientForm"
    />
    <AamAccessTab
      v-else-if="activeTab === 'access'"
      :rbac-items="portal.rbacItems.value"
      :rbac-enforcement-note="portal.rbacEnforcementNote.value"
      :is-admin="isAdmin"
      @save="portal.handleSaveRbac"
    />
    <AamTriadRolesTab v-else-if="activeTab === 'triad'" :is-admin="isAdmin" />
    <AamIgaTab v-else-if="activeTab === 'iga'" :is-admin="isAdmin" />
    <AamSsoTab
      v-else-if="activeTab === 'sso'"
      v-model:mfa-code-input="portal.mfaCodeInput.value"
      v-model:mfa-reset-password="portal.mfaResetPassword.value"
      v-model:mfa-rotate-otp="portal.mfaRotateOtp.value"
      v-model:policy="portal.policy"
      v-model:test-token-form="portal.testTokenForm"
      :overview="portal.overview.value"
      :mfa-status="portal.mfaStatus.value"
      :mfa-enroll-data="portal.mfaEnrollData.value"
      :clients="portal.clients.value"
      :sessions="portal.sessions.value"
      :sessions-restricted="portal.sessionsRestricted.value"
      :rbac-enforcement-note="portal.rbacEnforcementNote.value"
      :is-admin="isAdmin"
      :test-token-result="portal.testTokenResult.value"
      @save-policies="portal.handleSavePolicies"
      @open-mfa-wizard="portal.mfaWizardOpen.value = true"
      @enroll-mfa="portal.handleEnrollMfa"
      @verify-mfa="portal.handleVerifyMfa"
      @reset-mfa="portal.handleResetMfa"
      @issue-test-token="portal.handleIssueTestToken"
      @revoke-session="portal.handleRevokeSession"
    />
    <AamDelegationsTab v-else-if="activeTab === 'delegations'" :is-admin="isAdmin" />
    <AamKeysTab
      v-else-if="activeTab === 'keys'"
      :keys="portal.keys.value"
      :rbac-enforcement-note="portal.rbacEnforcementNote.value"
      :is-admin="isAdmin"
      :rotate-confirm-open="portal.rotateConfirmOpen.value"
      @open-rotate-confirm="portal.rotateConfirmOpen.value = true"
      @close-rotate-confirm="portal.rotateConfirmOpen.value = false"
      @confirm-rotate="portal.handleRotateSigningKey"
    />
    <AamSecretsTab
      v-else-if="activeTab === 'secrets' && canViewSecrets"
      :can-verify="canVerifySecrets"
      :is-auditor-only="auth.isAuditor && !canVerifySecrets"
    />
    <AamAuditTab
      v-else-if="activeTab === 'audit'"
      v-model:audit-filter="portal.auditFilter.value"
      :audits="portal.audits.value"
      :audit-verify-result="portal.auditVerifyResult.value"
      :is-admin="isAdmin"
      @verify-audit-chain="portal.handleVerifyAuditChain"
      @filter-change="portal.handleAuditFilterChange"
    />
    <section v-else-if="activeTab === 'permissions'" class="bank-section">
      <GovernanceView :allowed-tabs="['permissions', 'my-grants']" />
    </section>
    <section v-else-if="activeTab === 'users'" class="bank-section">
      <UsersView />
    </section>

    <AamMfaWizardModal
      :open="portal.mfaWizardOpen.value"
      @close="portal.mfaWizardOpen.value = false"
      @enrolled="portal.loadAll"
    />
  </BankSubsystemShell>
</template>

<style scoped src="@/components/aam/aamShared.css"></style>
