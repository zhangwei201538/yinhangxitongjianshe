<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { api } from '@/api/client'
import type { Asset } from '@/api/types'
import { isValidHostname, isValidIpOrHostname, isValidPort, isValidTagList } from '@/utils/validation'

const props = defineProps<{ asset: Asset | null; canLocal: boolean }>()
const emit = defineEmits<{ (event: 'close'): void; (event: 'saved'): void }>()

const editing = computed(() => props.asset !== null)
const localEditBlocked = computed(() => editing.value && props.asset?.auth_type === 'local' && !props.canLocal)
const saving = ref(false)
const serverError = ref('')

const form = reactive({
  hostname: props.asset?.hostname ?? '',
  ip: props.asset?.ip ?? '',
  port: props.asset?.port ?? 22,
  ssh_user: props.asset?.ssh_user ?? 'root',
  auth_type: props.asset?.auth_type ?? 'simulated',
  ssh_password: '',
  ssh_key: '',
  group_name: props.asset?.group_name ?? '未分组',
  region: props.asset?.region ?? '',
  os_info: props.asset?.os_info ?? '',
  cpu_cores: props.asset?.cpu_cores ?? 0,
  memory_gb: props.asset?.memory_gb ?? 0,
  disk_gb: props.asset?.disk_gb ?? 0,
  tagsText: (props.asset?.tags ?? []).join(','),
  description: props.asset?.description ?? '',
})

const errors = reactive<Record<string, string>>({})

function validate(): boolean {
  errors.hostname = isValidHostname(form.hostname.trim()) ? '' : '请输入合法主机名（字母/数字/._-，≤253字符）'
  errors.ip = isValidIpOrHostname(form.ip.trim()) ? '' : '请输入合法 IPv4/IPv6 或主机名'
  errors.port = isValidPort(form.port) ? '' : '端口必须是 1-65535 的整数'
  errors.ssh_user = form.ssh_user.trim() ? '' : '请输入 SSH 用户名'
  // 真实主机必须提供对应凭据；simulated 由后端仿真，不需要 SSH 凭据。
  errors.ssh_password =
    form.auth_type === 'password' && !editing.value && !form.ssh_password ? '真实 SSH 密码主机必须填写密码' : ''
  errors.ssh_key =
    form.auth_type === 'key' && !editing.value && !form.ssh_key.trim() ? 'SSH 私钥主机必须填写私钥 PEM' : ''
  errors.cpu_cores =
    Number.isInteger(Number(form.cpu_cores)) && Number(form.cpu_cores) >= 0 ? '' : 'CPU 核数必须是 ≥0 的整数'
  errors.memory_gb = Number(form.memory_gb) >= 0 ? '' : '内存不能为负数（0 表示未知/待自动采集）'
  errors.disk_gb = Number(form.disk_gb) >= 0 ? '' : '磁盘不能为负数（0 表示未知/待自动采集）'
  errors.tagsText = isValidTagList(form.tagsText) ? '' : '单个标签长度不能超过 64 字符'
  return !Object.values(errors).some(Boolean)
}

