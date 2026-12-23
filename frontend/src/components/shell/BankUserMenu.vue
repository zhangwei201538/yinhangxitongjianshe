<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ChevronDown, KeyRound, LogOut } from '@lucide/vue'

defineProps<{
  displayName: string
  userInitial: string
  username: string
  role: string
  roleLabel: string
  showAamLogin: boolean
}>()

const emit = defineEmits<{
  (e: 'aamLogin'): void
  (e: 'changePassword'): void
  (e: 'logout'): void
}>()

const userMenuOpen = ref(false)
const userWrap = ref<HTMLElement | null>(null)

function onDocumentClick(event: MouseEvent) {
  const target = event.target as Node
  if (userWrap.value && !userWrap.value.contains(target)) userMenuOpen.value = false
}

function handleChangePasswordClick() {
  userMenuOpen.value = false
  emit('changePassword')
}

function handleLogoutClick() {
  userMenuOpen.value = false
  emit('logout')
}

onMounted(() => document.addEventListener('click', onDocumentClick))
onBeforeUnmount(() => document.removeEventListener('click', onDocumentClick))
</script>

<template>
  <div ref="userWrap" class="bank-user-wrap">
    <button type="button" class="bank-user-btn" :aria-expanded="userMenuOpen" @click="userMenuOpen = !userMenuOpen">
      <span class="bank-avatar">{{ userInitial }}</span>
      <span class="bank-user-meta">
        <strong>{{ displayName }}</strong>
        <span>{{ roleLabel }}</span>
      </span>
      <ChevronDown :size="14" />
    </button>

    <div v-if="userMenuOpen" class="bank-user-popover">
      <div class="bank-user-card">
        <strong>{{ displayName }}</strong>
        <span>账号：{{ username }}</span>
        <span>角色：{{ role }}</span>
      </div>
      <button
        v-if="showAamLogin"
        type="button"
        class="bank-menu-item"
        data-testid="bank-aam-login"
        @click="emit('aamLogin')"
      >
        AAM 单点登录刷新
      </button>
      <button
        type="button"
        class="bank-menu-item"
        data-testid="bank-menu-change-password"
        @click="handleChangePasswordClick"
      >
        <KeyRound :size="14" />
        <span>修改密码</span>
      </button>
      <button type="button" class="bank-menu-item is-danger" @click="handleLogoutClick">
        <LogOut :size="14" />
        <span>退出登录</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.bank-user-wrap {
  position: relative;
}

.bank-user-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: rgba(255, 255, 255, 0.92);
  color: #111111;
  border: 1px solid #111111;
  border-radius: 4px;
  padding: 4px 10px;
  cursor: pointer;
}

.bank-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: #111111;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.bank-user-meta {
  display: flex;
  flex-direction: column;
  text-align: left;
  line-height: 1.15;
}

.bank-user-meta strong {
  font-size: 12px;
  font-weight: 700;
}

.bank-user-meta span {
  font-size: 11px;
  color: #374151;
}

.bank-user-popover {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  width: 220px;
  background: #ffffff;
  border: 1px solid #111111;
  border-radius: 6px;
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.16);
  padding: 8px;
  z-index: 40;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bank-user-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-bottom: 1px solid #e5e7eb;
  font-size: 12px;
  color: #374151;
}

.bank-user-card strong {
  color: #111111;
  font-size: 13px;
}

.bank-menu-item {
  background: transparent;
  border: none;
  text-align: left;
  padding: 7px 8px;
  font-size: 13px;
  color: #111111;
  border-radius: 4px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
}

.bank-menu-item:hover {
  background: #f3f4f6;
}

.bank-menu-item.is-danger {
  color: #b91c1c;
}
</style>
