<script setup lang="ts">
import type { AamOidcClientItem } from '@/api/aamPortal'

export interface AamClientFormState {
  editing: boolean
  client_id: string
  client_name: string
  app_code: string
  redirect_uris_text: string
  scopes: string
  require_pkce: boolean
  token_ttl_minutes: number
  owner: string
}

defineProps<{
  clients: AamOidcClientItem[]
  rbacEnforcementNote: string
  issuedSecretBanner: string
  isAdmin: boolean
}>()

const clientForm = defineModel<AamClientFormState>('clientForm', { required: true })

const emit = defineEmits<{
  startNew: []
  startEdit: [client: AamOidcClientItem]
  rotateSecret: [clientId: string]
  submitForm: []
}>()
</script>

<template>
  <section class="bank-section">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">OIDC / OAuth2 接入治理</p>
        <h1>OIDC 应用客户端管理</h1>
      </div>
      <button v-if="isAdmin" type="button" class="bank-btn bank-btn-primary" @click="emit('startNew')">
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
                  <button type="button" class="bank-link-btn" @click="emit('startEdit', c)">编辑</button>
                  <button type="button" class="bank-link-btn is-red" @click="emit('rotateSecret', c.client_id)">
                    轮换密钥
                  </button>
                </template>
                <span v-else class="bank-muted">只读</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <form v-if="isAdmin" class="bank-panel bank-form" @submit.prevent="emit('submitForm')">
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
</template>

<style scoped src="./aamShared.css"></style>
