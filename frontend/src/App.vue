<script setup lang="ts">
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ToastStack from '@/components/ToastStack.vue'
</script>

<template>
  <div class="cyber-bg"></div>
  <div class="cyber-grid"></div>
  <div class="relative z-10 min-h-screen">
    <RouterView />
  </div>
  <ToastStack />
  <ConfirmDialog />
</template>
