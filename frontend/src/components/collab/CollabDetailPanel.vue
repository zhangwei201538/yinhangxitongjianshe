<script setup lang="ts">
import { BookOpenCheck, CheckCircle2, ExternalLink, Send } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { severityMeta, statusMeta, type CollabStatus } from '@/components/collab/collabHelpers'
import type { AlertCollaborationItem, MentionCandidateItem } from '@/api/bankPlatform'
import { fmtTime } from '@/utils/time'

const props = defineProps<{
  collab: AlertCollaborationItem | null
  loading: boolean
  mentionCandidates: MentionCandidateItem[]
  updatingStatus: boolean
  promotingWiki: boolean
  sendingComment: boolean
  commentDraft: string
  promoteNotes: string
}>()

const emit = defineEmits<{
  (event: 'update:commentDraft', value: string): void
  (event: 'update:promoteNotes', value: string): void
  (event: 'changeStatus', status: CollabStatus): void
  (event: 'promoteToWiki'): void
  (event: 'jumpToPromotedWiki', collab: AlertCollaborationItem): void
  (event: 'submitComment'): void
}>()

function splitMentions(content: string): Array<{ text: string; isMention: boolean }> {
  const regex = /(@[A-Za-z0-9_.-]{2,64})/g
  const parts: Array<{ text: string; isMention: boolean }> = []
  let lastIndex = 0
  for (const match of content.matchAll(regex)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      parts.push({ text: content.slice(lastIndex, idx), isMention: false })
    }
    parts.push({ text: match[0], isMention: true })
    lastIndex = idx + match[0].length
  }
  if (lastIndex < content.length) {
    parts.push({ text: content.slice(lastIndex), isMention: false })
  }
  return parts
}

function appendMentionToken(handle: string): void {
  const token = handle.startsWith('@') ? handle : `@${handle}`
  const current = props.commentDraft.trimEnd()
  emit('update:commentDraft', current ? `${current} ${token} ` : `${token} `)
}
</script>

