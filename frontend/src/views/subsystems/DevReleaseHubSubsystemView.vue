<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BankSubsystemShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankSubsystemShell.vue'
import VariableManagerPanel from '@/components/VariableManagerPanel.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import PaasGitopsPanel from '@/components/PaasGitopsPanel.vue'

const AppCenterView = defineAsyncComponent(() => import('@/views/AppCenterView.vue'))
const DevReleaseHubView = defineAsyncComponent(() => import('@/views/DevReleaseHubView.vue'))
const ImageRegistryView = defineAsyncComponent(() => import('@/views/ImageRegistryView.vue'))
const SoftwarePackagesView = defineAsyncComponent(() => import('@/views/SoftwarePackagesView.vue'))
const QualityGatePanel = defineAsyncComponent(() => import('@/components/qa/QualityGatePanel.vue'))
const ReleaseJourneyTimeline = defineAsyncComponent(() => import('@/components/metrics/ReleaseJourneyTimeline.vue'))
import {
  listPackages,
  listPipelineRuns,
  listRegistryImages,
  promoteRegistryImage,
  updateApp,
  type BankEnv,
  type ImageRecordItem,
  type PipelineRunItem,
  type SoftwarePackageItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type HubTab =
  | 'apps'
  | 'pipelines'
  | 'qa-gate'
  | 'journey'
  | 'config'
  | 'images'
  | 'artifacts'
  | 'app-center'
  | 'workbench'
  | 'registry-pro'
  | 'packages-pro'

const route = useRoute()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()
const isAdmin = computed(() => auth.isAdmin)

function resolveInitialTab(): HubTab {
  const path = route?.path || ''
  if (path === '/apps') return 'app-center'
  if (path === '/dev-release') return 'workbench'
  if (path === '/registries') return 'registry-pro'
  if (path === '/packages') return 'packages-pro'
  const q = route?.query?.tab
  if (
    q === 'apps' ||
    q === 'pipelines' ||
    q === 'qa-gate' ||
    q === 'journey' ||
    q === 'config' ||
    q === 'images' ||
    q === 'artifacts' ||
    q === 'app-center' ||
    q === 'workbench' ||
    q === 'registry-pro' ||
    q === 'packages-pro'
  ) {
    return q
  }
  return 'apps'
}

const activeTab = ref<HubTab>(resolveInitialTab())
watch(
  () => [route?.path, route?.query?.tab],
  () => {
    activeTab.value = resolveInitialTab()
  },
)
const searchKeyword = ref('')
const tierFilter = ref('all')

const images = ref<ImageRecordItem[]>([])
const pipelineRuns = ref<PipelineRunItem[]>([])
const packages = ref<SoftwarePackageItem[]>([])

const tabs = computed<BankTabItem[]>(() => [
  { id: 'apps', label: '应用档案' },
  { id: 'pipelines', label: '分支与流水线', badge: pipelineRuns.value.length },
  { id: 'config', label: '分层变量配置' },
  { id: 'images', label: '镜像仓库晋级', badge: images.value.length },
  { id: 'artifacts', label: '软件制品库', badge: packages.value.length },
  { id: 'qa-gate', label: '质量门禁与 UAT' },
  { id: 'journey', label: '发布全景' },
  { id: 'app-center', label: '应用中心' },
  { id: 'workbench', label: '研发发布工作台' },
  { id: 'registry-pro', label: '镜像库详情' },
  { id: 'packages-pro', label: '制品库管理' },
])

const filteredApps = computed(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  return appContext.authorizedApps.filter((app) => {
    const matchKw =
      !kw ||
      app.name.toLowerCase().includes(kw) ||
      app.code.toLowerCase().includes(kw) ||
      (app.department || '').toLowerCase().includes(kw)
    const matchTier = tierFilter.value === 'all' || (app.tier || '').toLowerCase() === tierFilter.value.toLowerCase()
    return matchKw && matchTier
  })
})

