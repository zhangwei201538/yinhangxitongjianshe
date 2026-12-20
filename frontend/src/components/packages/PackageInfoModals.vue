<script setup lang="ts">
import { CheckCircle2, ExternalLink } from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import type { SoftwarePackageItem } from '@/api/bankPlatform'
import { fmtTime } from '@/utils/time'

export interface ExternalDownloadInfo {
  id: number
  name: string
  version: string
  os_arch: string
  download_url: string
  sha256: string
  file_size: number
}

export interface DownloadLogRow {
  id: number
  package_id: number
  user_id: number | null
  username: string
  client_ip: string
  downloaded_at: string | null
}

defineProps<{
  externalDownloadInfo: ExternalDownloadInfo | null
  auditModalPkg: SoftwarePackageItem | null
  auditLogs: DownloadLogRow[]
  loadingAudit: boolean
}>()

const emit = defineEmits<{
  (e: 'closeExternal'): void
  (e: 'closeAudit'): void
  (e: 'copy', value: string, label: string): void
}>()

function isHttpUrl(url: string): boolean {
  return /^https?:\/\//i.test((url || '').trim())
}
</script>

<template>
  <BaseModal
    v-if="externalDownloadInfo"
    title="内网制品下载地址已核验（已记录下载审计）"
    width-class="max-w-lg"
    @close="emit('closeExternal')"
  >
    <div class="space-y-3 text-xs text-ink">
      <div class="info-callout flex items-center gap-2">
        <CheckCircle2 class="h-4 w-4 shrink-0 text-status-success" />
        <span>下载请求已写入安全审计台账，请核对下方 SHA256 后从内网镜像源下载。</span>
      </div>
      <div>
        <div class="text-ink-muted">软件包：</div>
        <div class="font-semibold text-ink-strong">
          {{ externalDownloadInfo.name }} · {{ externalDownloadInfo.version }} ({{ externalDownloadInfo.os_arch }})
        </div>
      </div>
      <div>
        <div class="text-ink-muted">内网下载路径：</div>
        <div class="code-block tabular-mono mt-1 flex items-center justify-between gap-2">
          <span class="break-all">{{ externalDownloadInfo.download_url }}</span>
          <button
            type="button"
            class="btn btn-secondary btn-sm shrink-0"
            @click="emit('copy', externalDownloadInfo.download_url, '下载地址')"
          >
            复制
          </button>
        </div>
      </div>
      <div v-if="externalDownloadInfo.sha256">
        <div class="text-ink-muted">SHA256 校验值：</div>
        <div class="code-block tabular-mono mt-1 break-all">{{ externalDownloadInfo.sha256 }}</div>
      </div>
    </div>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('closeExternal')">关闭</button>
      <a
        v-if="isHttpUrl(externalDownloadInfo.download_url)"
        :href="externalDownloadInfo.download_url"
        target="_blank"
        rel="noopener noreferrer"
        class="btn btn-primary btn-sm"
      >
        <span>打开内网下载链接</span>
        <ExternalLink class="h-3.5 w-3.5" />
      </a>
    </template>
  </BaseModal>

  <BaseModal
    v-if="auditModalPkg"
    :title="`下载审计记录 · ${auditModalPkg.name} (${auditModalPkg.version})`"
    width-class="max-w-lg"
    @close="emit('closeAudit')"
  >
    <div class="max-h-80 overflow-y-auto">
      <div v-if="loadingAudit" class="py-8 text-center text-xs text-ink-subtle">加载下载审计中...</div>
      <div v-else-if="auditLogs.length === 0" class="py-8 text-center text-xs text-ink-subtle">暂无下载记录</div>
      <table v-else class="w-full text-left text-xs">
        <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
          <tr>
            <th class="px-3 py-2">下载用户</th>
            <th class="px-3 py-2">来源 IP</th>
            <th class="px-3 py-2">下载时间</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr v-for="row in auditLogs" :key="row.id">
            <td class="px-3 py-2 font-semibold text-ink-strong">{{ row.username || `User #${row.user_id}` }}</td>
            <td class="tabular-mono px-3 py-2 text-ink-muted">{{ row.client_ip || '—' }}</td>
            <td class="tabular-mono px-3 py-2 text-ink-subtle">{{ fmtTime(row.downloaded_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('closeAudit')">关闭</button>
    </template>
  </BaseModal>
</template>
