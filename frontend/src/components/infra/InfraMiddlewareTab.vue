<script setup lang="ts">
import type { MiddlewareParam } from '@/api/infraOps'
import { fmtInfraTime, RISK_LABEL } from '@/utils/infraFormat'

defineProps<{
  params: MiddlewareParam[]
  filteredParams: MiddlewareParam[]
  componentOptions: string[]
  canWrite: boolean
  isAdmin: boolean
  loading: boolean
  clusterNameById: (id: number) => string
}>()

const paramFilters = defineModel<{ component: string; env: string }>('paramFilters', { required: true })

const emit = defineEmits<{
  edit: [param: MiddlewareParam]
  remove: [param: MiddlewareParam]
}>()
</script>

<template>
  <section class="bank-card">
    <div class="bank-card-head">
      <h2>中间件参数清单</h2>
      <span class="bank-card-meta">匹配 {{ filteredParams.length }} 项 / 共 {{ params.length }} 项</span>
    </div>
    <div class="bank-toolbar">
      <select v-model="paramFilters.component" class="bank-select" aria-label="中间件组件筛选">
        <option value="">全部组件</option>
        <option v-for="comp in componentOptions" :key="comp" :value="comp">{{ comp }}</option>
      </select>
      <select v-model="paramFilters.env" class="bank-select" aria-label="参数环境筛选">
        <option value="">全部环境</option>
        <option value="生产">生产</option>
        <option value="预发">预发</option>
        <option value="灾备">灾备</option>
        <option value="开发">开发</option>
      </select>
      <span class="bank-field-note">修改参数值将记录变更前后值与操作人，写入 INFRA 审计模块。</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>中间件 / 实例</th>
            <th>环境</th>
            <th>参数键</th>
            <th>参数值</th>
            <th>风险等级</th>
            <th>说明</th>
            <th>最近更新</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="param in filteredParams" :key="param.id">
            <td>
              <span class="bank-cell-main">{{ param.component }}</span><span class="bank-cell-sub"
                >{{ param.instance || '默认实例' }} · {{ clusterNameById(param.cluster_id) }}</span
              >
            </td>
            <td>{{ param.env }}</td>
            <td>
              <span class="bank-mono">{{ param.param_key }}</span>
            </td>
            <td>
              <span class="bank-strong bank-mono">{{ param.param_value }}</span><span
                v-if="param.unit"
                class="bank-cell-sub"
                >{{ param.unit }}</span
              >
            </td>
            <td>
              <span class="bank-badge" :class="`is-${RISK_LABEL[param.risk_level]?.tone || 'neutral'}`">{{
                RISK_LABEL[param.risk_level]?.label || param.risk_level
              }}</span>
            </td>
            <td>{{ param.description || '—' }}</td>
            <td class="is-nowrap">
              {{ param.updated_by || '—' }}<span class="bank-cell-sub">{{ fmtInfraTime(param.updated_at) }}</span>
            </td>
            <td>
              <div class="bank-actions-cell">
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('edit', param)">修改</button>
                <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="emit('remove', param)">
                  删除
                </button>
                <span v-if="!canWrite" class="bank-muted">只读</span>
              </div>
            </td>
          </tr>
          <tr v-if="!filteredParams.length">
            <td colspan="8">
              <div class="bank-empty">{{ loading ? '加载中…' : '暂无中间件参数配置。' }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