const sidebarItems = computed<BankSidebarItem[]>(() =>
  filteredApps.value.map((app) => ({
    id: String(app.id),
    title: app.name,
    code: app.code,
    meta: app.department || '金融科技部',
    status: app.tier || 'Tier1',
  })),
)

const activeApp = computed(() => appContext.selectedApp)
const currentEnv = computed(() => appContext.selectedEnv)

const gitopsEditing = ref(false)
const gitopsSaving = ref(false)
const gitopsForm = reactive({
  gitea_repo: '',
  coolify_app_uuid: '',
  traefik_domain: '',
})

function openGitopsEditor() {
  if (!activeApp.value) return
  gitopsForm.gitea_repo = activeApp.value.gitea_repo || ''
  gitopsForm.coolify_app_uuid = activeApp.value.coolify_app_uuid || ''
  gitopsForm.traefik_domain = activeApp.value.traefik_domain || ''
  gitopsEditing.value = true
}

function cancelGitopsEditor() {
  gitopsEditing.value = false
}

async function saveGitopsBinding() {
  if (!activeApp.value || gitopsSaving.value) return
  gitopsSaving.value = true
  try {
    await updateApp(activeApp.value.id, {
      gitea_repo: gitopsForm.gitea_repo.trim(),
      coolify_app_uuid: gitopsForm.coolify_app_uuid.trim(),
      traefik_domain: gitopsForm.traefik_domain.trim(),
    })
    await appContext.refreshApps()
    gitopsEditing.value = false
    ui.notify('GitOps 绑定已更新', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '更新 GitOps 绑定失败', 'error')
  } finally {
    gitopsSaving.value = false
  }
}

async function loadAppData() {
  const appId = appContext.selectedAppId
  if (!appId) return
  try {
    const [imgList, runList, pkgList] = await Promise.all([
      listRegistryImages(appId),
      listPipelineRuns({ app_id: appId }),
      listPackages(),
    ])
    images.value = imgList
    pipelineRuns.value = runList
    packages.value = pkgList
  } catch (err) {
    ui.notify((err as Error).message || '加载应用交付数据失败', 'error')
  }
}

function handleSelectSidebar(id: string) {
  const numId = Number(id)
  if (!Number.isNaN(numId)) {
    appContext.selectApp(numId)
  }
}

async function handleRunChanged() {
  const appId = appContext.selectedAppId
  if (!appId) return
  try {
    pipelineRuns.value = await listPipelineRuns({ app_id: appId })
  } catch (err) {
    ui.notify((err as Error).message || '刷新流水线执行记录失败', 'error')
  }
}

async function handlePromoteImage(img: ImageRecordItem, targetEnv: 'preprod' | 'prod') {
  if (!appContext.selectedAppId) return
  try {
    await promoteRegistryImage({
      app_id: appContext.selectedAppId,
      source_image_id: img.id,
      target_env: targetEnv,
      expected_digest: img.image_digest,
    })
    ui.notify(`镜像 ${img.image_tag} 已晋级至 ${targetEnv}`, 'success')
    await loadAppData()
  } catch (err) {
    ui.notify((err as Error).message || '镜像晋级失败', 'error')
  }
}

onMounted(async () => {
  await appContext.refreshApps()
  await loadAppData()
})

watch(
  () => appContext.selectedAppId,
  () => {
    gitopsEditing.value = false
    void loadAppData()
  },
)
</script>

