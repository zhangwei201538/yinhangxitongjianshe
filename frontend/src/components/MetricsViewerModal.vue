<script setup lang="ts">
import { onMounted, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'

const emit = defineEmits<{ (event: 'close'): void }>()

const content = ref('')
const loading = ref(true)
const error = ref('')

onMounted(async () => {
  try {
    content.value = await api.text('/metrics')
  } catch (err) {
    error.value = (err as Error).message
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <BaseModal title="Prometheus 原始指标 (/metrics)" width-class="max-w-4xl" @close="emit('close')">
    <div v-if="loading" class="py-10 text-center text-slate-400">正在加载鉴权指标...</div>
    <div v-else-if="error" role="alert" class="rounded border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-rose-200">
      {{ error }}
    </div>
    <pre
      v-else
      class="max-h-[65vh] overflow-auto rounded-lg border border-brand-500/20 bg-[#0b1016] p-3 font-mono text-[11px] leading-relaxed text-emerald-200"
    >{{ content }}</pre>
    <template #footer>
      <button type="button" class="rounded-lg bg-slate-800 px-4 py-2 text-slate-300 hover:bg-slate-700" @click="emit('close')">
        关闭
      </button>
    </template>
  </BaseModal>
</template>
