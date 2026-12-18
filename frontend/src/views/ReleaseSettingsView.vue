<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '@/api/client'
import PageHeader from '@/components/PageHeader.vue'
import { useUiStore } from '@/stores/ui'
import type { ReleaseSettings } from '@/api/releaseTypes'

const ui = useUiStore()

const loading = ref(false)
const saving = ref(false)
const keySet = ref(false)
const newKey = ref('')
const clearKey = ref(false)
const form = reactive({
  llm_mode: 'mock',
  llm_base_url: '',
  llm_model: '',
  llm_temperature: '0.1',
  llm_timeout: '30',
  llm_max_steps: '6',
})

async function loadSettings(): Promise<void> {
  loading.value = true
  try {
    const data = await api.get<{ settings: ReleaseSettings }>('/release-audit/settings')
    const s = data.settings
    form.llm_mode = s.llm_mode || 'mock'
    form.llm_base_url = s.llm_base_url || ''
    form.llm_model = s.llm_model || ''
    form.llm_temperature = s.llm_temperature || '0.1'
    form.llm_timeout = s.llm_timeout || '30'
    form.llm_max_steps = s.llm_max_steps || '6'
    keySet.value = Boolean(s.llm_api_key_set)
    newKey.value = ''
    clearKey.value = false
  } catch (error) {
    form.llm_base_url = ''
    form.llm_model = ''
    ui.notify((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

async function saveSettings(): Promise<void> {
  if (saving.value) return
  if (!form.llm_base_url.trim() || !form.llm_model.trim()) {
    ui.notify('API Base URL 和模型名称不能为空', 'warning')
    return
  }
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      llm_mode: form.llm_mode,
      llm_base_url: form.llm_base_url.trim(),
      llm_model: form.llm_model.trim(),
      llm_temperature: form.llm_temperature,
      llm_timeout: form.llm_timeout,
      llm_max_steps: form.llm_max_steps,
    }
    if (clearKey.value) payload.clear_llm_api_key = true
    else if (newKey.value.trim()) payload.llm_api_key = newKey.value.trim()
    await api.post('/release-audit/settings', payload)
    ui.notify('发布审核 LLM 配置已保存', 'success')
    await loadSettings()
  } catch (error) {
    form.llm_base_url = ''
    form.llm_model = ''
    ui.notify((error as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

void loadSettings()
</script>

<template>
  <section class="page-shell">
    <PageHeader title="审核设置" description="发布审核模块的 OpenAI 兼容大模型接入配置（仅 admin 可见）。" />

    <div class="surface-card max-w-4xl rounded-card p-6">
      <div class="info-callout mb-5">
        安全约束：API Key 不会由接口回传；页面留空表示保持已保存的 Key。真实大模型只能提升风险等级， PASS/WARN/BLOCK
        的确定性底线由系统策略负责；未配置 Key 时自动使用本地确定性审核。
      </div>
      <form class="space-y-0" @submit.prevent="saveSettings">
        <div class="settings-section">
          <div class="section-header">
            <div>
              <h3 class="section-title">运行模式</h3>
              <p class="section-caption">本地确定性模式不受外部服务影响；真实模式仅用于补充研判。</p>
            </div>
          </div>
          <label class="field-label max-w-md">
            运行模式
            <select v-model="form.llm_mode" class="field-input w-full px-3 py-2 text-sm" :disabled="loading">
              <option value="mock">本地确定性模式（不调用外部大模型）</option>
              <option value="openai_compatible">真实大模型辅助模式（只作补充研判）</option>
            </select>
          </label>
        </div>

        <div class="settings-section">
          <div class="section-header">
            <div>
              <h3 class="section-title">模型连接</h3>
              <p class="section-caption">API Key 只写不读；页面不会回显已保存的完整 Key。</p>
            </div>
          </div>
          <div class="grid gap-4 md:grid-cols-2">
            <label class="field-label md:col-span-2">
              API Base URL
              <input
                v-model="form.llm_base_url"
                class="field-input w-full px-3 py-2 text-sm"
                placeholder="填写内网模型服务地址"
                autocomplete="off"
                maxlength="2048"
                required
              />
              <span class="field-hint">对外地址必须 HTTPS；仅 localhost / 127.0.0.1 / ::1 调试可使用 HTTP。</span>
            </label>
            <label class="field-label">
              模型名称
              <input
                v-model="form.llm_model"
                class="field-input w-full px-3 py-2 text-sm"
                placeholder="填写内网模型名称"
                maxlength="128"
                required
              />
            </label>
            <label class="field-label">
              API Key
              <input
                v-model="newKey"
                type="password"
                class="field-input w-full px-3 py-2 text-sm"
                :placeholder="keySet ? '已配置，留空保持不变' : '未配置'"
                autocomplete="new-password"
                maxlength="512"
              />
            </label>
          </div>
          <div class="mt-3 flex flex-wrap items-center gap-3 text-xs text-ink-muted">
            <span>{{ keySet ? '当前已保存 API Key（不会回显）' : '当前未保存 API Key' }}</span>
            <label class="inline-flex items-center gap-1.5">
              <input v-model="clearKey" type="checkbox" class="h-4 w-4" />
              清除已保存的 API Key
            </label>
          </div>
        </div>

        <div class="settings-section">
          <div class="section-header">
            <div>
              <h3 class="section-title">推理参数</h3>
              <p class="section-caption">控制采样随机性、API 调用超时和工具核对的最大步数。</p>
            </div>
          </div>
          <div class="grid gap-4 sm:grid-cols-3">
            <label class="field-label">
              Temperature（0.0 ~ 2.0）
              <input
                v-model="form.llm_temperature"
                type="number"
                min="0"
                max="2"
                step="0.1"
                class="field-input w-full px-3 py-2 text-sm"
              />
            </label>
            <label class="field-label">
              API 超时（5 ~ 120 秒）
              <input
                v-model="form.llm_timeout"
                type="number"
                min="5"
                max="120"
                step="1"
                class="field-input w-full px-3 py-2 text-sm"
              />
            </label>
            <label class="field-label">
              最大工具步数（1 ~ 12）
              <input
                v-model="form.llm_max_steps"
                type="number"
                min="1"
                max="12"
                step="1"
                class="field-input w-full px-3 py-2 text-sm"
              />
            </label>
          </div>
        </div>

        <div class="action-bar">
          <button type="submit" class="btn btn-primary px-5 py-2.5 text-sm" :disabled="saving || loading">
            {{ saving ? '保存中...' : '保存配置' }}
          </button>
          <button type="button" class="btn btn-secondary" :disabled="loading" @click="loadSettings">重新加载</button>
          <span v-if="loading" class="text-xs text-ink-subtle">配置加载中...</span>
        </div>
      </form>
    </div>
  </section>
</template>