<template>
  <BankSubsystemShell
    system-name="应用与研发交付中心"
    system-code="DEV-HUB-02"
    brand-mark="研"
    :tabs="tabs"
    :active-tab="activeTab"
    sidebar-title="应用列表"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="appContext.selectedAppId ? String(appContext.selectedAppId) : undefined"
    @update:active-tab="(id) => (activeTab = id as HubTab)"
    @select-sidebar="handleSelectSidebar"
  >
    <template #sidebar-tools>
      <div class="hub-rail-tools">
        <input v-model="searchKeyword" class="hub-rail-input" type="search" placeholder="检索应用名称或编号" />
        <select v-model="tierFilter" class="hub-rail-input">
          <option value="all">全部等级</option>
          <option value="tier1">一级应用 (Tier1)</option>
          <option value="tier2">二级应用 (Tier2)</option>
          <option value="tier3">三级应用 (Tier3)</option>
        </select>
      </div>
    </template>

    <!-- 1. 应用档案 + GitOps 联动 -->
    <section v-if="activeTab === 'apps'" class="bank-section" aria-label="应用与环境拓扑">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">DEV-HUB-02 · 应用基线与 GitOps 联动</p>
          <h1>{{ activeApp?.name || '应用档案' }} ({{ activeApp?.code || '—' }})</h1>
        </div>
        <div class="hub-env-pills">
          <button
            v-for="env in ['dev', 'preprod', 'prod'] as BankEnv[]"
            :key="env"
            type="button"
            class="bank-btn"
            :class="{ 'bank-btn-primary': currentEnv === env }"
            @click="appContext.setEnv(env)"
          >
            {{ env.toUpperCase() }}
          </button>
        </div>
      </div>

      <div v-if="activeApp" class="bank-panel">
        <div class="hub-panel-head">
          <h2>应用台账参数</h2>
          <button
            v-if="isAdmin && !gitopsEditing"
            type="button"
            class="bank-btn"
            data-testid="edit-gitops-btn"
            @click="openGitopsEditor"
          >
            编辑 GitOps 绑定
          </button>
        </div>
        <dl class="bank-param-grid">
          <div>
            <dt>应用编号 / 业务等级</dt>
            <dd class="mono">{{ activeApp.code }} · {{ activeApp.tier }}</dd>
          </div>
          <div>
            <dt>责任部门</dt>
            <dd>{{ activeApp.department || '金融科技部' }}</dd>
          </div>
          <div>
            <dt>应用主责人 / 状态</dt>
            <dd>{{ activeApp.owner_username || '—' }} · {{ activeApp.status }}</dd>
          </div>
          <div>
            <dt>GitOps 仓库 / Coolify UUID / Traefik 域名</dt>
            <dd class="mono">
              {{ activeApp.gitea_repo || '未绑定' }} · {{ activeApp.coolify_app_uuid || '—' }} ·
              {{ activeApp.traefik_domain || '—' }}
            </dd>
          </div>
        </dl>

        <form
          v-if="isAdmin && gitopsEditing"
          class="hub-gitops-form"
          data-testid="gitops-edit-form"
          @submit.prevent="saveGitopsBinding"
        >
          <div class="hub-gitops-grid">
            <label class="hub-field">
              <span>Gitea 仓库 (owner/repo)</span>
              <input v-model="gitopsForm.gitea_repo" data-testid="gitops-gitea-repo" placeholder="gitadmin/paas-demo" />
            </label>
            <label class="hub-field">
              <span>Coolify 应用 UUID</span>
              <input
                v-model="gitopsForm.coolify_app_uuid"
                data-testid="gitops-coolify-uuid"
                placeholder="lqsq22crgpw5ox3wzepqdnfx"
              />
            </label>
            <label class="hub-field">
              <span>Traefik 域名</span>
              <input
                v-model="gitopsForm.traefik_domain"
                data-testid="gitops-traefik-domain"
                placeholder="demo.localhost"
              />
            </label>
          </div>
          <div class="hub-form-actions">
            <button
              type="submit"
              class="bank-btn bank-btn-primary"
              :disabled="gitopsSaving"
              data-testid="gitops-save-btn"
            >
              {{ gitopsSaving ? '保存中...' : '保存绑定' }}
            </button>
            <button type="button" class="bank-btn" data-testid="gitops-cancel-btn" @click="cancelGitopsEditor">
              取消
            </button>
          </div>
        </form>
      </div>

      <div class="bank-panel">
        <h2>Gitea / Coolify GitOps 联动控制台</h2>
        <PaasGitopsPanel />
      </div>
    </section>

    <!-- 2. 分支与流水线 -->
    <section v-else-if="activeTab === 'pipelines'" class="bank-section" aria-label="流水线构建记录">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">可视化流水线与执行历史</p>
          <h1>分支与流水线 ({{ activeApp?.code || '—' }})</h1>
        </div>
      </div>

      <div v-if="activeApp" class="bank-panel">
        <VisualPipelineBuilder :app-id="activeApp.id" @run-changed="handleRunChanged" />
      </div>

      <div class="bank-panel">
        <h2>近期流水线执行记录</h2>
        <table class="bank-table" aria-label="研发交付数据表">
          <thead>
            <tr>
              <th>Run ID</th>
              <th>版本</th>
              <th>执行模式</th>
              <th>状态</th>
              <th>触发人</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in pipelineRuns" :key="run.id">
              <td class="mono">#{{ run.id }}</td>
              <td class="mono">{{ run.version_ref }}</td>
              <td class="mono">{{ run.execution_mode }}</td>
              <td>{{ run.status }}</td>
              <td>{{ run.submitted_by_username || run.triggered_by || '—' }}</td>
              <td class="mono">{{ fmtTime(run.started_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 3. 分层变量配置 -->
    <section v-else-if="activeTab === 'config'" class="bank-section" aria-label="应用配置管理">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">三维变量矩阵 (应用 × 环境 × 版本)</p>
          <h1>分层变量配置 ({{ activeApp?.code || '—' }})</h1>
        </div>
      </div>
      <div v-if="activeApp" class="bank-panel">
        <VariableManagerPanel :app-id="activeApp.id" />
      </div>
    </section>

    <!-- 4. 镜像仓库晋级 -->
    <section v-else-if="activeTab === 'images'" class="bank-section" aria-label="镜像仓库与版本">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">DEV → PREPROD → PROD 环境晋级</p>
          <h1>镜像仓库晋级 ({{ activeApp?.code || '—' }})</h1>
        </div>
      </div>
      <div class="bank-panel">
        <table class="bank-table" aria-label="研发交付数据表">
          <thead>
            <tr>
              <th>镜像仓库 / Tag</th>
              <th>当前环境</th>
              <th>SHA256 摘要</th>
              <th>来源环境</th>
              <th>晋级操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="img in images" :key="img.id">
              <td class="mono">{{ img.image_name }}:{{ img.image_tag }}</td>
              <td class="mono">{{ img.env }}</td>
              <td class="mono">{{ (img.image_digest || '').slice(0, 20) }}…</td>
              <td>{{ img.promoted_from_env || '—' }}</td>
              <td class="hub-actions">
                <button
                  v-if="img.env === 'dev'"
                  type="button"
                  class="bank-btn"
                  @click="handlePromoteImage(img, 'preprod')"
                >
                  晋级 PREPROD
                </button>
                <button
                  v-if="img.env === 'preprod'"
                  type="button"
                  class="bank-btn bank-btn-primary"
                  @click="handlePromoteImage(img, 'prod')"
                >
                  晋级 PROD
                </button>
                <span v-if="img.env === 'prod'" class="bank-muted">已投产</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 5. 软件制品库 -->
    <section v-else-if="activeTab === 'artifacts'" class="bank-section" aria-label="构建制品库">
      <div class="bank-page-head">
        <div>
          <p class="bank-kicker">受控软件制品与校验基线</p>
          <h1>软件制品库 ({{ activeApp?.code || '—' }})</h1>
        </div>
      </div>
      <div class="bank-panel">
        <table class="bank-table" aria-label="研发交付数据表">
          <thead>
            <tr>
              <th>制品名称</th>
              <th>版本</th>
              <th>类型</th>
              <th>状态</th>
              <th>SHA256</th>
              <th>更新时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="pkg in packages" :key="pkg.id">
              <td>{{ pkg.name }}</td>
              <td class="mono">{{ pkg.version }}</td>
              <td class="mono">{{ pkg.category }}</td>
              <td>{{ pkg.status }}</td>
              <td class="mono">{{ (pkg.sha256 || '').slice(0, 18) }}…</td>
              <td class="mono">{{ fmtTime(pkg.created_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <!-- 6. 应用中心 -->
    <section v-else-if="activeTab === 'app-center'" class="bank-section">
      <AppCenterView />
    </section>

    <!-- 7. 研发发布工作台（含变更比对 / 分层变量 / 标准流水线 / 冻结包 / PaaS GitOps / 旧版工具） -->
    <section v-else-if="activeTab === 'workbench'" class="bank-section">
      <DevReleaseHubView />
    </section>

    <!-- 8. 镜像仓库详情 -->
    <section v-else-if="activeTab === 'registry-pro'" class="bank-section">
      <ImageRegistryView />
    </section>

    <!-- 9. 制品库管理 -->
    <section v-else-if="activeTab === 'packages-pro'" class="bank-section">
      <SoftwarePackagesView />
    </section>

    <!-- 10. QA 质量门禁与 UAT 签字 -->
    <section v-else-if="activeTab === 'qa-gate'" class="bank-section" aria-label="质量门禁与 UAT 签字">
      <QualityGatePanel :app-code="activeApp?.code" />
    </section>

    <!-- 11. 版本发布全景时间线 -->
    <section v-else-if="activeTab === 'journey'" class="bank-section" aria-label="版本发布全景时间线">
      <ReleaseJourneyTimeline :app-code="activeApp?.code" />
    </section>
  </BankSubsystemShell>
</template>

<style scoped>
.hub-rail-tools {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hub-rail-input {
  width: 100%;
  border: 1px solid #111111;
  border-radius: 4px;
  padding: 5px 8px;
  font-size: 12px;
  background: rgba(255, 255, 255, 0.92);
  color: #111111;
}

.bank-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.bank-page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  border-bottom: 2px solid #111111;
  padding-bottom: 10px;
}

.bank-kicker {
  margin: 0;
  font-size: 12px;
  font-weight: 700;
  color: #dc4446;
}

.bank-page-head h1 {
  margin: 2px 0 0;
  font-size: 20px;
  font-weight: 800;
  color: #111111;
}

.hub-env-pills,
.hub-actions {
  display: flex;
  gap: 6px;
}

.bank-panel {
  border: 1px solid #d1d5db;
  background: #ffffff;
  padding: 14px 16px;
  overflow-x: auto;
}

.bank-panel h2 {
  margin: 0 0 12px;
  font-size: 15px;
  font-weight: 700;
  color: #111111;
}

.bank-param-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 16px;
  margin: 0;
}

.bank-param-grid dt {
  font-size: 12px;
  color: #4b5563;
  font-weight: 600;
}

.bank-param-grid dd {
  margin: 2px 0 0;
  font-size: 13px;
  color: #111111;
}

.bank-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.bank-table th,
.bank-table td {
  border-bottom: 1px solid #e5e7eb;
  padding: 8px 10px;
  text-align: left;
}

.bank-table th {
  background: #f9fafb;
  font-weight: 700;
  color: #111111;
  border-bottom: 1px solid #111111;
}

.bank-btn {
  border: 1px solid #111111;
  background: #ffffff;
  color: #111111;
  border-radius: 4px;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.bank-btn-primary {
  background: #111111;
  color: #ffffff;
}

.hub-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.hub-panel-head h2 {
  margin: 0;
}

.hub-gitops-form {
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid #e5e7eb;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hub-gitops-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.hub-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
  color: #374151;
}

.hub-field input {
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.hub-form-actions {
  display: flex;
  gap: 8px;
}

.mono {
  font-family: 'Cascadia Code', Consolas, monospace;
}

.bank-muted {
  color: #6b7280;
}
</style>
