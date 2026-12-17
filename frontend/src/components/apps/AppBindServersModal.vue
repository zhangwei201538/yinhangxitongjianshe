<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { bindAppServers, type BankEnv, type BoundServerItem } from '@/api/bankPlatform'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  appId: number
  appName: string
  currentServers: BoundServerItem[]
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'saved', servers: BoundServerItem[]): void
}>()

const cmdb = useCmdbStore()
const ui = useUiStore()
const saving = ref(false)
const bindServersState = reactive<Record<number, { selected: boolean; env: BankEnv; role_label: string }>>({})

onMounted(() => {
  for (const srv of props.currentServers) {
    bindServersState[srv.server_id] = {
      selected: true,
      env: srv.env,
      role_label: srv.role_label || '',
    }
  }
  void cmdb.loadAllAssets()
})

function toggleBindServerRow(serverId: number, checked: boolean): void {
  if (!bindServersState[serverId]) {
    bindServersState[serverId] = { selected: checked, env: 'prod', role_label: '' }
  } else {
    bindServersState[serverId].selected = checked
  }
}

async function submitBindServers(): Promise<void> {
  if (saving.value) return
  saving.value = true
  try {
    const payloadServers = Object.entries(bindServersState)
      .filter(([, cfg]) => cfg.selected)
      .map(([srvId, cfg]) => ({
        server_id: Number(srvId),
        env: cfg.env,
        role_label: cfg.role_label.trim(),
      }))
    const updated = await bindAppServers(props.appId, {
      servers: payloadServers,
      replace: true,
    })
    ui.notify(`已同步绑定 ${updated.length} 台 CMDB 服务器节点`, 'success')
    emit('saved', updated)
  } catch (err) {
    ui.notify((err as Error).message || '更新关联服务器失败', 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    title="绑定 / 调整关联 CMDB 服务器节点"
    width-class="max-w-2xl"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <div class="space-y-3 text-ink">
      <p class="text-xs text-ink-muted">勾选需要绑定到「{{ appName }}」的服务器，并指定所在环境与节点角色标签。</p>
      <div class="max-h-72 divide-y divide-line overflow-y-auto rounded-card border border-line">
        <div v-if="cmdb.allAssets.length === 0" class="py-8 text-center text-xs text-ink-subtle">
          暂无可绑定的 CMDB 服务器资产
        </div>
        <div
          v-for="srv in cmdb.allAssets"
          :key="srv.id"
          class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-surface-hover/50"
        >
          <label class="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              :checked="Boolean(bindServersState[srv.id]?.selected)"
              class="accent-brand-600"
              @change="toggleBindServerRow(srv.id, ($event.target as HTMLInputElement).checked)"
            />
            <span class="font-semibold text-ink-strong">{{ srv.hostname }}</span>
            <span class="tabular-mono text-[11px] text-ink-subtle">{{ srv.ip }}</span>
            <span class="text-[11px] text-ink-muted">{{ srv.group_name }}</span>
          </label>
          <div v-if="bindServersState[srv.id]?.selected" class="flex items-center gap-1.5">
            <select v-model="bindServersState[srv.id].env" class="cyber-input px-2 py-1 text-[11px]">
              <option value="dev">DEV</option>
              <option value="preprod">PREPROD</option>
              <option value="prod">PROD</option>
            </select>
            <input
              v-model="bindServersState[srv.id].role_label"
              type="text"
              placeholder="角色标签(如 app-node)"
              class="cyber-input w-32 px-2 py-1 text-[11px]"
            />
          </div>
        </div>
      </div>
    </div>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button
        type="button"
        data-testid="bind-servers-submit-btn"
        class="btn btn-primary btn-sm"
        :disabled="saving"
        @click="submitBindServers"
      >
        {{ saving ? '提交中...' : '保存绑定清单' }}
      </button>
    </template>
  </BaseModal>
</template>
