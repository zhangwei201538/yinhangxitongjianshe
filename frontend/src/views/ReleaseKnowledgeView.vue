<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '@/api/client'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'
import type { ReleaseKnowledge, ReleaseRagHit } from '@/api/releaseTypes'

const auth = useAuthStore()
const ui = useUiStore()

const docs = ref<ReleaseKnowledge[]>([])
const loading = ref(false)
const saving = ref(false)
const deletingId = ref<number | null>(null)
const query = ref('log.level DEBUG Kafka 分区')
const searching = ref(false)
const searched = ref(false)
const hits = ref<ReleaseRagHit[]>([])
const form = reactive({ title: '', category: '参数规范', content: '' })

async function loadDocs(): Promise<void> {
  loading.value = true
  try {
    const data = await api.get<{ items: ReleaseKnowledge[] }>('/release-audit/knowledge')
    docs.value = data.items
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

async function addDoc(): Promise<void> {
  if (saving.value) return
  if (!form.title.trim() || !form.category.trim() || !form.content.trim()) {
    ui.notify('标题、分类和规范内容均不能为空', 'warning')
    return
  }
  saving.value = true
  try {
    await api.post('/release-audit/knowledge', {
      title: form.title.trim(),
      category: form.category.trim(),
      content: form.content.trim(),
    })
    form.title = ''
    form.content = ''
    ui.notify('规范已写入发布审核知识库', 'success')
    await loadDocs()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

async function deleteDoc(doc: ReleaseKnowledge): Promise<void> {
  if (deletingId.value !== null) return
  const ok = await ui.confirmDialog({
    title: '删除发布规范',
    message: `确认删除「${doc.title}」？删除后不再参与 RAG 检索引用。`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  deletingId.value = doc.id
  try {
    await api.del(`/release-audit/knowledge/${doc.id}`)
    ui.notify('规范已删除', 'success')
    await loadDocs()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    deletingId.value = null
  }
}

async function testSearch(): Promise<void> {
  if (searching.value) return
  if (!query.value.trim()) {
    ui.notify('请输入检索词', 'warning')
    return
  }
  searching.value = true
  try {
    const data = await api.get<{ hits: ReleaseRagHit[] }>(
      `/release-audit/rag/search?q=${encodeURIComponent(query.value.trim())}`,
    )
    hits.value = data.hits
    searched.value = true
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    searching.value = false
  }
}

void loadDocs()
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="发布规范库"
      description="BM25 + TF-IDF 余弦 + RRF 混合检索。规范用于引用解释；可执行放行红线由确定性策略负责。"
    />

    <div class="grid gap-5 xl:grid-cols-2">
      <div v-if="auth.isOperator" class="glass-card rounded-xl p-4">
        <h3 class="mb-3 text-sm font-semibold text-brand-200">新增审核规范 / 运维 SOP</h3>
        <form class="space-y-3" @submit.prevent="addDoc">
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="text-xs text-slate-400">
              规则标题
              <input v-model="form.title" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" maxlength="200" required />
            </label>
            <label class="text-xs text-slate-400">
              分类
              <input v-model="form.category" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" maxlength="64" required />
            </label>
          </div>
          <label class="block text-xs text-slate-400">
            规范内容
            <textarea v-model="form.content" rows="5" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" maxlength="20000" required></textarea>
          </label>
          <button type="submit" class="btn btn-primary" :disabled="saving">
            {{ saving ? '写入中...' : '写入知识库' }}
          </button>
        </form>
      </div>
      <div v-else class="glass-card rounded-xl p-4 text-xs text-slate-400">
        当前为只读角色，可查看和检索发布规范；新增规范需要 operator 及以上角色。
      </div>

      <div class="glass-card rounded-xl p-4">
        <h3 class="mb-3 text-sm font-semibold text-brand-200">混合检索在线测试</h3>
        <form class="flex flex-wrap items-end gap-2" @submit.prevent="testSearch">
          <label class="min-w-48 flex-1 text-xs text-slate-400">
            检索词
            <input v-model="query" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" maxlength="2000" />
          </label>
          <button type="submit" class="btn btn-primary" :disabled="searching">
            {{ searching ? '检索中...' : '测试检索' }}
          </button>
        </form>
        <div class="mt-3 space-y-2" aria-live="polite">
          <p v-if="!searched" class="text-xs text-slate-500">输入规范关键词，查看 BM25、余弦与 RRF 融合分数。</p>
          <p v-else-if="hits.length === 0" class="text-xs text-amber-300">未命中相关规范。</p>
          <div v-for="(hit, index) in hits" :key="hit.id" class="rounded-lg border border-slate-700/70 bg-slate-900/40 p-3">
            <div class="text-xs font-medium text-brand-200">
              {{ index + 1 }}. [{{ hit.category }}] {{ hit.title }}
              <span class="ml-1 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                RRF {{ hit.rrf_score }} · BM25 {{ hit.bm25_score }} · Cos {{ hit.cosine_score }}
              </span>
            </div>
            <p class="mt-1 whitespace-pre-wrap break-words text-xs text-slate-300">{{ hit.content }}</p>
          </div>
        </div>
      </div>
    </div>

    <div class="table-shell">
      <div class="flex items-center justify-between border-b border-brand-500/20 px-4 py-3">
        <h3 class="text-sm font-semibold text-brand-200">当前知识库条目（{{ docs.length }}）</h3>
        <button type="button" class="text-xs text-slate-400 hover:text-brand-300" :disabled="loading" @click="loadDocs">
          {{ loading ? '刷新中...' : '刷新' }}
        </button>
      </div>
      <table class="w-full text-left text-xs">
        <thead class="border-b border-brand-500/20 bg-slate-900/50 text-slate-400">
          <tr>
            <th class="px-4 py-3">ID</th>
            <th class="px-4 py-3">分类</th>
            <th class="px-4 py-3">标题</th>
            <th class="px-4 py-3">规范内容</th>
            <th class="px-4 py-3">创建时间</th>
            <th v-if="auth.isAdmin" class="px-4 py-3">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/70">
          <tr v-if="docs.length === 0">
            <td :colspan="auth.isAdmin ? 6 : 5" class="px-4 py-10 text-center text-slate-400">
              {{ loading ? '加载中...' : '知识库暂无条目' }}
            </td>
          </tr>
          <tr v-for="doc in docs" :key="doc.id" class="hover:bg-brand-500/5">
            <td class="px-4 py-2.5 font-mono text-slate-400">#{{ doc.id }}</td>
            <td class="px-4 py-2.5"><StatusBadge tone="info" :label="doc.category" /></td>
            <td class="px-4 py-2.5 font-medium text-slate-200">{{ doc.title }}</td>
            <td class="max-w-2xl whitespace-pre-wrap break-words px-4 py-2.5 text-slate-300">{{ doc.content }}</td>
            <td class="whitespace-nowrap px-4 py-2.5 font-mono text-slate-400">{{ fmtTime(doc.created_at) }}</td>
            <td v-if="auth.isAdmin" class="px-4 py-2.5">
              <button
                type="button"
                class="btn btn-danger btn-sm"
                :disabled="deletingId === doc.id"
                @click="deleteDoc(doc)"
              >
                删除
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
