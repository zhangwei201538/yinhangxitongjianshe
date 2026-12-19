<script setup lang="ts">
import type { AamRbacItem } from '@/api/aamPortal'

defineProps<{
  rbacItems: AamRbacItem[]
  rbacEnforcementNote: string
  isAdmin: boolean
}>()

const emit = defineEmits<{
  save: []
}>()
</script>

<template>
  <section class="bank-section" aria-label="RBAC 权限矩阵配置">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">四角色职责分离（SoD）</p>
        <h1>RBAC 权限矩阵配置</h1>
      </div>
      <button
        v-if="isAdmin"
        type="button"
        class="bank-btn bank-btn-primary"
        aria-label="保存 RBAC 权限矩阵"
        @click="emit('save')"
      >
        保存权限矩阵
      </button>
    </div>

    <div class="bank-alert-box" role="note" data-testid="aam-rbac-reference-banner">
      {{ rbacEnforcementNote }}
    </div>

    <div v-if="!isAdmin" class="bank-alert-box" role="note" data-testid="aam-readonly-banner">
      当前账号为只读权限，仅管理员可修改 RBAC 权限矩阵。
    </div>

    <div class="bank-panel">
      <table class="bank-table" aria-label="RBAC 角色权限与职责分离互斥表">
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
            <td>
              <input
                v-model="item.role_name"
                :disabled="!isAdmin"
                :aria-label="`${item.role_code} 角色名称`"
                class="bank-inline-input"
              />
            </td>
            <td>
              <input
                :value="item.permissions.join(', ')"
                :disabled="!isAdmin"
                :aria-label="`${item.role_code} 权限集`"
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
                :aria-label="`${item.role_code} SoD 互斥角色`"
                class="bank-inline-input mono"
                @change="
                  item.sod_conflicts = ($event.target as HTMLInputElement).value
                    .split(',')
                    .map((s) => s.trim())
                    .filter(Boolean)
                "
              />
            </td>
            <td>
              <input
                v-model="item.description"
                :disabled="!isAdmin"
                :aria-label="`${item.role_code} 职责说明`"
                class="bank-inline-input"
              />
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
