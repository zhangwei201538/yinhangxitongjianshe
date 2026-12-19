<script setup lang="ts">
import type { NetworkPolicy } from '@/api/infraOps'

defineProps<{
  filteredPolicies: NetworkPolicy[]
  kindFilter: string
  canWrite: boolean
  isAdmin: boolean
  loading: boolean
}>()

const emit = defineEmits<{
  'update:kindFilter': [value: string]
  toggle: [policy: NetworkPolicy]
  edit: [policy: NetworkPolicy]
  remove: [policy: NetworkPolicy]
}>()
</script>

<template>
  <section class="bank-card" aria-label="网络与网关策略清单">
    <div class="bank-card-head">
      <h2>网络与网关策略清单</h2>
      <span class="bank-card-meta">生效策略按优先级升序匹配 · 共 {{ filteredPolicies.length }} 条</span>
    </div>
    <div class="bank-toolbar">
      <select
        :value="kindFilter"
        class="bank-select"
        aria-label="策略类型筛选"
        @change="emit('update:kindFilter', ($event.target as HTMLSelectElement).value)"
      >
        <option value="">全部策略类型</option>
        <option value="network">网络访问控制（network）</option>
        <option value="gateway">网关路由策略（gateway）</option>
      </select>
      <span class="bank-field-note">停用策略立即从生效集合移除；删除操作仅 admin 可执行。</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table" aria-label="网络与网关策略表格">
        <thead>
          <tr>
            <th>策略名称</th>
            <th>类型</th>
            <th>源地址</th>
            <th>目标 / 上游</th>
            <th>端口 / 协议</th>
            <th>动作</th>
            <th>优先级</th>
            <th>TLS / 证书</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="policy in filteredPolicies" :key="policy.id">
            <td>
              <span class="bank-cell-main">{{ policy.name }}</span>
              <span class="bank-cell-sub">{{ policy.description || '—' }}</span>
            </td>
            <td>
              <span class="bank-badge" :class="policy.kind === 'gateway' ? 'is-info' : 'is-neutral'">
                {{ policy.kind === 'gateway' ? '网关路由' : '网络策略' }}
              </span>
            </td>
            <td class="bank-mono">{{ policy.source || '0.0.0.0/0' }}</td>
            <td class="bank-mono">{{ policy.destination }}</td>
            <td class="bank-mono">{{ policy.port ?? '*' }} / {{ policy.protocol }}</td>
            <td>
              <span class="bank-badge" :class="policy.action === 'allow' ? 'is-ok' : 'is-bad'">
                {{ policy.action === 'allow' ? '允许' : '拒绝' }}
              </span>
            </td>
            <td class="bank-mono">{{ policy.priority }}</td>
            <td>{{ policy.tls_mode || '—' }}</td>
            <td>
              <button
                v-if="canWrite"
                type="button"
                class="bank-badge bank-cursor-pointer"
                :class="policy.enabled ? 'is-ok' : 'is-neutral'"
                :aria-label="`${policy.enabled ? '停用' : '启用'}策略 ${policy.name}`"
                @click="emit('toggle', policy)"
              >
                <i class="bank-dot"></i>{{ policy.enabled ? '已启用' : '已停用' }}
              </button>
              <span v-else class="bank-badge" :class="policy.enabled ? 'is-ok' : 'is-neutral'">
                {{ policy.enabled ? '已启用' : '已停用' }}
              </span>
            </td>
            <td>
              <div class="bank-actions-cell">
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('edit', policy)">编辑</button>
                <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="emit('remove', policy)">
                  删除
                </button>
                <span v-if="!canWrite" class="bank-muted">只读</span>
              </div>
            </td>
          </tr>
          <tr v-if="!filteredPolicies.length">
            <td colspan="10">
              <div class="bank-empty">{{ loading ? '加载中…' : '暂无网络与网关策略。' }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
