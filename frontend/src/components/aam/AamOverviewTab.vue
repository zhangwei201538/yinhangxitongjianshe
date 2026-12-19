<script setup lang="ts">
import type { AamOverviewResponse } from '@/api/aamPortal'
import { fmtTime } from '@/utils/time'

defineProps<{
  overview: AamOverviewResponse | null
  isAdmin: boolean
  loading: boolean
}>()

const emit = defineEmits<{
  refresh: []
  purgeDemo: []
}>()
</script>

<template>
  <section class="bank-section" aria-label="安全总览与 OIDC 协议端点">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">AAM-CORE-01 · 生产身份治理台</p>
        <h1>安全总览与 OIDC 协议端点</h1>
      </div>
      <div class="bank-form-actions">
        <span class="bank-badge" :class="overview?.data_source === 'live' ? 'is-ok' : 'is-red'">
          {{
            overview?.data_source === 'seeded_demo'
              ? '演示数据'
              : overview?.data_source === 'mixed'
                ? '演示+真实混合'
                : '真实数据'
          }}
        </span>
        <span class="bank-badge">
          MFA 覆盖：{{ overview?.mfa_enrolled_users ?? 0 }} 已绑定 / {{ overview?.mfa_unenrolled_users ?? 0 }} 未绑定
        </span>
        <button
          v-if="isAdmin && overview?.demo_seeded"
          type="button"
          class="bank-btn bank-btn-danger"
          aria-label="清理演示数据"
          @click="emit('purgeDemo')"
        >
          清理演示数据
        </button>
        <button
          type="button"
          class="bank-btn"
          :disabled="loading"
          aria-label="刷新安全总览状态"
          @click="emit('refresh')"
        >
          刷新状态
        </button>
      </div>
    </div>

    <div class="bank-kpi-grid" role="region" aria-label="AAM 关键指标">
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">已接入 OIDC 客户端</span>
        <strong class="bank-kpi-value">{{ overview?.kpis.active_clients ?? 0 }}</strong>
      </div>
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">活跃 SSO 会话</span>
        <strong class="bank-kpi-value">{{ overview?.kpis.active_sessions ?? 0 }}</strong>
      </div>
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">拦截/异常认证事件</span>
        <strong class="bank-kpi-value is-red">{{ overview?.kpis.blocked_events ?? 0 }}</strong>
      </div>
      <div class="bank-kpi-card">
        <span class="bank-kpi-label">当前签名密钥 KID</span>
        <strong class="bank-kpi-mono">{{ overview?.kpis.active_kid || '—' }}</strong>
      </div>
    </div>

    <div class="bank-panel">
      <h2>标准 OIDC Discovery 与协议端点</h2>
      <dl class="bank-param-grid">
        <div>
          <dt>Discovery 地址</dt>
          <dd class="mono">/.well-known/openid-configuration</dd>
        </div>
        <div>
          <dt>JWKS 公钥集</dt>
          <dd class="mono">/.well-known/jwks.json</dd>
        </div>
        <div>
          <dt>Authorize 端点 (PKCE S256)</dt>
          <dd class="mono">/oauth/authorize</dd>
        </div>
        <div>
          <dt>Token / UserInfo 端点</dt>
          <dd class="mono">/oauth/token · /oauth/userinfo</dd>
        </div>
      </dl>
    </div>

    <div class="bank-panel">
      <h2>近期认证与治理审计</h2>
      <table class="bank-table" aria-label="近期认证与治理审计列表">
        <thead>
          <tr>
            <th>时间</th>
            <th>事件类型</th>
            <th>操作人</th>
            <th>客户端</th>
            <th>状态</th>
            <th>详情</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in overview?.recent_audits || []" :key="item.id">
            <td class="mono">{{ fmtTime(item.created_at) }}</td>
            <td class="mono">{{ item.event_type }}</td>
            <td>{{ item.actor }}</td>
            <td class="mono">{{ item.client_id || '—' }}</td>
            <td>
              <span class="bank-badge" :class="item.status === 'success' ? 'is-ok' : 'is-red'">
                {{ item.status }}
              </span>
            </td>
            <td>{{ item.detail }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
