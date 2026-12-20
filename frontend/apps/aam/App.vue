<script setup lang="ts">
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import GlobalErrorFallback from '@/components/GlobalErrorFallback.vue'
import ToastStack from '@/components/ToastStack.vue'
</script>

<template>
  <div class="relative z-10 min-h-screen">
    <RouterView />
  </div>
  <ToastStack />
  <ConfirmDialog />
  <GlobalErrorFallback />
</template>
