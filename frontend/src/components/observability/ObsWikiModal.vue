<script setup lang="ts">
import BaseModal from '@/components/BaseModal.vue'

defineProps<{
  open: boolean
  editingWikiId: number | null
  error: string
}>()

const wikiForm = defineModel<{
  title: string
  category: string
  tagsText: string
  summary: string
  content_md: string
}>('wikiForm', { required: true })

const emit = defineEmits<{
  close: []
  save: []
}>()
</script>

<template>
  <BaseModal
    v-if="open"
    :title="editingWikiId !== null ? '编辑知识文档' : '新增知识文档'"
    width-class="max-w-4xl"
    @close="emit('close')"
  >
    <div class="bank-form-grid">
      <label class="bank-field span-2"
        ><span>文档标题 *</span><input v-model="wikiForm.title" class="bank-input" type="text" maxlength="200"
      /></label>
      <label class="bank-field"
        ><span>分类</span
        ><select v-model="wikiForm.category" class="bank-select">
          <option value="sop">应急手册（sop）</option>
          <option value="runbook">处置预案（runbook）</option>
          <option value="postmortem">故障复盘（postmortem）</option>
          <option value="faq">常见问题（faq）</option>
        </select></label
      >
      <label class="bank-field span-3"
        ><span>标签（逗号分隔）</span
        ><input v-model="wikiForm.tagsText" class="bank-input" type="text" placeholder="CBS, P1, 交易超时"
      /></label>
      <label class="bank-field span-3"
        ><span>摘要</span
        ><textarea v-model="wikiForm.summary" class="bank-textarea bank-font-sans" rows="2" maxlength="512"></textarea>
      </label>
      <label class="bank-field span-3"
        ><span>正文（Markdown 文本）</span
        ><textarea
          v-model="wikiForm.content_md"
          class="bank-textarea bank-font-mono"
          rows="14"
          maxlength="100000"
        ></textarea>
      </label>
    </div>
    <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
    <template #footer>
      <button type="button" class="bank-btn" @click="emit('close')">取消</button>
      <button type="button" class="bank-btn is-primary" @click="emit('save')">保存文档</button>
    </template>
  </BaseModal>
</template>
