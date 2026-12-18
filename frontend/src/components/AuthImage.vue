<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getAccessToken } from '@/api/client'

const props = defineProps<{
  src: string
  alt?: string
}>()

const resolvedSrc = ref('')
const loadError = ref(false)
let objectUrl = ''

function cleanup(): void {
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl)
    objectUrl = ''
  }
}

async function resolveImage(): Promise<void> {
  cleanup()
  loadError.value = false
  resolvedSrc.value = ''
  const raw = (props.src || '').trim()
  if (!raw) return

  // Fetch authenticated internal wiki/app image attachments via Bearer header.
  if (raw.startsWith('/api/')) {
    try {
      const token = getAccessToken()
      const res = await fetch(raw, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        credentials: 'same-origin',
      })
      if (!res.ok) {
        loadError.value = true
        return
      }
      const blob = await res.blob()
      objectUrl = URL.createObjectURL(blob)
      resolvedSrc.value = objectUrl
    } catch {
      loadError.value = true
    }
    return
  }

  resolvedSrc.value = raw
}

onMounted(() => {
  void resolveImage()
})

watch(
  () => props.src,
  () => {
    void resolveImage()
  },
)

onBeforeUnmount(() => {
  cleanup()
})
</script>

<template>
  <figure class="my-2">
    <div
      v-if="loadError"
      class="rounded-control border border-line bg-surface-raised px-3 py-2 text-[11px] text-ink-subtle"
    >
      图片加载失败：{{ alt || src }}
    </div>
    <img
      v-else-if="resolvedSrc"
      :src="resolvedSrc"
      :alt="alt || 'Wiki 图片'"
      class="max-h-96 rounded-control border border-line bg-surface object-contain"
    />
    <figcaption v-if="alt && !loadError" class="mt-1 text-[11px] text-ink-subtle">{{ alt }}</figcaption>
  </figure>
</template>
