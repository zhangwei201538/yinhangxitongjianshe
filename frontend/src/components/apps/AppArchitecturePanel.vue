<script setup lang="ts">
import { ref } from 'vue'
import { Image as ImageIcon, Network, Upload } from '@lucide/vue'
import MermaidDiagram from '@/components/MermaidDiagram.vue'

defineProps<{
  archTab: 'mermaid' | 'image'
  editingMermaid: boolean
  mermaidDraft: string
  savedMermaid: string
  archBlobUrl: string
  architectureImageUrl: string
  canEditAppContent: boolean
  savingArch: boolean
  uploadingArch: boolean
}>()

const emit = defineEmits<{
  (event: 'update:archTab', value: 'mermaid' | 'image'): void
  (event: 'update:editingMermaid', value: boolean): void
  (event: 'update:mermaidDraft', value: string): void
  (event: 'cancelEditMermaid'): void
  (event: 'saveMermaidArchitecture'): void
  (event: 'uploadArchImage', file: File): void
}>()

const archFileInputRef = ref<HTMLInputElement | null>(null)

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) emit('uploadArchImage', file)
}
</script>

<template>
  <div class="surface-card flex flex-col gap-3 p-4 xl:col-span-7">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-2.5">
      <div class="flex items-center gap-2">
        <Network class="h-4 w-4 text-ink-brand" />
        <h3 class="text-sm font-semibold text-ink-strong">系统架构图谱（离线内网预览）</h3>
      </div>
      <div class="result-tabs">
        <button
          type="button"
          class="result-tab"
          :class="{ 'result-tab-active': archTab === 'mermaid' }"
          @click="emit('update:archTab', 'mermaid')"
        >
          Mermaid 拓扑
        </button>
        <button
          type="button"
          class="result-tab"
          :class="{ 'result-tab-active': archTab === 'image' }"
          @click="emit('update:archTab', 'image')"
        >
          图片/SVG 架构图
        </button>
      </div>
    </div>

    <template v-if="archTab === 'mermaid'">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] text-ink-subtle">本地离线矢量拓扑解析，零外部 CDN 脚本依赖</span>
        <div v-if="canEditAppContent" class="flex items-center gap-1.5">
          <button
            v-if="!editingMermaid"
            type="button"
            class="btn btn-secondary btn-sm"
            @click="emit('update:editingMermaid', true)"
          >
            编辑 Mermaid 代码
          </button>
          <template v-else>
            <button type="button" class="btn btn-ghost btn-sm" @click="emit('cancelEditMermaid')">取消</button>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="savingArch"
              @click="emit('saveMermaidArchitecture')"
            >
              {{ savingArch ? '保存中...' : '保存架构图' }}
            </button>
          </template>
        </div>
      </div>

      <textarea
        v-if="editingMermaid"
        :value="mermaidDraft"
        rows="5"
        class="cyber-input w-full px-3 py-2 font-mono text-xs"
        placeholder="flowchart LR&#10;  GW[网关] --> APP[应用集群]&#10;  APP --> DB[(达梦数据库)]"
        @input="emit('update:mermaidDraft', ($event.target as HTMLTextAreaElement).value)"
      ></textarea>

      <MermaidDiagram :code="editingMermaid ? mermaidDraft : savedMermaid" />
    </template>

    <template v-else>
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] text-ink-subtle">支持上传 PNG / SVG / JPG 格式（最大 10MB）</span>
        <div v-if="canEditAppContent">
          <input
            ref="archFileInputRef"
            type="file"
            accept=".png,.svg,.jpg,.jpeg"
            class="hidden"
            @change="onFileChange"
          />
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            :disabled="uploadingArch"
            @click="archFileInputRef?.click()"
          >
            <Upload class="h-3.5 w-3.5" />
            <span>{{ uploadingArch ? '上传中...' : '上传架构图片/SVG' }}</span>
          </button>
        </div>
      </div>

      <div
        v-if="archBlobUrl || architectureImageUrl"
        class="flex items-center justify-center rounded-card border border-line bg-surface-raised p-4"
      >
        <img
          :src="archBlobUrl || architectureImageUrl"
          alt="应用系统架构图"
          class="max-h-72 rounded object-contain"
        />
      </div>
      <div
        v-else
        class="flex flex-col items-center gap-2 rounded-control border border-dashed border-line py-10 text-xs text-ink-subtle"
      >
        <ImageIcon class="h-6 w-6" />
        <span>尚未上传架构图片</span>
      </div>
    </template>
  </div>
</template>