<template>
  <div class="surface-card flex flex-col gap-4 p-4 xl:col-span-7">
    <div v-if="loading && !collab" class="py-16 text-center text-xs text-ink-subtle">
      加载协同详情中...
    </div>
    <div v-else-if="!collab" class="py-16 text-center text-xs text-ink-subtle">
      请从左侧选择一条协同处理单查看详情并发送 @ 排障评论。
    </div>
    <template v-else>
      <div class="flex flex-wrap items-start justify-between gap-3 border-b border-line pb-3">
        <div>
          <div class="flex flex-wrap items-center gap-2">
            <StatusBadge :tone="severityMeta(collab.severity).tone" :label="severityMeta(collab.severity).label" />
            <StatusBadge :tone="statusMeta(collab.status).tone" :label="statusMeta(collab.status).label" />
            <span class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
              {{ collab.app_name || collab.app_code }}
            </span>
          </div>
          <h3 class="mt-2 text-base font-bold text-ink-strong">{{ collab.title }}</h3>
          <p class="mt-1 text-xs text-ink-muted">
            发起人: {{ collab.created_by }} · 创建于 {{ fmtTime(collab.created_at) }}
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-for="st in (['open', 'investigating', 'resolved'] as CollabStatus[])"
            :key="st"
            type="button"
            :data-testid="`collab-status-${st}`"
            class="btn btn-sm"
            :class="collab.status === st ? 'btn-primary' : 'btn-secondary'"
            :disabled="updatingStatus"
            @click="emit('changeStatus', st)"
          >
            {{ statusMeta(st).label }}
          </button>
        </div>
      </div>

      <div class="rounded-card border border-line bg-surface-raised p-3 text-xs">
        <div class="font-semibold text-ink-strong">故障摘要与告警上下文</div>
        <p class="mt-1 whitespace-pre-wrap text-ink-muted">{{ collab.summary || '暂无摘要说明' }}</p>
        <div
          v-if="collab.alert_event"
          class="mt-2 grid grid-cols-2 gap-2 border-t border-line pt-2 text-[11px] sm:grid-cols-4"
        >
          <div>主机: <span class="tabular-mono text-ink-strong">{{ collab.alert_event.hostname }}</span></div>
          <div>规则: <span class="text-ink-strong">{{ collab.alert_event.rule_name }}</span></div>
          <div>
            当前值:
            <span class="tabular-mono font-semibold text-status-danger">
              {{ collab.alert_event.current_value }}
            </span>
          </div>
          <div>阈值: <span class="tabular-mono">{{ collab.alert_event.threshold }}</span></div>
        </div>
      </div>

      <div class="rounded-card border border-line bg-surface-raised p-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <BookOpenCheck class="h-4 w-4 text-ink-brand" />
            <span class="text-xs font-semibold text-ink-strong">故障复盘沉淀至业务 Wiki</span>
          </div>
          <div v-if="collab.promoted_wiki_id" class="flex items-center gap-2">
            <StatusBadge tone="success" :label="`已沉淀 Wiki #${collab.promoted_wiki_id}`" />
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              @click="emit('jumpToPromotedWiki', collab)"
            >
              <span>打开复盘文档</span>
              <ExternalLink class="h-3 w-3" />
            </button>
          </div>
        </div>
        <div class="mt-2 flex flex-wrap items-center gap-2">
          <input
            :value="promoteNotes"
            type="text"
            data-testid="promote-notes-input"
            placeholder="可选：补充根因结论或改进措施（沉淀后自动生成 Postmortem 文档并标记解决）"
            class="cyber-input min-w-[220px] flex-1 px-3 py-1.5 text-xs"
            @input="emit('update:promoteNotes', ($event.target as HTMLInputElement).value)"
          />
          <button
            type="button"
            data-testid="promote-to-wiki-btn"
            class="btn btn-primary btn-sm shrink-0"
            :disabled="promotingWiki"
            @click="emit('promoteToWiki')"
          >
            <CheckCircle2 class="h-3.5 w-3.5" />
            <span>{{ promotingWiki ? '沉淀中...' : '一键沉淀到业务 Wiki' }}</span>
          </button>
        </div>
      </div>

      <div class="space-y-2.5">
        <div class="flex items-center justify-between">
          <h4 class="text-xs font-semibold text-ink-strong">
            排障协同记录 ({{ collab.comments?.length ?? 0 }})
          </h4>
          <div v-if="mentionCandidates.length > 0" class="flex flex-wrap items-center gap-1 text-[11px]">
            <span class="text-ink-subtle">快捷 @:</span>
            <button
              v-for="candidate in mentionCandidates"
              :key="candidate.id"
              type="button"
              class="rounded border border-line bg-surface-raised px-1.5 py-0.5 font-mono text-[10px] text-ink-brand hover:bg-surface-hover"
              :title="candidate.full_name"
              @click="appendMentionToken(candidate.username)"
            >
              @{{ candidate.username }}
            </button>
          </div>
          <span v-else class="text-[11px] text-ink-subtle">在下方输入 @用户名 可提醒应用成员</span>
        </div>

        <div class="max-h-64 space-y-2 overflow-y-auto rounded-card border border-line bg-surface-raised p-3">
          <div
            v-if="!collab.comments || collab.comments.length === 0"
            class="py-6 text-center text-xs text-ink-subtle"
          >
            暂无排障评论，发送首条评论并 @用户名 可立即触发站内消息提醒。
          </div>
          <div
            v-for="c in collab.comments ?? []"
            :key="c.id"
            class="rounded-control border border-line bg-surface p-2.5 text-xs"
          >
            <div class="flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
              <span class="font-semibold text-ink-strong">{{ c.author_username || 'system' }}</span>
              <span class="tabular-mono">{{ fmtTime(c.created_at) }}</span>
            </div>
            <p class="mt-1 whitespace-pre-wrap text-ink">
              <template v-for="(seg, sIdx) in splitMentions(c.content)" :key="sIdx">
                <span
                  v-if="seg.isMention"
                  class="rounded bg-brand-600/15 px-1 font-mono font-semibold text-ink-brand"
                >
                  {{ seg.text }}
                </span>
                <template v-else>{{ seg.text }}</template>
              </template>
            </p>
          </div>
        </div>

        <div class="flex gap-2">
          <input
            :value="commentDraft"
            type="text"
            data-testid="collab-comment-input"
            placeholder="输入排查进展，使用 @用户名 提醒相关开发/运维人员..."
            class="cyber-input flex-1 px-3 py-2 text-xs"
            @input="emit('update:commentDraft', ($event.target as HTMLInputElement).value)"
            @keyup.enter="emit('submitComment')"
          />
          <button
            type="button"
            data-testid="collab-comment-submit"
            class="btn btn-primary btn-sm shrink-0"
            :disabled="sendingComment || !commentDraft.trim()"
            @click="emit('submitComment')"
          >
            <Send class="h-3.5 w-3.5" />
            <span>{{ sendingComment ? '发送中...' : '发送评论' }}</span>
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
