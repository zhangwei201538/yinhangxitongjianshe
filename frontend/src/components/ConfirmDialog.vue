<script setup lang="ts">
import BaseModal from '@/components/BaseModal.vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
</script>

<template>
  <BaseModal
    v-if="ui.confirmState.show"
    :title="ui.confirmState.title"
    :danger="ui.confirmState.danger"
    focus-selector="[data-confirm-cancel]"
    @close="ui.resolveConfirm(false)"
  >
    <p class="whitespace-pre-line leading-relaxed text-slate-200">{{ ui.confirmState.message }}</p>
    <pre
      v-if="ui.confirmState.code"
      class="overflow-x-auto rounded-lg border border-slate-700 bg-slate-950/90 p-3 font-mono text-xs text-amber-300"
    >{{ ui.confirmState.code }}</pre>
    <template #footer>
      <button
        data-confirm-cancel
        type="button"
        class="rounded-lg bg-slate-800 px-4 py-2 text-slate-300 hover:bg-slate-700"
        @click="ui.resolveConfirm(false)"
      >
        取消
      </button>
      <button
        type="button"
        class="rounded-lg px-4 py-2 font-medium"
        :class="
          ui.confirmState.danger
            ? 'bg-rose-500/80 text-white hover:bg-rose-500'
            : 'bg-amber-500/80 text-slate-950 hover:bg-amber-400'
        "
        @click="ui.resolveConfirm(true)"
      >
        {{ ui.confirmState.confirmText }}
      </button>
    </template>
  </BaseModal>
</template>
