<script setup lang="ts">
import type { AamSigningKeyItem } from '@/api/aamPortal'
import { fmtTime } from '@/utils/time'

defineProps<{
  keys: AamSigningKeyItem[]
  rbacEnforcementNote: string
  isAdmin: boolean
  rotateConfirmOpen: boolean
}>()

const emit = defineEmits<{
  openRotateConfirm: []
  closeRotateConfirm: []
  confirmRotate: []
}>()
</script>

<template>
  <section class="bank-section" aria-label="密钥与证书管理">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">RS256 签名密钥生命周期</p>
        <h1>密钥与证书管理</h1>
      </div>
      <button
        v-if="isAdmin"
        type="button"
        class="bank-btn bank-btn-danger"
        aria-label="轮换 RS256 签名密钥"
        @click="emit('openRotateConfirm')"
      >
        轮换 RS256 签名密钥
      </button>
    </div>

    <div class="bank-alert-box" role="note" data-testid="aam-rbac-reference-banner">
      {{ rbacEnforcementNote }}
    </div>

    <div v-if="!isAdmin" class="bank-alert-box" role="note" data-testid="aam-readonly-banner">
      当前账号为只读权限，仅管理员可执行 RS256 签名密钥轮换。
    </div>

    <div v-if="rotateConfirmOpen" class="bank-alert-box" role="alertdialog" aria-label="RS256 密钥轮换二次确认">
      <div>
        <strong>二次确认：</strong>轮换密钥将立即签发新的 2048-bit RSA 密钥对并将旧密钥标记为 retired（仍保留在 JWKS
        中用于平滑验签）。确认执行？
      </div>
      <div class="bank-form-actions">
        <button type="button" class="bank-btn bank-btn-danger" @click="emit('confirmRotate')">确认轮换</button>
        <button type="button" class="bank-btn" @click="emit('closeRotateConfirm')">取消</button>
      </div>
    </div>

    <div class="bank-panel">
      <table class="bank-table" aria-label="RS256 签名密钥列表">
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
</template>
