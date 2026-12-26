<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import {
  aamIgaApi,
  type IgaOverviewResponse,
  type JmlRequestItem,
  type RecertCampaignItem,
  type ServiceAccountItem,
  type ThirdPartyAccessItem,
  type ThirdPartyOrgItem,
} from '@/api/aamIga'

const props = defineProps<{
  isAdmin: boolean
}>()

type SubTab = 'service-accounts' | 'jml' | 'recert' | 'third-party'
const subTab = ref<SubTab>('service-accounts')

const loading = ref(false)
const errorMsg = ref('')
const forbidden = ref(false)
const actionMsg = ref('')

const overview = ref<IgaOverviewResponse | null>(null)
const serviceAccounts = ref<ServiceAccountItem[]>([])
const jmlRequests = ref<JmlRequestItem[]>([])
const campaigns = ref<RecertCampaignItem[]>([])
const tpOrgs = ref<ThirdPartyOrgItem[]>([])
const tpAccess = ref<ThirdPartyAccessItem[]>([])

const oneTimeSecretBanner = ref<{ label: string; secret: string; warning: string } | null>(null)

const saModalOpen = ref(false)
const saForm = reactive({
  service_account_id: '',
  name: '',
  owner: '',
  audiencesText: 'itsm_hub',
  scopesText: 'itsm:read',
  token_ttl_minutes: 15,
})

const jmlModalOpen = ref(false)
const jmlForm = reactive({
  request_type: 'leaver' as 'joiner' | 'mover' | 'leaver',
  target_username: '',
  department: '',
  requested_role: 'viewer',
  reason: '',
})

const tpOrgModalOpen = ref(false)
const tpOrgForm = reactive({
  org_code: '',
  name: '',
  org_type: 'vendor' as 'vendor' | 'outsourcing' | 'partner',
  sponsor: '',
})

const tpAccessModalOpen = ref(false)
const tpAccessForm = reactive({
  org_code: '',
  username: '',
  contract_ref: '',
  sponsor: '',
  owner: '',
  scopesText: 'itsm:read',
  contract_expires_at: '',
})

const unconfiguredProviders = computed(() => {
  const providers = overview.value?.providers || {}
  return Object.entries(providers).map(([key, val]) => ({ key, ...val }))
})

function extractErr(err: unknown): { status?: number; message: string } {
  const anyErr = err as {
    status?: number
    message?: string
    response?: { status?: number; data?: { detail?: string } }
  }
  return {
    status: anyErr?.status ?? anyErr?.response?.status,
    message: anyErr?.response?.data?.detail || anyErr?.message || '请求失败',
  }
}

async function loadAll(): Promise<void> {
  loading.value = true
  errorMsg.value = ''
  forbidden.value = false
  try {
    const [ov, sa, jml, rc, orgs, acc] = await Promise.all([
      aamIgaApi.getOverview(),
      aamIgaApi.listServiceAccounts(),
      aamIgaApi.listJml(),
      aamIgaApi.listRecertifications(),
      aamIgaApi.listThirdPartyOrgs(),
      aamIgaApi.listThirdPartyAccess(),
    ])
    overview.value = ov
    serviceAccounts.value = sa.items
    jmlRequests.value = jml.items
    campaigns.value = rc.items
    tpOrgs.value = orgs.items
    tpAccess.value = acc.items
  } catch (err) {
    const info = extractErr(err)
    if (info.status === 403 || info.status === 401) {
      forbidden.value = true
      errorMsg.value = '当前账号无权查看 IGA 与机器身份台账（服务端已拒绝）。'
    } else {
      errorMsg.value = info.message
    }
  } finally {
    loading.value = false
  }
}

