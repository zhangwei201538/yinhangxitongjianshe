<script setup lang="ts">
import BaseModal from '@/components/BaseModal.vue'

export interface TriggerFormModel {
  version_ref: string
  image_tag: string
  git_commit: string
  change_summary: string
  change_doc: string
}

const props = defineProps<{
  form: TriggerFormModel
  triggering: boolean
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'submit'): void
  (event: 'update:form', next: TriggerFormModel): void
}>()

function setField<K extends keyof TriggerFormModel>(key: K, value: TriggerFormModel[K]): void {
  emit('update:form', { ...props.form, [key]: value })
}
</script>

<template>
  <BaseModal
    title="触发可视化流水线运行"
    width-class="max-w-lg"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <form id="trigger-pipeline-form" class="space-y-3 text-ink" @submit.prevent="emit('submit')">
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">发布版本号 (version_ref) *</label>
          <input
            :value="form.version_ref"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            placeholder="如 v2026.05.01"
            @input="setField('version_ref', ($event.target as HTMLInputElement).value)"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">镜像 Tag（可选）</label>
          <input
            :value="form.image_tag"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            placeholder="留空则使用 version_ref"
            @input="setField('image_tag', ($event.target as HTMLInputElement).value)"
          />
        </div>
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">Git Commit（可选）</label>
        <input
          :value="form.git_commit"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          placeholder="真实构建请填写 Commit SHA，留空则在演练模式中标注未提供"
          @input="setField('git_commit', ($event.target as HTMLInputElement).value)"
        />
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">本次改造摘要</label>
        <input
          :value="form.change_summary"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          placeholder="概述本次需求改造内容"
          @input="setField('change_summary', ($event.target as HTMLInputElement).value)"
        />
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">变更参数声明（用于 AI 预审与 QA 二次比对）</label>
        <input
          :value="form.change_doc"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          placeholder="例如 JVM_XMX=2048m"
          @input="setField('change_doc', ($event.target as HTMLInputElement).value)"
        />
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button type="submit" form="trigger-pipeline-form" class="btn btn-primary btn-sm" :disabled="triggering">
        {{ triggering ? '触发中...' : '确认触发运行' }}
      </button>
    </template>
  </BaseModal>
</template>
