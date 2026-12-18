<script setup lang="ts">
import { computed } from 'vue'
import { ShieldCheck, SlidersHorizontal, X } from '@lucide/vue'
import type { StepCatalogItem, StepDraft } from '@/components/pipeline/pipelineTypes'

const props = defineProps<{
  step: StepDraft
  catalogMeta?: StepCatalogItem
  isGate: boolean
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'update:step', next: StepDraft): void
}>()

const allowedConfigKeys = computed(() => props.catalogMeta?.allowed_config_keys ?? null)

function showConfigKey(key: string): boolean {
  if (!allowedConfigKeys.value || allowedConfigKeys.value.length === 0) return true
  return allowedConfigKeys.value.includes(key)
}

function updateName(value: string): void {
  emit('update:step', { ...props.step, step_name: value })
}

function updateConfig(key: string, value: unknown): void {
  emit('update:step', {
    ...props.step,
    config: {
      ...props.step.config,
      [key]: value,
    },
  })
}

function stringVal(key: string): string {
  const val = props.step.config[key]
  return val === undefined || val === null ? '' : String(val)
}

function numberOrEmpty(raw: string): number | undefined {
  if (!raw.trim()) return undefined
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : undefined
}
</script>

<template>
  <aside data-testid="pipeline-step-drawer" class="surface-card flex flex-col gap-3 p-4 xl:col-span-4">
    <div class="flex items-center justify-between border-b border-line pb-2.5">
      <div class="flex items-center gap-1.5">
        <SlidersHorizontal class="h-4 w-4 text-ink-brand" />
        <h3 class="text-xs font-semibold text-ink-strong">步骤参数配置</h3>
      </div>
      <button
        type="button"
        class="rounded p-1 text-ink-subtle hover:bg-surface-hover"
        aria-label="关闭步骤配置抽屉"
        @click="emit('close')"
      >
        <X class="h-3.5 w-3.5" />
      </button>
    </div>

    <div class="rounded-control border border-line bg-surface-raised px-3 py-2 text-[11px]">
      <div class="font-semibold text-ink-strong">
        {{ catalogMeta?.label || step.step_type }}
      </div>
      <div class="mt-0.5 text-ink-subtle">
        {{ catalogMeta?.description }}
      </div>
    </div>

    <div>
      <label class="mb-1 block text-xs font-medium text-ink-muted">步骤显示名称 *</label>
      <input
        :value="step.step_name"
        type="text"
        data-testid="step-name-input"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @input="updateName(($event.target as HTMLInputElement).value)"
      />
    </div>

    <!-- Dynamic form fields per step_type -->
    <div v-if="step.step_type === 'git_build' && showConfigKey('build_tool')">
      <label class="mb-1 block text-xs font-medium text-ink-muted">构建工具 (Build Tool)</label>
      <select
        :value="stringVal('build_tool')"
        data-testid="step-config-build-tool"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @change="updateConfig('build_tool', ($event.target as HTMLSelectElement).value)"
      >
        <option value="docker">Docker / OCI 容器镜像</option>
        <option value="tarball">Tarball 程序包介质</option>
        <option value="maven">Maven Java 构建</option>
        <option value="gradle">Gradle 构建</option>
      </select>
    </div>

    <div v-if="step.step_type === 'promote_image' && showConfigKey('source_env')">
      <label class="mb-1 block text-xs font-medium text-ink-muted">源镜像环境</label>
      <select
        :value="stringVal('source_env')"
        data-testid="step-config-source-env"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @change="updateConfig('source_env', ($event.target as HTMLSelectElement).value)"
      >
        <option value="dev">dev（开发环境）</option>
        <option value="preprod">preprod（模拟生产）</option>
      </select>
    </div>

    <div
      v-if="
        [
          'push_dev_image',
          'ai_doc_audit',
          'promote_image',
          'qa_verify_and_freeze',
          'ops_approval',
          'paas_or_batch_deploy',
        ].includes(step.step_type) && showConfigKey('target_env')
      "
    >
      <label class="mb-1 block text-xs font-medium text-ink-muted">目标环境</label>
      <select
        :value="stringVal('target_env')"
        data-testid="step-config-target-env"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @change="updateConfig('target_env', ($event.target as HTMLSelectElement).value)"
      >
        <option value="dev">dev（开发环境）</option>
        <option value="preprod">preprod（模拟生产）</option>
        <option value="prod">prod（生产受控）</option>
      </select>
    </div>

    <div v-if="step.step_type === 'paas_or_batch_deploy' && showConfigKey('deploy_mode')">
      <label class="mb-1 block text-xs font-medium text-ink-muted">部署执行方式</label>
      <select
        :value="stringVal('deploy_mode')"
        data-testid="step-config-deploy-mode"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @change="updateConfig('deploy_mode', ($event.target as HTMLSelectElement).value)"
      >
        <option value="paas_rolling">PaaS 容器滚动发布</option>
        <option value="batch_ssh">传统虚机 / 批量 SSH 分批升级</option>
      </select>
    </div>

    <template v-if="step.step_type === 'publish_announcement'">
      <div v-if="showConfigKey('env')">
        <label class="mb-1 block text-xs font-medium text-ink-muted">公告环境范围</label>
        <select
          :value="stringVal('env')"
          data-testid="step-config-env"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          @change="updateConfig('env', ($event.target as HTMLSelectElement).value)"
        >
          <option value="prod">prod（生产环境）</option>
          <option value="preprod">preprod（模拟生产）</option>
          <option value="dev">dev（开发环境）</option>
        </select>
      </div>
      <div v-if="showConfigKey('severity')">
        <label class="mb-1 block text-xs font-medium text-ink-muted">公告级别</label>
        <select
          :value="stringVal('severity')"
          data-testid="step-config-severity"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          @change="updateConfig('severity', ($event.target as HTMLSelectElement).value)"
        >
          <option value="info">普通通知 (info)</option>
          <option value="warning">变更预警 (warning)</option>
          <option value="critical">重要应急 (critical)</option>
        </select>
      </div>
    </template>

    <label
      v-if="['git_build', 'paas_or_batch_deploy'].includes(step.step_type) && showConfigKey('hotfix')"
      class="flex items-center gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-xs text-ink"
    >
      <input
        :checked="Boolean(step.config.hotfix)"
        type="checkbox"
        data-testid="step-config-hotfix"
        class="accent-brand-600"
        @change="updateConfig('hotfix', ($event.target as HTMLInputElement).checked)"
      />
      <span>启用紧急热修复快速通道标识</span>
    </label>

    <!-- Extended Standard Step Controls (Execution Governance) -->
    <div class="grid grid-cols-1 gap-2.5 border-t border-line pt-2.5 sm:grid-cols-2">
      <div v-if="showConfigKey('timeout_seconds')">
        <label class="mb-1 block text-[11px] font-medium text-ink-muted">超时阈值 (秒)</label>
        <input
          :value="stringVal('timeout_seconds')"
          type="number"
          min="30"
          max="7200"
          data-testid="step-config-timeout"
          placeholder="默认 600"
          class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
          @input="updateConfig('timeout_seconds', numberOrEmpty(($event.target as HTMLInputElement).value))"
        />
      </div>
      <div v-if="showConfigKey('on_failure')">
        <label class="mb-1 block text-[11px] font-medium text-ink-muted">失败行为</label>
        <select
          :value="stringVal('on_failure') || 'block'"
          data-testid="step-config-on-failure"
          class="cyber-input w-full px-2.5 py-1.5 text-xs"
          @change="updateConfig('on_failure', ($event.target as HTMLSelectElement).value)"
        >
          <option value="block">阻断终止 (block)</option>
          <option value="rollback">触发回滚 (rollback)</option>
          <option value="continue">告警并继续 (continue)</option>
        </select>
      </div>
      <div v-if="showConfigKey('variable_scope')">
        <label class="mb-1 block text-[11px] font-medium text-ink-muted">变量注入作用域</label>
        <select
          :value="stringVal('variable_scope') || 'env'"
          data-testid="step-config-var-scope"
          class="cyber-input w-full px-2.5 py-1.5 text-xs"
          @change="updateConfig('variable_scope', ($event.target as HTMLSelectElement).value)"
        >
          <option value="env">环境基线 (env)</option>
          <option value="version">发布版本 (version)</option>
        </select>
      </div>
      <div v-if="showConfigKey('target_node_group')">
        <label class="mb-1 block text-[11px] font-medium text-ink-muted">目标节点组 / 批次</label>
        <input
          :value="stringVal('target_node_group')"
          type="text"
          data-testid="step-config-node-group"
          placeholder="如 prod-g1 / all"
          class="cyber-input w-full px-2.5 py-1.5 text-xs"
          @input="updateConfig('target_node_group', ($event.target as HTMLInputElement).value)"
        />
      </div>
      <div v-if="showConfigKey('batch_ratio')">
        <label class="mb-1 block text-[11px] font-medium text-ink-muted">分批灰度比例 (%)</label>
        <input
          :value="stringVal('batch_ratio')"
          type="number"
          min="10"
          max="100"
          step="10"
          data-testid="step-config-batch-ratio"
          placeholder="100"
          class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
          @input="updateConfig('batch_ratio', numberOrEmpty(($event.target as HTMLInputElement).value))"
        />
      </div>
      <div v-if="showConfigKey('health_check_port')">
        <label class="mb-1 block text-[11px] font-medium text-ink-muted">健康检查端口</label>
        <input
          :value="stringVal('health_check_port')"
          type="number"
          min="1"
          max="65535"
          data-testid="step-config-health-port"
          placeholder="8080"
          class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
          @input="updateConfig('health_check_port', numberOrEmpty(($event.target as HTMLInputElement).value))"
        />
      </div>
    </div>

    <div v-if="showConfigKey('health_check_path')">
      <label class="mb-1 block text-[11px] font-medium text-ink-muted">健康检查端点 (Health Check)</label>
      <input
        :value="stringVal('health_check_path')"
        type="text"
        data-testid="step-config-health-path"
        placeholder="/actuator/health"
        class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
        @input="updateConfig('health_check_path', ($event.target as HTMLInputElement).value)"
      />
    </div>

    <label
      v-if="showConfigKey('is_blocking')"
      class="flex items-center gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-xs text-ink"
    >
      <input
        :checked="step.config.is_blocking !== false"
        type="checkbox"
        data-testid="step-config-is-blocking"
        class="accent-brand-600"
        @change="updateConfig('is_blocking', ($event.target as HTMLInputElement).checked)"
      />
      <span>强阻断：该步骤未通过时立即拦截后续发布流程</span>
    </label>

    <label
      v-if="showConfigKey('auto_rollback')"
      class="flex items-center gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-xs text-ink"
    >
      <input
        :checked="Boolean(step.config.auto_rollback)"
        type="checkbox"
        data-testid="step-config-auto-rollback"
        class="accent-brand-600"
        @change="updateConfig('auto_rollback', ($event.target as HTMLInputElement).checked)"
      />
      <span>步骤异常或探针失败时自动触发回滚保护</span>
    </label>

    <div v-if="isGate" class="info-callout text-[11px]">
      <ShieldCheck class="mr-1 inline h-3.5 w-3.5" />
      该步骤受同单三权分立 (SoD) 强约束：提交人、测试签核人、运维审批人必须为不同人员。
    </div>
  </aside>
</template>
