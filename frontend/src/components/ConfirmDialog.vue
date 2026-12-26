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
    <p class="whitespace-pre-line leading-relaxed text-ink">{{ ui.confirmState.message }}</p>
    <pre v-if="ui.confirmState.code" class="code-block overflow-x-auto text-xs text-status-warning">{{
      ui.confirmState.code
    }}</pre>
    <template #footer>
      <button
        data-testid="confirm-dialog-cancel"
        data-confirm-cancel
        type="button"
        class="btn btn-secondary"
        @click="ui.resolveConfirm(false)"
      >
        取消
      </button>
      <button
        type="button"
        data-testid="confirm-dialog-ok"
        class="btn font-medium"
        :class="ui.confirmState.danger ? 'btn-danger' : 'btn-primary'"
        @click="ui.resolveConfirm(true)"
      >
        {{ ui.confirmState.confirmText }}
      </button>
    </template>
  </BaseModal>
</template>
