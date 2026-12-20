<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'

export interface SshSnippet {
  id: string
  title: string
  command: string
  scope: 'personal' | 'team'
}

const props = defineProps<{
  open: boolean
  connected: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'insert', command: string): void
}>()

const auth = useAuthStore()
const storageKey = computed(() => {
  const user = (auth.user?.username || 'anonymous').toLowerCase().replace(/[^a-z0-9_.-]/g, '_')
  return `aether-ops-ssh-snippets:${user}`
})

const DEFAULT_TEAM_SNIPPETS: SshSnippet[] = [
  { id: 'team-1', title: '查看系统负载', command: 'uptime && w', scope: 'team' },
  { id: 'team-2', title: '磁盘占用 Top', command: 'df -hT | sort -k6 -hr', scope: 'team' },
  { id: 'team-3', title: '监听端口排查', command: 'ss -lntp', scope: 'team' },
  { id: 'team-4', title: '内存摘要', command: 'free -mh', scope: 'team' },
  { id: 'team-5', title: '查看近期错误日志', command: 'journalctl -p err -n 50 --no-pager', scope: 'team' },
]

function loadSnippets(): SshSnippet[] {
  try {
    const raw = window.localStorage.getItem(storageKey.value)
    if (!raw) return [...DEFAULT_TEAM_SNIPPETS]
    const parsed = JSON.parse(raw) as unknown
    if (!Array.isArray(parsed)) return [...DEFAULT_TEAM_SNIPPETS]
    return parsed.filter(
      (item): item is SshSnippet =>
        Boolean(item) &&
        typeof item === 'object' &&
        typeof (item as SshSnippet).id === 'string' &&
        typeof (item as SshSnippet).command === 'string',
    )
  } catch {
    return [...DEFAULT_TEAM_SNIPPETS]
  }
}

const snippets = ref<SshSnippet[]>(loadSnippets())
const filterScope = ref<'all' | 'personal' | 'team'>('all')
const keyword = ref('')
const form = reactive({ title: '', command: '', scope: 'personal' as 'personal' | 'team' })

watch(storageKey, () => {
  snippets.value = loadSnippets()
})

function persist(): void {
  try {
    window.localStorage.setItem(storageKey.value, JSON.stringify(snippets.value))
  } catch {
    // Ignore storage quota errors in restricted browsers.
  }
}

const filtered = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return snippets.value.filter((s) => {
    if (filterScope.value !== 'all' && s.scope !== filterScope.value) return false
    if (!q) return true
    return s.title.toLowerCase().includes(q) || s.command.toLowerCase().includes(q)
  })
})

function addSnippet(): void {
  const title = form.title.trim()
  const command = form.command.trim()
  if (!title || !command) return
  snippets.value = [{ id: `sn-${Date.now()}`, title, command, scope: form.scope }, ...snippets.value]
  form.title = ''
  form.command = ''
  persist()
}

function removeSnippet(id: string): void {
  snippets.value = snippets.value.filter((s) => s.id !== id)
  persist()
}
</script>

<template>
  <aside
    v-if="props.open"
    class="surface-card space-y-3 rounded-card border border-line p-3"
    aria-label="常用命令片段库"
    data-testid="ssh-snippet-panel"
  >
    <div class="flex items-center justify-between gap-2">
      <h4 class="text-xs font-semibold text-ink-strong">常用命令片段库（默认不自动回车）</h4>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">收起</button>
    </div>

    <div class="flex flex-wrap gap-1.5">
      <input
        v-model="keyword"
        class="cyber-input min-w-0 flex-1 rounded-control px-2 py-1 text-xs"
        placeholder="搜索片段..."
      />
      <select v-model="filterScope" class="cyber-input rounded-control px-2 py-1 text-xs">
        <option value="all">全部</option>
        <option value="team">团队</option>
        <option value="personal">个人</option>
      </select>
    </div>

    <form class="grid grid-cols-1 gap-1.5 sm:grid-cols-12" @submit.prevent="addSnippet">
      <input
        v-model="form.title"
        class="cyber-input rounded-control px-2 py-1 text-xs sm:col-span-3"
        placeholder="名称"
        required
      />
      <input
        v-model="form.command"
        class="cyber-input rounded-control px-2 py-1 font-mono text-xs sm:col-span-5"
        placeholder="命令（不含回车）"
        required
      />
      <select v-model="form.scope" class="cyber-input rounded-control px-2 py-1 text-xs sm:col-span-2">
        <option value="personal">个人</option>
        <option value="team">团队</option>
      </select>
      <button type="submit" class="btn btn-primary btn-sm sm:col-span-2">保存</button>
    </form>

    <ul class="max-h-48 space-y-1 overflow-y-auto">
      <li
        v-for="item in filtered"
        :key="item.id"
        class="flex items-center justify-between gap-2 rounded-control border border-line px-2 py-1.5 text-xs"
      >
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-1.5">
            <span class="font-semibold text-ink-strong">{{ item.title }}</span>
            <span class="status-badge" :class="item.scope === 'team' ? 'status-badge-info' : 'status-badge-neutral'">
              {{ item.scope === 'team' ? '团队' : '个人' }}
            </span>
          </div>
          <div class="truncate font-mono text-[11px] text-ink-muted">{{ item.command }}</div>
        </div>
        <div class="flex shrink-0 items-center gap-1">
          <button
            type="button"
            class="btn btn-secondary btn-sm disabled:opacity-40"
            :disabled="!props.connected"
            :data-testid="`snippet-insert-${item.id}`"
            @click="emit('insert', item.command)"
          >
            插入
          </button>
          <button type="button" class="btn btn-danger btn-sm" aria-label="删除命令片段" @click="removeSnippet(item.id)">
            删
          </button>
        </div>
      </li>
    </ul>
  </aside>
</template>
