<script setup lang="ts">
import { FolderTree, Search } from '@lucide/vue'
import type { WikiCategory, WikiPageItem } from '@/api/bankPlatform'

export interface FlattenedWikiNode {
  page: WikiPageItem
  depth: number
}

defineProps<{
  categories: Array<{ value: WikiCategory; label: string }>
  searchQuery: string
  categoryFilter: 'all' | WikiCategory
  loadingTree: boolean
  flatTreeNodes: FlattenedWikiNode[]
  selectedPageId: number | null
  isViewing: boolean
}>()

const emit = defineEmits<{
  (e: 'update:searchQuery', value: string): void
  (e: 'update:categoryFilter', value: 'all' | WikiCategory): void
  (e: 'search'): void
  (e: 'clearSearch'): void
  (e: 'openPage', pageId: number): void
}>()

function depthPaddingClass(depth: number): string {
  if (depth <= 0) return 'pl-2.5'
  if (depth === 1) return 'pl-6'
  if (depth === 2) return 'pl-9'
  if (depth === 3) return 'pl-12'
  return 'pl-14'
}
</script>

<template>
  <aside class="surface-card flex flex-col gap-3 p-3.5 lg:col-span-4">
    <!-- Full-Text Search -->
    <form class="flex items-center gap-1.5" @submit.prevent="emit('search')">
      <div class="relative flex-1">
        <Search class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
        <input
          :value="searchQuery"
          type="search"
          data-testid="wiki-search-input"
          placeholder="全文检索标题与正文 (?q=)..."
          class="cyber-input w-full py-1.5 pl-8 pr-2.5 text-xs"
          @input="emit('update:searchQuery', ($event.target as HTMLInputElement).value)"
        />
      </div>
      <button type="submit" data-testid="wiki-search-btn" class="btn btn-secondary btn-sm">检索</button>
      <button v-if="searchQuery" type="button" class="btn btn-ghost btn-sm" @click="emit('clearSearch')">清空</button>
    </form>

    <!-- Category Filter Pills -->
    <div class="flex flex-wrap gap-1.5">
      <button
        type="button"
        class="rounded-control border px-2 py-1 text-[11px] font-medium"
        :class="
          categoryFilter === 'all'
            ? 'border-brand-600 bg-brand-600 text-white'
            : 'border-line bg-surface-raised text-ink-muted hover:text-ink-strong'
        "
        @click="emit('update:categoryFilter', 'all')"
      >
        全部
      </button>
      <button
        v-for="cat in categories"
        :key="cat.value"
        type="button"
        :data-testid="`wiki-cat-${cat.value}`"
        class="rounded-control border px-2 py-1 text-[11px] font-medium"
        :class="
          categoryFilter === cat.value
            ? 'border-brand-600 bg-brand-600 text-white'
            : 'border-line bg-surface-raised text-ink-muted hover:text-ink-strong'
        "
        @click="emit('update:categoryFilter', cat.value)"
      >
        {{ cat.label }}
      </button>
    </div>

    <!-- Directory Tree -->
    <div class="border-t border-line pt-2.5">
      <div class="mb-2 flex items-center justify-between text-[11px] font-semibold text-ink-subtle">
        <span class="flex items-center gap-1">
          <FolderTree class="h-3.5 w-3.5" />
          文档目录树
        </span>
        <span class="tabular-mono">{{ flatTreeNodes.length }} 篇</span>
      </div>

      <div v-if="loadingTree && flatTreeNodes.length === 0" class="py-8 text-center text-xs text-ink-subtle">
        加载目录树中...
      </div>
      <div
        v-else-if="flatTreeNodes.length === 0"
        class="rounded-control border border-dashed border-line py-8 text-center text-xs text-ink-subtle"
      >
        暂无匹配的 Wiki 文档
      </div>
      <ul v-else class="max-h-[540px] space-y-1 overflow-y-auto">
        <li v-for="item in flatTreeNodes" :key="item.page.id">
          <button
            type="button"
            :data-testid="`wiki-tree-node-${item.page.id}`"
            class="flex w-full items-center justify-between gap-2 rounded-control border py-2 pr-2.5 text-left text-xs transition-colors"
            :class="[
              depthPaddingClass(item.depth),
              selectedPageId === item.page.id && isViewing
                ? 'border-brand-600/40 bg-brand-600/10 text-ink-strong'
                : 'border-transparent text-ink hover:bg-surface-hover',
            ]"
            @click="emit('openPage', item.page.id)"
          >
            <span class="truncate font-medium">{{ item.page.title }}</span>
            <span class="tabular-mono shrink-0 text-[10px] text-ink-subtle">v{{ item.page.version }}</span>
          </button>
        </li>
      </ul>
    </div>
  </aside>
</template>
