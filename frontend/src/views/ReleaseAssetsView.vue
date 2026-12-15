<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '@/api/client'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'
import type { ReleaseAsset } from '@/api/releaseTypes'

const auth = useAuthStore()
const ui = useUiStore()

const CATEGORIES = [
  ['cmc_etcd', 'CMC / etcd'],
  ['zk', 'Zookeeper'],
  ['kafka', 'Kafka'],
  ['nos', 'NOS 对象存储'],
  ['nas', 'NAS 共享挂载'],
  ['slb', 'SLB 负载均衡'],
  ['f5', 'F5 负载均衡'],
  ['domain', '域名解析'],
] as const

const filters = reactive({ category: '', service: '', release_date: '' })
const assets = ref<ReleaseAsset[]>([])
const loading = ref(false)
const saving = ref(false)
const editingId = ref<number | null>(null)
const formOpen = ref(false)
const busyId = ref<number | null>(null)
const form = reactive({
  category: 'cmc_etcd',
  service_name: 'payment-core',
  release_date: '',
  item_key: '',
  item_value: '',
  status: 'healthy',
})

function resetForm(): void {
  editingId.value = null
  formOpen.value = false
  form.item_key = ''
  form.item_value = ''
  form.status = 'healthy'
}

function openCreate(): void {
  resetForm()
  formOpen.value = true
}

function statusClass(status: string): 'success' | 'warning' | 'danger' {
  if (status === 'healthy') return 'success'
  if (status === 'warning') return 'warning'
  return 'danger'
}