async function save(): Promise<void> {
  serverError.value = ''
  if (!validate() || saving.value || localEditBlocked.value) return
  saving.value = true
  const payload: Record<string, unknown> = {
    hostname: form.hostname.trim(),
    ip: form.ip.trim(),
    port: Number(form.port),
    ssh_user: form.ssh_user.trim(),
    auth_type: form.auth_type,
    ssh_password: form.ssh_password,
    ssh_key: form.ssh_key,
    group_name: form.group_name.trim(),
    region: form.region.trim(),
    os_info: form.os_info.trim(),
    cpu_cores: Number(form.cpu_cores),
    memory_gb: Number(form.memory_gb),
    disk_gb: Number(form.disk_gb),
    tags: form.tagsText
      .split(',')
      .map((tag) => tag.trim())
      .filter(Boolean),
    description: form.description,
  }
  if (editing.value) {
    if (!form.ssh_password) delete payload.ssh_password
    if (!form.ssh_key) delete payload.ssh_key
  }
  try {
    if (editing.value && props.asset) {
      await api.put(`/cmdb/assets/${props.asset.id}`, payload)
    } else {
      await api.post('/cmdb/assets', payload)
    }
    emit('saved')
  } catch (error) {
    serverError.value = (error as Error).message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :title="editing ? '编辑服务器资产' : '纳管新服务器节点'"
    width-class="max-w-xl"
    :close-on-overlay="false"
    focus-selector="input"
    @close="emit('close')"
  >
    <form id="asset-form" class="grid grid-cols-1 gap-3 sm:grid-cols-2" @submit.prevent="save">
      <div
        v-if="serverError"
        role="alert"
        class="col-span-1 rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-status-danger sm:col-span-2"
      >
        {{ serverError }}
      </div>
      <div
        v-if="localEditBlocked"
        class="col-span-1 rounded-control border border-status-warning/40 bg-amber-500/10 px-3 py-2 text-status-warning sm:col-span-2"
      >
        本机管控资产 (local) 仅 admin 可编辑。
      </div>
      <div>
        <label class="text-ink-muted" for="asset-hostname">主机名 *</label>
        <input
          id="asset-hostname"
          v-model.trim="form.hostname"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="web-node-01"
          :aria-invalid="Boolean(errors.hostname)"
          :aria-describedby="errors.hostname ? 'asset-hostname-error' : undefined"
        />
        <p v-if="errors.hostname" id="asset-hostname-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.hostname }}
        </p>
      </div>
      <div>
        <label class="text-ink-muted" for="asset-ip">IP 地址 / 域名 *</label>
        <input
          id="asset-ip"
          v-model.trim="form.ip"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="10.0.1.10"
          :aria-invalid="Boolean(errors.ip)"
          :aria-describedby="errors.ip ? 'asset-ip-error' : undefined"
        />
        <p v-if="errors.ip" id="asset-ip-error" role="alert" class="mt-1 text-status-danger">{{ errors.ip }}</p>
      </div>
      <div>
        <label class="text-ink-muted" for="asset-port">SSH 端口</label>
        <input
          id="asset-port"
          v-model.number="form.port"
          type="number"
          min="1"
          max="65535"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.port)"
          :aria-describedby="errors.port ? 'asset-port-error' : undefined"
        />
        <p v-if="errors.port" id="asset-port-error" role="alert" class="mt-1 text-status-danger">{{ errors.port }}</p>
      </div>
      <div>
        <label class="text-ink-muted" for="asset-auth">接入模式</label>
        <select id="asset-auth" v-model="form.auth_type" class="cyber-input mt-1 w-full rounded-control px-3 py-2">
          <option value="simulated">集群仿真节点 (simulated)</option>
          <option value="password">真实 SSH 密码 (password)</option>
          <option value="key">真实 SSH 私钥 (key)</option>
          <option value="local" :disabled="!props.canLocal">本机宿主机 (local · 仅Admin)</option>
        </select>
      </div>
      <div>
        <label class="text-ink-muted" for="asset-group">所属集群分组</label>
        <input
          id="asset-group"
          v-model.trim="form.group_name"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
        />
      </div>
      <div>
        <label class="text-ink-muted" for="asset-region">所在地域</label>
        <input id="asset-region" v-model.trim="form.region" class="cyber-input mt-1 w-full rounded-control px-3 py-2" />
      </div>
      <div class="col-span-1 sm:col-span-2">
        <label class="text-ink-muted" for="asset-os">操作系统 (OS Info)</label>
        <input
          id="asset-os"
          v-model.trim="form.os_info"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="Ubuntu 22.04.4 LTS x86_64 / CentOS 7.9"
        />
      </div>
      <div>
        <label class="text-ink-muted" for="asset-user">SSH 用户名</label>
        <input
          id="asset-user"
          v-model.trim="form.ssh_user"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.ssh_user)"
          :aria-describedby="errors.ssh_user ? 'asset-ssh_user-error' : undefined"
        />
        <p v-if="errors.ssh_user" id="asset-ssh_user-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.ssh_user }}
        </p>
      </div>
      <div v-if="form.auth_type === 'password'">
        <label class="text-ink-muted" for="asset-password"> SSH 密码 {{ editing ? '(留空保持原密码)' : '*' }} </label>
        <input
          id="asset-password"
          v-model="form.ssh_password"
          type="password"
          autocomplete="new-password"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          placeholder="••••••••"
          :aria-invalid="Boolean(errors.ssh_password)"
          :aria-describedby="errors.ssh_password ? 'asset-ssh_password-error' : undefined"
        />
        <p v-if="errors.ssh_password" id="asset-ssh_password-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.ssh_password }}
        </p>
        <p v-else-if="editing" class="mt-1 text-[11px] text-ink-subtle">留空表示保持原密码不变。</p>
      </div>
      <div v-else-if="form.auth_type === 'key'" class="col-span-1 sm:col-span-2">
        <label class="text-ink-muted" for="asset-key">
          SSH 私钥 PEM {{ editing ? '(留空保持原私钥)' : '* (支持 Ed25519/ECDSA/RSA)' }}
        </label>
        <textarea
          id="asset-key"
          v-model="form.ssh_key"
          rows="3"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2 font-mono text-[11px]"
          placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
          :aria-invalid="Boolean(errors.ssh_key)"
          :aria-describedby="errors.ssh_key ? 'asset-ssh_key-error' : undefined"
        ></textarea>
        <p v-if="errors.ssh_key" id="asset-ssh_key-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.ssh_key }}
        </p>
      </div>
      <div v-else-if="form.auth_type === 'simulated'" class="info-callout col-span-1 text-[11px] sm:col-span-2">
        演示模拟节点 (simulated)：遥测数据由后端仿真生成，无需 SSH 凭据，不对应真实主机。
      </div>
      <div>
        <label class="text-ink-muted" for="asset-cpu">CPU 核数（0 = 未知/待自动采集）</label>
        <input
          id="asset-cpu"
          v-model.number="form.cpu_cores"
          type="number"
          min="0"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.cpu_cores)"
          :aria-describedby="errors.cpu_cores ? 'asset-cpu_cores-error' : undefined"
        />
        <p v-if="errors.cpu_cores" id="asset-cpu_cores-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.cpu_cores }}
        </p>
      </div>
      <div>
        <label class="text-ink-muted">内存 (GB) / 磁盘 (GB)</label>
        <div class="mt-1 grid grid-cols-2 gap-2">
          <input
            id="asset-memory_gb"
            v-model.number="form.memory_gb"
            type="number"
            min="0"
            class="cyber-input rounded-control px-2 py-2"
            placeholder="RAM GB（0=未知）"
            aria-label="内存 GB"
            :aria-invalid="Boolean(errors.memory_gb)"
            :aria-describedby="errors.memory_gb ? 'asset-memory_gb-error' : undefined"
          />
          <input
            id="asset-disk_gb"
            v-model.number="form.disk_gb"
            type="number"
            min="0"
            class="cyber-input rounded-control px-2 py-2"
            placeholder="Disk GB（0=未知）"
            aria-label="磁盘 GB"
            :aria-invalid="Boolean(errors.disk_gb)"
            :aria-describedby="errors.disk_gb ? 'asset-disk_gb-error' : undefined"
          />
        </div>
        <p v-if="errors.memory_gb" id="asset-memory_gb-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.memory_gb }}
        </p>
        <p v-if="errors.disk_gb" id="asset-disk_gb-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.disk_gb }}
        </p>
      </div>
      <div class="col-span-1 sm:col-span-2">
        <label class="text-ink-muted" for="asset-tags">多维标签 (逗号分隔)</label>
        <input
          id="asset-tags"
          v-model="form.tagsText"
          class="cyber-input mt-1 w-full rounded-control px-3 py-2"
          :aria-invalid="Boolean(errors.tagsText)"
          :aria-describedby="errors.tagsText ? 'asset-tagsText-error' : undefined"
        />
        <p v-if="errors.tagsText" id="asset-tagsText-error" role="alert" class="mt-1 text-status-danger">
          {{ errors.tagsText }}
        </p>
      </div>
      <div class="col-span-1 sm:col-span-2">
        <label class="text-ink-muted" for="asset-desc">备注说明</label>
        <input id="asset-desc" v-model="form.description" class="cyber-input mt-1 w-full rounded-control px-3 py-2" />
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary" @click="emit('close')">取消</button>
      <button type="submit" form="asset-form" class="btn btn-primary" :disabled="saving || localEditBlocked">
        {{ saving ? '保存中...' : '保存资产' }}
      </button>
    </template>
  </BaseModal>
</template>
