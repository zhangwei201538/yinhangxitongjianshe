<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ChevronDown, ExternalLink, Grid } from '@lucide/vue'
import type { SubsystemKey } from '@/config/subsystems'

export interface SwitcherItem {
  key: SubsystemKey
  name: string
  code: string
  contextUrl: string
}

const props = defineProps<{
  subsystems: SwitcherItem[]
  activeSubsystem?: SubsystemKey
}>()

const emit = defineEmits<{
  (e: 'navigate', item: SwitcherItem, event: MouseEvent): void
}>()

const switcherOpen = ref(false)
const switcherWrap = ref<HTMLElement | null>(null)

function onDocumentClick(event: MouseEvent) {
  const target = event.target as Node
  if (switcherWrap.value && !switcherWrap.value.contains(target)) switcherOpen.value = false
}

function handleLinkClick(item: SwitcherItem, event: MouseEvent) {
  switcherOpen.value = false
  emit('navigate', item, event)
}

onMounted(() => document.addEventListener('click', onDocumentClick))
onBeforeUnmount(() => document.removeEventListener('click', onDocumentClick))
</script>

<template>
  <div ref="switcherWrap" class="bank-switcher-wrap">
    <button
      type="button"
      class="bank-switcher-btn"
      :aria-expanded="switcherOpen"
      data-testid="subsystem-switcher-btn"
      @click="switcherOpen = !switcherOpen"
    >
      <Grid :size="14" />
      <span>子系统切换</span>
      <ChevronDown :size="13" />
    </button>
    <div v-if="switcherOpen" class="bank-switcher-popover" data-testid="subsystem-switcher-menu">
      <a
        v-for="sub in props.subsystems"
        :key="sub.key"
        :href="sub.contextUrl"
        class="bank-switcher-link"
        :class="{ 'is-current': props.activeSubsystem === sub.key }"
        :aria-current="props.activeSubsystem === sub.key ? 'true' : undefined"
        @click="handleLinkClick(sub, $event)"
      >
        <span class="bank-switcher-main">
          <strong>{{ sub.name }}</strong>
          <small>{{ sub.code }}</small>
        </span>
        <span v-if="props.activeSubsystem === sub.key" class="bank-switcher-badge">当前</span>
        <ExternalLink v-else :size="13" />
      </a>
    </div>
  </div>
</template>

<style scoped>
.bank-switcher-wrap {
  position: relative;
}

.bank-switcher-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: #ffffff;
  color: #111111;
  border: 1px solid #111111;
  border-radius: 4px;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.bank-switcher-btn:hover {
  background: #f9fafb;
}

.bank-switcher-popover {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  width: 268px;
  background: #ffffff;
  border: 1px solid #111111;
  border-radius: 6px;
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.16);
  padding: 6px;
  z-index: 45;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bank-switcher-link {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 4px;
  text-decoration: none;
  color: #111111;
  border: 1px solid transparent;
}

.bank-switcher-link:hover {
  background: #fef2f2;
  border-color: #fca5a5;
}

.bank-switcher-link.is-current {
  background: #fef2f2;
  border-color: #dc4446;
}

.bank-switcher-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.bank-switcher-main strong {
  font-size: 12px;
  font-weight: 700;
  color: #111111;
}

.bank-switcher-main small {
  font-size: 10px;
  color: #4b5563;
}

.bank-switcher-badge {
  background: #dc4446;
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 999px;
}
</style>