async function loadAssets(): Promise<void> {
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (filters.category) params.set('category', filters.category)
    if (filters.service.trim()) params.set('service_name', filters.service.trim())
    if (filters.release_date) params.set('release_date', filters.release_date)
    const query = params.toString()
    const data = await api.get<{ items: ReleaseAsset[] }>(`/release-audit/assets${query ? `?${query}` : ''}`)
    assets.value = data.items
    if (!form.release_date && data.items.length > 0) {
      form.release_date = data.items[0].release_date || ''
    }
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

function editAsset(asset: ReleaseAsset): void {
  editingId.value = asset.id
  formOpen.value = true
  form.category = asset.category
  form.service_name = asset.service_name
  form.release_date = asset.release_date || ''
  form.item_key = asset.item_key
  form.item_value = asset.item_value
  form.status = asset.status
}

async function saveAsset(): Promise<void> {
  if (saving.value) return
  if (!form.service_name.trim() || !form.release_date || !form.item_key.trim() || !form.item_value.trim()) {
    ui.notify('应用、投产日期、配置键和值均不能为空', 'warning')
    return
  }
  saving.value = true
  try {
    const payload = {
      category: form.category,
      service_name: form.service_name.trim(),
      release_date: form.release_date,
      item_key: form.item_key.trim(),
      item_value: form.item_value.trim(),
      status: form.status,
      ...(editingId.value !== null ? { id: editingId.value } : {}),
    }
    await api.post('/release-audit/assets', payload)
    ui.notify(editingId.value !== null ? '发布环境资产已更新' : '发布环境资产已保存', 'success')
    resetForm()
    await loadAssets()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

async function deleteAsset(asset: ReleaseAsset): Promise<void> {
  if (busyId.value !== null) return
  const ok = await ui.confirmDialog({
    title: '删除发布环境资产',
    message: `确认删除 ${asset.service_name} / ${asset.category} / ${asset.item_key}？该操作不可撤销。`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  busyId.value = asset.id
  try {
    await api.del(`/release-audit/assets/${asset.id}`)
    if (editingId.value === asset.id) resetForm()
    ui.notify('发布环境资产已删除', 'success')
    await loadAssets()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    busyId.value = null
  }
}

void loadAssets()
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="发布环境资产"
      description="CMC/etcd、ZooKeeper、Kafka、存储、负载均衡与域名配置；按应用与投产日期分别纳管和审核。"
    >
      <template #actions>
        <span class="text-xs text-slate-400">共 {{ assets.length }} 条</span>
        <button v-if="auth.isOperator" type="button" class="btn btn-primary" @click="openCreate">新增资产</button>
      </template>
    </PageHeader>

    <div class="glass-card flex flex-wrap items-end gap-3 rounded-xl p-4">
      <label class="text-xs text-slate-400">
        分类
        <select v-model="filters.category" class="cyber-input mt-1 block rounded-lg px-3 py-1.5 text-xs" @change="loadAssets">
          <option value="">全部分类</option>
          <option v-for="[value, label] in CATEGORIES" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <label class="text-xs text-slate-400">
        应用
        <input
          v-model="filters.service"
          class="cyber-input mt-1 block w-52 rounded-lg px-3 py-1.5 text-xs"
          placeholder="如 payment-core"
          maxlength="128"
          @keyup.enter="loadAssets"
        />
      </label>
      <label class="text-xs text-slate-400">
        投产日期
        <input
          v-model="filters.release_date"
          type="date"
          class="cyber-input mt-1 block rounded-lg px-3 py-1.5 text-xs"
          @change="loadAssets"
        />
      </label>
      <button type="button" class="btn btn-primary" :disabled="loading" @click="loadAssets">
        {{ loading ? '查询中...' : '查询' }}
      </button>
      <button type="button" class="btn btn-ghost" @click="filters.category = ''; filters.service = ''; filters.release_date = ''; loadAssets()">
        重置筛选
      </button>
    </div>

    <div v-if="auth.isOperator && formOpen" class="glass-card rounded-xl p-5">
      <div class="section-header">
        <div>
          <h3 class="section-title">{{ editingId !== null ? `编辑资产记录 #${editingId}` : '新增测试环境生效配置' }}</h3>
          <p class="section-caption">资产身份由“分类 + 应用 + 投产日期 + 配置键”共同确定。</p>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" @click="resetForm">收起</button>
      </div>
      <form class="grid gap-3 md:grid-cols-2 xl:grid-cols-7" @submit.prevent="saveAsset">
        <label class="text-xs text-slate-400">
          分类
          <select v-model="form.category" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm">
            <option v-for="[value, label] in CATEGORIES" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="text-xs text-slate-400">
          应用
          <input v-model="form.service_name" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" maxlength="128" required />
        </label>
        <label class="text-xs text-slate-400">
          投产日期
          <input v-model="form.release_date" type="date" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" required />
        </label>
        <label class="text-xs text-slate-400 xl:col-span-2">
          配置键 / 资源项
          <input v-model="form.item_key" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" placeholder="如 db.pool.max_connections" maxlength="256" required />
        </label>
        <label class="text-xs text-slate-400">
          生效值
          <input v-model="form.item_value" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm" maxlength="4096" required />
        </label>
        <label class="text-xs text-slate-400">
          状态
          <select v-model="form.status" class="cyber-input mt-1 w-full rounded-lg px-3 py-2 text-sm">
            <option value="healthy">healthy</option>
            <option value="warning">warning</option>
            <option value="down">down</option>
          </select>
        </label>
        <div class="flex items-center gap-2 md:col-span-2 xl:col-span-7">
          <button type="submit" class="btn btn-primary" :disabled="saving">
            {{ saving ? '保存中...' : (editingId !== null ? '保存修改' : '保存生效') }}
          </button>
          <button v-if="editingId !== null" type="button" class="btn btn-secondary" @click="resetForm">
            取消编辑
          </button>
          <span class="text-[11px] text-slate-500">编辑时可修改身份字段；若目标身份已存在会被后端拒绝。</span>
        </div>
      </form>
    </div>

    <div class="table-shell">
      <table class="w-full text-left text-xs">
        <thead class="border-b border-brand-500/20 bg-slate-900/50 text-slate-400">
          <tr>
            <th class="px-4 py-3">分类</th>
            <th class="px-4 py-3">应用 / 投产日期</th>
            <th class="px-4 py-3">配置键 / 资源项</th>
            <th class="px-4 py-3">测试环境实际值</th>
            <th class="px-4 py-3">状态</th>
            <th class="px-4 py-3">更新时间</th>
            <th v-if="auth.isOperator" class="px-4 py-3">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/70">
          <tr v-if="assets.length === 0">
            <td :colspan="auth.isOperator ? 7 : 6" class="px-4 py-10 text-center text-slate-400">
              {{ loading ? '加载中...' : '当前条件下没有发布环境资产' }}
            </td>
          </tr>
          <tr v-for="asset in assets" :key="asset.id" class="hover:bg-brand-500/5">
            <td class="px-4 py-2.5"><span class="rounded bg-brand-500/10 px-1.5 py-0.5 font-mono text-[10px] text-brand-200">{{ asset.category }}</span></td>
            <td class="px-4 py-2.5">
              <div class="text-slate-200">{{ asset.service_name }}</div>
              <div class="mt-0.5 font-mono text-[11px] text-slate-500">{{ asset.release_date || '未指定日期' }}</div>
            </td>
            <td class="max-w-xs break-all px-4 py-2.5"><code class="text-slate-200">{{ asset.item_key }}</code></td>
            <td class="max-w-md break-all px-4 py-2.5"><code class="text-slate-300">{{ asset.item_value }}</code></td>
            <td class="px-4 py-2.5">
              <StatusBadge :tone="statusClass(asset.status)" :label="asset.status" />
            </td>
            <td class="whitespace-nowrap px-4 py-2.5 font-mono text-slate-400">{{ fmtTime(asset.updated_at) }}</td>
            <td v-if="auth.isOperator" class="whitespace-nowrap px-4 py-2.5">
              <button type="button" class="btn btn-secondary btn-sm" @click="editAsset(asset)">编辑</button>
              <button
                v-if="auth.isAdmin"
                type="button"
                class="btn btn-danger btn-sm ml-1"
                :disabled="busyId === asset.id"
                @click="deleteAsset(asset)"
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
