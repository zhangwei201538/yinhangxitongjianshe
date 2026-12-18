<script setup lang="ts">
import { reactive, ref } from 'vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { api } from '@/api/client'
import type { ReleaseKnowledge, ReleaseRagHit } from '@/api/releaseTypes'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

const auth = useAuthStore()
const ui = useUiStore()

const docs = ref<ReleaseKnowledge[]>([])
const loading = ref(false)
const saving = ref(false)
const deletingId = ref<number | null>(null)
const query = ref('')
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
  <div class="space-y-4">
    <div class="grid gap-4 xl:grid-cols-2">
      <div v-if="auth.isOperator" class="surface-card p-4">
        <h3 class="mb-3 text-sm font-semibold text-ink-strong">新增审核规范 / 运维 SOP</h3>
        <form class="space-y-3" @submit.prevent="addDoc">
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="field-label">
              规则标题
              <input v-model="form.title" class="cyber-input w-full px-3 py-1.5 text-xs" maxlength="200" required />
            </label>
            <label class="field-label">
              分类
              <input v-model="form.category" class="cyber-input w-full px-3 py-1.5 text-xs" maxlength="64" required />
            </label>
          </div>
          <label class="field-label">
            规范内容
            <textarea
              v-model="form.content"
              rows="4"
              class="cyber-input w-full px-3 py-2 text-xs"
              maxlength="20000"
              required
            ></textarea>
          </label>
          <button type="submit" class="btn btn-primary btn-sm" :disabled="saving">
            {{ saving ? '写入中...' : '写入知识库' }}
          </button>
        </form>
      </div>
      <div v-else class="surface-card p-4 text-xs text-ink-muted">
        当前为只读角色，可查看和检索发布规范；新增规范需要 operator 及以上角色。
      </div>

      <div class="surface-card p-4">
        <h3 class="mb-3 text-sm font-semibold text-ink-strong">BM25 + 余弦 + RRF 混合检索测试</h3>
        <form class="flex flex-wrap items-end gap-2" @submit.prevent="testSearch">
          <label class="field-label min-w-48 flex-1">
            检索词
            <input
              v-model="query"
              class="cyber-input w-full px-3 py-1.5 text-xs"
              placeholder="输入规范关键词，例如连接池、Kafka 分区或日志级别"
              maxlength="2000"
            />
          </label>
          <button type="submit" class="btn btn-primary btn-sm" :disabled="searching">
            {{ searching ? '检索中...' : '测试检索' }}
          </button>
        </form>
        <div class="mt-3 space-y-2" aria-live="polite">
          <p v-if="!searched" class="text-xs text-ink-subtle">输入规范关键词，查看 BM25、余弦与 RRF 融合分数。</p>
          <p v-else-if="hits.length === 0" class="text-xs text-status-warning">未命中相关规范。</p>
          <div
            v-for="(hit, index) in hits"
            :key="hit.id"
            class="rounded-control border border-line bg-surface-raised p-3"
          >
            <div class="text-xs font-medium text-ink-strong">
              {{ index + 1 }}. [{{ hit.category }}] {{ hit.title }}
              <span
                class="tabular-mono ml-1 rounded border border-line bg-surface px-1.5 py-0.5 text-[10px] text-ink-muted"
              >
                RRF {{ hit.rrf_score }} · BM25 {{ hit.bm25_score }} · Cos {{ hit.cosine_score }}
              </span>
            </div>
            <p class="mt-1 whitespace-pre-wrap break-words text-xs text-ink-muted">{{ hit.content }}</p>
          </div>
        </div>
      </div>
    </div>

    <div class="table-shell">
      <div class="flex items-center justify-between border-b border-line bg-surface-raised px-4 py-2.5">
        <h3 class="text-xs font-semibold text-ink-strong">当前发布规范库条目（{{ docs.length }}）</h3>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="loading" @click="loadDocs">
          {{ loading ? '刷新中...' : '刷新' }}
        </button>
      </div>
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-4 py-2.5">ID</th>
              <th class="px-4 py-2.5">分类</th>
              <th class="px-4 py-2.5">标题</th>
              <th class="px-4 py-2.5">规范内容</th>
              <th class="px-4 py-2.5">创建时间</th>
              <th v-if="auth.isAdmin" class="px-4 py-2.5">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-if="docs.length === 0">
              <td :colspan="auth.isAdmin ? 6 : 5" class="px-4 py-8 text-center text-ink-subtle">
                {{ loading ? '加载中...' : '知识库暂无条目' }}
              </td>
            </tr>
            <tr v-for="doc in docs" :key="doc.id" class="hover:bg-surface-hover/60">
              <td class="tabular-mono px-4 py-2.5 text-ink-subtle">#{{ doc.id }}</td>
              <td class="px-4 py-2.5"><StatusBadge tone="info" :label="doc.category" /></td>
              <td class="px-4 py-2.5 font-medium text-ink-strong">{{ doc.title }}</td>
              <td class="max-w-2xl whitespace-pre-wrap break-words px-4 py-2.5 text-ink">{{ doc.content }}</td>
              <td class="tabular-mono whitespace-nowrap px-4 py-2.5 text-ink-muted">{{ fmtTime(doc.created_at) }}</td>
              <td v-if="auth.isAdmin" class="px-4 py-2.5">
                <button
                  type="button"
                  class="btn btn-danger btn-sm whitespace-nowrap"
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
    </div>
  </div>
</template>
