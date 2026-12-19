<script setup lang="ts">
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'
import type { ObsWikiDoc } from '@/api/obsCollab'
import { fmtTime } from '@/utils/time'

const WIKI_CATEGORY: Record<string, string> = {
  sop: '应急手册',
  runbook: '处置预案',
  postmortem: '故障复盘',
  faq: '常见问题',
}

defineProps<{
  filteredWiki: ObsWikiDoc[]
  selectedWiki: ObsWikiDoc | null
  selectedWikiId: number | null
  wikiCountLabel: string
  query: string
  category: string
  canWrite: boolean
  isAdmin: boolean
}>()

const emit = defineEmits<{
  'update:query': [value: string]
  'update:category': [value: string]
  applyFilters: []
  select: [doc: ObsWikiDoc]
  edit: [doc: ObsWikiDoc]
  remove: [doc: ObsWikiDoc]
}>()

function onCategoryChange(event: Event) {
  const target = event.target as HTMLSelectElement
  emit('update:category', target.value)
  emit('applyFilters')
}
</script>

<template>
  <div class="bank-split is-narrow-left" aria-label="知识库与故障复盘">
    <section class="bank-card">
      <div class="bank-card-head">
        <h2>知识文档</h2>
        <span class="bank-card-meta">{{ wikiCountLabel }}</span>
      </div>
      <div class="bank-card-body bank-pb-10">
        <div class="bank-inline-edit">
          <input
            :value="query"
            class="bank-input bank-flex-grow-sm"
            type="search"
            placeholder="搜索标题 / 摘要 / 正文"
            aria-label="搜索知识文档"
            @input="emit('update:query', ($event.target as HTMLInputElement).value)"
            @keyup.enter="emit('applyFilters')"
          />
          <select :value="category" class="bank-select bank-w-118" aria-label="知识文档分类" @change="onCategoryChange">
            <option value="">全部分类</option>
            <option value="sop">应急手册</option>
            <option value="runbook">处置预案</option>
            <option value="postmortem">故障复盘</option>
            <option value="faq">常见问题</option>
          </select>
          <button type="button" class="bank-btn is-sm" @click="emit('applyFilters')">检索</button>
        </div>
      </div>
      <div class="bank-list">
        <button
          v-for="doc in filteredWiki"
          :key="doc.id"
          type="button"
          class="bank-list-item"
          :class="{ 'is-active': selectedWikiId === doc.id }"
          @click="emit('select', doc)"
        >
          <span class="bank-list-title">{{ doc.title }}</span>
          <span class="bank-list-sub">
            <span class="bank-badge bank-mr-5" :class="doc.category === 'postmortem' ? 'is-warn' : 'is-info'">
              {{ WIKI_CATEGORY[doc.category] || doc.category }}
            </span>
            {{ doc.tags.join(' · ') || '无标签' }}
          </span>
          <span class="bank-list-sub">{{ doc.summary }}</span>
        </button>
        <div v-if="!filteredWiki.length" class="bank-empty">没有匹配的知识文档。</div>
      </div>
    </section>
    <section class="bank-card">
      <template v-if="selectedWiki">
        <div class="bank-card-head">
          <div>
            <h2>{{ selectedWiki.title }}</h2>
            <span class="bank-card-meta">
              {{ WIKI_CATEGORY[selectedWiki.category] || selectedWiki.category }} · 更新于
              {{ fmtTime(selectedWiki.updated_at) }} · {{ selectedWiki.created_by || 'system' }}
              <template v-if="selectedWiki.source_incident_id">
                · 来源事件 #{{ selectedWiki.source_incident_id }}
              </template>
            </span>
          </div>
          <div v-if="canWrite" class="bank-actions">
            <button type="button" class="bank-btn is-sm" @click="emit('edit', selectedWiki)">编辑</button>
            <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="emit('remove', selectedWiki)">
              删除
            </button>
          </div>
        </div>
        <div class="bank-card-body">
          <div class="bank-tag-row">
            <span v-for="tag in selectedWiki.tags" :key="tag" class="bank-badge is-neutral">{{ tag }}</span>
          </div>
          <p v-if="selectedWiki.summary" class="bank-desc bank-mb-12">
            {{ selectedWiki.summary }}
          </p>
          <SafeMarkdownView
            v-if="selectedWiki.content_md"
            :content="selectedWiki.content_md"
            class="bank-wiki-content"
          />
          <p v-else class="bank-empty">（文档正文为空）</p>
        </div>
      </template>
      <div v-else class="bank-empty">请选择左侧知识文档查看内容。</div>
    </section>
  </div>
</template>
