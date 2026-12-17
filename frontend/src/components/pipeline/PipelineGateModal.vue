<script setup lang="ts">
import { ShieldAlert } from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'

defineProps<{
  mode: 'qa' | 'ops' | 'rollback' | 'cancel'
  inputText: string
  actionBusy: boolean
}>()

const emit = defineEmits<{
  (event: 'update:inputText', value: string): void
  (event: 'close'): void
  (event: 'submit'): void
}>()
</script>

<template>
  <BaseModal
    :title="
      mode === 'qa'
        ? '测试二次比对签核与冻结发布包'
        : mode === 'ops'
          ? '运维审批并生产发布'
          : mode === 'cancel'
            ? '取消流水线运行确认'
            : '应急回滚确认'
    "
    width-class="max-w-md"
    :danger="mode === 'rollback'"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <div class="space-y-3 text-ink">
      <div v-if="mode === 'qa' || mode === 'ops'" class="info-callout text-[11px]">
        <ShieldAlert class="mr-1 inline h-3.5 w-3.5" />
        平台将强制校验 SoD 三权分立：提交人、测试签核人、运维审批人不可为同一账号。
      </div>
      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">
          {{ mode === 'rollback' ? '回滚原因 *' : mode === 'cancel' ? '取消原因（可选）' : '签核 / 审批备注' }}
        </label>
        <input
          :value="inputText"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          :placeholder="
            mode === 'rollback'
              ? '请填写应急回滚原因'
              : mode === 'cancel'
                ? '说明取消此次执行的原因'
                : '填写核验结论或放行意见'
          "
          @input="emit('update:inputText', ($event.target as HTMLInputElement).value)"
        />
      </div>
    </div>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button
        type="button"
        class="btn btn-sm"
        :class="mode === 'rollback' ? 'btn-danger' : 'btn-primary'"
        :disabled="actionBusy || (mode === 'rollback' && !inputText.trim())"
        @click="emit('submit')"
      >
        {{ actionBusy ? '处理中...' : '确认执行' }}
      </button>
    </template>
  </BaseModal>
</template>