async function submitCreateSa(): Promise<void> {
  errorMsg.value = ''
  actionMsg.value = ''
  try {
    const res = await aamIgaApi.createServiceAccount({
      service_account_id: saForm.service_account_id.trim(),
      name: saForm.name.trim(),
      owner: saForm.owner.trim(),
      audiences: saForm.audiencesText
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      scopes: saForm.scopesText
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      token_ttl_minutes: Number(saForm.token_ttl_minutes) || 15,
    })
    oneTimeSecretBanner.value = {
      label: `服务账号 ${res.item.service_account_id} 初始凭证`,
      secret: res.one_time_secret,
      warning: res.secret_warning,
    }
    saModalOpen.value = false
    saForm.service_account_id = ''
    saForm.name = ''
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleStartRotation(saId: string): Promise<void> {
  errorMsg.value = ''
  try {
    const res = await aamIgaApi.startRotation(saId)
    oneTimeSecretBanner.value = {
      label: `${saId} 候选轮换凭证 v${res.item.pending_secret_version}`,
      secret: res.one_time_pending_secret,
      warning: res.secret_warning,
    }
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleConfirmRotation(saId: string): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.confirmRotation(saId)
    actionMsg.value = `已确认 ${saId} 凭证切换，旧 epoch 令牌已失效。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleCancelRotation(saId: string): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.cancelRotation(saId)
    actionMsg.value = `已取消 ${saId} 候选轮换，旧凭证保持有效。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleRevokeSa(saId: string): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.revokeServiceAccount(saId)
    actionMsg.value = `已撤销服务账号 ${saId}。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function submitCreateJml(): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.createJml({
      request_type: jmlForm.request_type,
      target_username: jmlForm.target_username.trim(),
      department: jmlForm.department.trim(),
      requested_role: jmlForm.requested_role,
      reason: jmlForm.reason.trim(),
    })
    jmlModalOpen.value = false
    jmlForm.target_username = ''
    jmlForm.reason = ''
    actionMsg.value = '已提交入转离申请（人工驱动，HR feed 未配置）。'
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleDecideJml(reqId: string, approve: boolean): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.decideJml(reqId, approve)
    actionMsg.value = `已${approve ? '批准' : '驳回'}申请 ${reqId}。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleApplyJml(reqId: string): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.applyJml(reqId)
    actionMsg.value = `已生效申请 ${reqId}。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function submitCreateTpOrg(): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.createThirdPartyOrg({
      org_code: tpOrgForm.org_code.trim(),
      name: tpOrgForm.name.trim(),
      org_type: tpOrgForm.org_type,
      sponsor: tpOrgForm.sponsor.trim(),
    })
    tpOrgModalOpen.value = false
    tpOrgForm.org_code = ''
    tpOrgForm.name = ''
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function submitCreateTpAccess(): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.createThirdPartyAccess({
      org_code: tpAccessForm.org_code.trim(),
      username: tpAccessForm.username.trim(),
      contract_ref: tpAccessForm.contract_ref.trim(),
      sponsor: tpAccessForm.sponsor.trim(),
      owner: tpAccessForm.owner.trim(),
      allowed_scopes: tpAccessForm.scopesText
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      contract_expires_at: tpAccessForm.contract_expires_at,
    })
    tpAccessModalOpen.value = false
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleRevokeTp(accessId: string): Promise<void> {
  errorMsg.value = ''
  try {
    await aamIgaApi.revokeThirdPartyAccess(accessId, '控制台手动撤销')
    actionMsg.value = `已撤销第三方授权 ${accessId}。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

async function handleSweepExpired(): Promise<void> {
  errorMsg.value = ''
  try {
    const res = await aamIgaApi.sweepExpiredThirdParty()
    actionMsg.value = `合同到期扫描完成，自动撤权 ${res.count} 条。`
    await loadAll()
  } catch (err) {
    errorMsg.value = extractErr(err).message
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <section class="bank-section" data-testid="aam-iga-tab">
    <div class="bank-panel">
      <div class="bank-panel-head">
        <div>
          <h2>IGA、机器身份与第三方访问治理</h2>
          <p class="bank-muted">
            服务账号显式目标 audience 与 staged 轮换、入转离 (JML)、权限复核 campaign 及第三方合同到期自动撤权。
          </p>
        </div>
        <button type="button" class="bank-btn" @click="loadAll">刷新</button>
      </div>

      <div v-if="unconfiguredProviders.length" class="iga-provider-strip" data-testid="iga-provider-strip">
        <span v-for="p in unconfiguredProviders" :key="p.key" class="iga-provider-chip" :title="p.note">
          {{ p.key }}: {{ p.status }}
        </span>
      </div>

      <div v-if="oneTimeSecretBanner" class="bank-panel bank-alert-banner" role="alert" data-testid="iga-secret-banner">
        <div>
          <strong>{{ oneTimeSecretBanner.label }}</strong>
          <p class="bank-muted">{{ oneTimeSecretBanner.warning }}</p>
          <code class="iga-secret-code">{{ oneTimeSecretBanner.secret }}</code>
        </div>
        <button type="button" class="bank-btn" @click="oneTimeSecretBanner = null">关闭</button>
      </div>

      <p v-if="actionMsg" class="bank-muted" role="status">{{ actionMsg }}</p>
      <p v-if="errorMsg" class="iga-error" role="alert" data-testid="iga-error">{{ errorMsg }}</p>

      <div v-if="forbidden" class="bank-empty" data-testid="iga-forbidden">无权限访问 IGA 治理数据。</div>
      <div v-else-if="loading && !overview" class="bank-empty">加载中…</div>
      <template v-else>
        <div class="iga-subtabs" role="tablist">
          <button
            type="button"
            class="bank-btn"
            :class="{ 'bank-btn-primary': subTab === 'service-accounts' }"
            @click="subTab = 'service-accounts'"
          >
            服务账号 ({{ serviceAccounts.length }})
          </button>
          <button
            type="button"
            class="bank-btn"
            :class="{ 'bank-btn-primary': subTab === 'jml' }"
            @click="subTab = 'jml'"
          >
            入转离 JML ({{ jmlRequests.length }})
          </button>
          <button
            type="button"
            class="bank-btn"
            :class="{ 'bank-btn-primary': subTab === 'recert' }"
            @click="subTab = 'recert'"
          >
            权限复核 ({{ campaigns.length }})
          </button>
          <button
            type="button"
            class="bank-btn"
            :class="{ 'bank-btn-primary': subTab === 'third-party' }"
            @click="subTab = 'third-party'"
          >
            第三方访问 ({{ tpAccess.length }})
          </button>
        </div>

        <div v-if="subTab === 'service-accounts'" class="iga-block">
          <div class="iga-toolbar">
            <button
              v-if="props.isAdmin"
              type="button"
              class="bank-btn bank-btn-primary"
              data-testid="iga-create-sa-btn"
              @click="saModalOpen = true"
            >
              新建服务账号
            </button>
          </div>
          <div v-if="!serviceAccounts.length" class="bank-empty">暂无服务账号</div>
          <table v-else class="bank-table">
            <thead>
              <tr>
                <th>ID / 名称</th>
                <th>责任人</th>
                <th>Audiences</th>
                <th>指纹 / 版本</th>
                <th>Epoch</th>
                <th>状态</th>
                <th v-if="props.isAdmin">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="sa in serviceAccounts" :key="sa.service_account_id">
                <td>
                  <strong>{{ sa.service_account_id }}</strong>
                  <div class="bank-muted">{{ sa.name }}</div>
                </td>
                <td>{{ sa.owner }}</td>
                <td>{{ sa.audiences.join(', ') }}</td>
                <td>
                  <code>{{ sa.secret_fingerprint }}</code> (v{{ sa.secret_version }})
                  <div v-if="sa.rotation_pending" class="bank-muted">待切换 v{{ sa.pending_secret_version }}</div>
                </td>
                <td>{{ sa.revocation_epoch }}</td>
                <td>{{ sa.status }}</td>
                <td v-if="props.isAdmin" class="iga-actions">
                  <template v-if="sa.status === 'active'">
                    <button
                      v-if="!sa.rotation_pending"
                      type="button"
                      class="bank-btn"
                      @click="handleStartRotation(sa.service_account_id)"
                    >
                      开始轮换
                    </button>
                    <template v-else>
                      <button
                        type="button"
                        class="bank-btn bank-btn-primary"
                        @click="handleConfirmRotation(sa.service_account_id)"
                      >
                        确认切换
                      </button>
                      <button type="button" class="bank-btn" @click="handleCancelRotation(sa.service_account_id)">
                        取消
                      </button>
                    </template>
                    <button type="button" class="bank-btn" @click="handleRevokeSa(sa.service_account_id)">撤销</button>
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-else-if="subTab === 'jml'" class="iga-block">
          <div class="iga-toolbar">
            <span class="bank-muted">来源：人工申请驱动（HR feed: unconfigured）</span>
            <button v-if="props.isAdmin" type="button" class="bank-btn bank-btn-primary" @click="jmlModalOpen = true">
              提交入转离申请
            </button>
          </div>
          <div v-if="!jmlRequests.length" class="bank-empty">暂无入转离申请</div>
          <table v-else class="bank-table">
            <thead>
              <tr>
                <th>申请 ID</th>
                <th>类型</th>
                <th>目标账号</th>
                <th>目标角色</th>
                <th>申请人 / 审批人</th>
                <th>状态</th>
                <th v-if="props.isAdmin">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="req in jmlRequests" :key="req.request_id">
                <td>{{ req.request_id }}</td>
                <td>{{ req.request_type }}</td>
                <td>{{ req.target_username }}</td>
                <td>{{ req.requested_role }} / {{ req.requested_triad_role }}</td>
                <td>{{ req.requester }} / {{ req.approver || '-' }}</td>
                <td>{{ req.status }}</td>
                <td v-if="props.isAdmin" class="iga-actions">
                  <template v-if="req.status === 'pending'">
                    <button
                      type="button"
                      class="bank-btn bank-btn-primary"
                      @click="handleDecideJml(req.request_id, true)"
                    >
                      批准
                    </button>
                    <button type="button" class="bank-btn" @click="handleDecideJml(req.request_id, false)">驳回</button>
                  </template>
                  <button
                    v-if="req.status === 'approved'"
                    type="button"
                    class="bank-btn bank-btn-primary"
                    @click="handleApplyJml(req.request_id)"
                  >
                    生效
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-else-if="subTab === 'recert'" class="iga-block">
          <div v-if="!campaigns.length" class="bank-empty">暂无权限复核活动</div>
          <div v-else class="iga-campaign-list">
            <article v-for="c in campaigns" :key="c.campaign_id" class="bank-panel">
              <div class="bank-panel-head">
                <div>
                  <strong>{{ c.name }}</strong>
                  <span class="bank-muted"> · 复核人 {{ c.reviewer }} · 期限 {{ c.due_at }}</span>
                </div>
                <span>{{ c.status }}</span>
              </div>
              <p class="bank-muted">共 {{ c.items.length }} 条明细（逾期策略：{{ c.overdue_action }}）</p>
            </article>
          </div>
        </div>

        <div v-else-if="subTab === 'third-party'" class="iga-block">
          <div class="iga-toolbar">
            <button v-if="props.isAdmin" type="button" class="bank-btn" @click="tpOrgModalOpen = true">
              登记第三方组织
            </button>
            <button
              v-if="props.isAdmin"
              type="button"
              class="bank-btn bank-btn-primary"
              @click="tpAccessModalOpen = true"
            >
              授予第三方访问
            </button>
            <button v-if="props.isAdmin" type="button" class="bank-btn" @click="handleSweepExpired">
              扫描到期自动撤权
            </button>
          </div>
          <div v-if="!tpAccess.length" class="bank-empty">暂无第三方人员授权记录（组织数：{{ tpOrgs.length }}）</div>
          <table v-else class="bank-table">
            <thead>
              <tr>
                <th>授权 ID / 组织</th>
                <th>账号</th>
                <th>合同 / 担保人 / 责任人</th>
                <th>到期时间</th>
                <th>状态</th>
                <th v-if="props.isAdmin">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="tp in tpAccess" :key="tp.access_id">
                <td>{{ tp.access_id }} ({{ tp.org_code }})</td>
                <td>{{ tp.username }}</td>
                <td>{{ tp.contract_ref || '-' }} / {{ tp.sponsor }} / {{ tp.owner }}</td>
                <td>{{ tp.contract_expires_at }}</td>
                <td>{{ tp.status }}</td>
                <td v-if="props.isAdmin">
                  <button
                    v-if="tp.status === 'active'"
                    type="button"
                    class="bank-btn"
                    @click="handleRevokeTp(tp.access_id)"
                  >
                    撤销
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>

    <BaseModal v-if="saModalOpen" title="新建服务账号（机器身份）" @close="saModalOpen = false">
      <form class="iga-form" @submit.prevent="submitCreateSa">
        <label>
          <span>服务账号 ID</span>
          <input v-model="saForm.service_account_id" required placeholder="svc-itsm-sync" />
        </label>
        <label>
          <span>名称</span>
          <input v-model="saForm.name" required placeholder="ITSM 同步机器账号" />
        </label>
        <label>
          <span>责任人</span>
          <input v-model="saForm.owner" required placeholder="sec_admin" />
        </label>
        <label>
          <span>目标 Audiences（逗号分隔，不得与 ID 相同）</span>
          <input v-model="saForm.audiencesText" required />
        </label>
        <label>
          <span>Scopes（逗号分隔）</span>
          <input v-model="saForm.scopesText" />
        </label>
        <label>
          <span>Token TTL（分钟，1-60）</span>
          <input v-model.number="saForm.token_ttl_minutes" type="number" min="1" max="60" />
        </label>
        <div class="iga-modal-actions">
          <button type="button" class="bank-btn" @click="saModalOpen = false">取消</button>
          <button type="submit" class="bank-btn bank-btn-primary">创建并签发一次凭证</button>
        </div>
      </form>
    </BaseModal>

    <BaseModal v-if="jmlModalOpen" title="提交入转离 (JML) 申请" @close="jmlModalOpen = false">
      <form class="iga-form" @submit.prevent="submitCreateJml">
        <label>
          <span>类型</span>
          <select v-model="jmlForm.request_type">
            <option value="joiner">入职 (joiner)</option>
            <option value="mover">转岗 (mover)</option>
            <option value="leaver">离职 (leaver)</option>
          </select>
        </label>
        <label>
          <span>目标用户名</span>
          <input v-model="jmlForm.target_username" required />
        </label>
        <label>
          <span>部门</span>
          <input v-model="jmlForm.department" />
        </label>
        <label>
          <span>目标角色</span>
          <select v-model="jmlForm.requested_role">
            <option value="viewer">viewer</option>
            <option value="operator">operator</option>
            <option value="admin">admin</option>
          </select>
        </label>
        <label>
          <span>原因</span>
          <input v-model="jmlForm.reason" />
        </label>
        <div class="iga-modal-actions">
          <button type="button" class="bank-btn" @click="jmlModalOpen = false">取消</button>
          <button type="submit" class="bank-btn bank-btn-primary">提交申请</button>
        </div>
      </form>
    </BaseModal>

    <BaseModal v-if="tpOrgModalOpen" title="登记第三方组织" @close="tpOrgModalOpen = false">
      <form class="iga-form" @submit.prevent="submitCreateTpOrg">
        <label>
          <span>组织编码</span>
          <input v-model="tpOrgForm.org_code" required placeholder="VND-001" />
        </label>
        <label>
          <span>组织名称</span>
          <input v-model="tpOrgForm.name" required />
        </label>
        <label>
          <span>类型</span>
          <select v-model="tpOrgForm.org_type">
            <option value="vendor">vendor</option>
            <option value="outsourcing">outsourcing</option>
            <option value="partner">partner</option>
          </select>
        </label>
        <label>
          <span>内部担保人</span>
          <input v-model="tpOrgForm.sponsor" required />
        </label>
        <div class="iga-modal-actions">
          <button type="button" class="bank-btn" @click="tpOrgModalOpen = false">取消</button>
          <button type="submit" class="bank-btn bank-btn-primary">保存</button>
        </div>
      </form>
    </BaseModal>

    <BaseModal v-if="tpAccessModalOpen" title="授予第三方访问" @close="tpAccessModalOpen = false">
      <form class="iga-form" @submit.prevent="submitCreateTpAccess">
        <label>
          <span>组织编码</span>
          <input v-model="tpAccessForm.org_code" required />
        </label>
        <label>
          <span>账号</span>
          <input v-model="tpAccessForm.username" required />
        </label>
        <label>
          <span>合同编号</span>
          <input v-model="tpAccessForm.contract_ref" />
        </label>
        <label>
          <span>内部担保人</span>
          <input v-model="tpAccessForm.sponsor" required />
        </label>
        <label>
          <span>责任人</span>
          <input v-model="tpAccessForm.owner" required />
        </label>
        <label>
          <span>合同到期时间 (ISO-8601)</span>
          <input v-model="tpAccessForm.contract_expires_at" type="datetime-local" required />
        </label>
        <div class="iga-modal-actions">
          <button type="button" class="bank-btn" @click="tpAccessModalOpen = false">取消</button>
          <button type="submit" class="bank-btn bank-btn-primary">授予</button>
        </div>
      </form>
    </BaseModal>
  </section>
</template>

<style scoped>
.iga-provider-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.iga-provider-chip {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  background: var(--bank-surface-2, #f1f5f9);
  color: var(--bank-muted, #475569);
  border: 1px solid var(--bank-border, #cbd5e1);
}

.iga-subtabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.iga-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.iga-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.iga-error {
  color: #b91c1c;
  font-size: 13px;
}

.iga-secret-code {
  display: inline-block;
  margin-top: 6px;
  word-break: break-all;
}

.iga-form {
  display: grid;
  gap: 10px;
}

.iga-form label {
  display: grid;
  gap: 4px;
  font-size: 13px;
}

.iga-modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 8px;
}

.iga-campaign-list {
  display: grid;
  gap: 10px;
}
</style>
