<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { itsmPortalApi, type OrganizationRecord, type ServiceCatalogRecord, type VendorRecord } from '@/api/itsmPortal'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { itsmErrorText } from '@/utils/itsmWorkbench'

type MdKind = 'org' | 'vendor' | 'service'

const CODE_RE = /^[A-Z][A-Z0-9]*(?:[._-][A-Z0-9]+)*$/

const auth = useAuthStore()
const canWrite = computed(() => auth.can('operator'))

const activeKind = ref<MdKind>('org')
const loading = ref(false)
const acting = ref(false)
const loadError = ref('')
const actionMsg = ref('')

const orgs = ref<OrganizationRecord[]>([])
const vendors = ref<VendorRecord[]>([])
const services = ref<ServiceCatalogRecord[]>([])

const modalOpen = ref(false)
const modalMode = ref<'create' | 'edit'>('create')
const editingId = ref<number | null>(null)
const modalError = ref('')
const form = reactive({
  code: '',
  name: '',
  owner: '',
  description: '',
  status: 'active',
  riskLevel: 'medium',
  contactRef: '',
  criticality: 'medium',
  owningOrgId: '',
  vendorId: '',
  ownerUsername: '',
})

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [o, v, s] = await Promise.all([
      itsmPortalApi.listOrganizations(),
      itsmPortalApi.listVendors(),
      itsmPortalApi.listServiceCatalog(),
    ])
    orgs.value = o.items || []
    vendors.value = v.items || []
    services.value = s.items || []
  } catch (err) {
    loadError.value = itsmErrorText(err, '主数据加载失败')
  } finally {
    loading.value = false
  }
}

function resetForm() {
  form.code = ''
  form.name = ''
  form.owner = ''
  form.description = ''
  form.status = 'active'
  form.riskLevel = 'medium'
  form.contactRef = ''
  form.criticality = 'medium'
  form.owningOrgId = orgs.value[0] ? String(orgs.value[0].id) : ''
  form.vendorId = vendors.value[0] ? String(vendors.value[0].id) : ''
  form.ownerUsername = ''
}

function openCreate() {
  resetForm()
  modalMode.value = 'create'
  editingId.value = null
  modalError.value = ''
  modalOpen.value = true
}

function openEditOrg(row: OrganizationRecord) {
  resetForm()
  modalMode.value = 'edit'
  editingId.value = row.id
  form.code = row.code
  form.name = row.name
  form.owner = row.owner
  form.description = row.description
  form.status = row.status
  modalError.value = ''
  modalOpen.value = true
}

function openEditVendor(row: VendorRecord) {
  resetForm()
  modalMode.value = 'edit'
  editingId.value = row.id
  form.code = row.code
  form.name = row.name
  form.riskLevel = row.risk_level
  form.contactRef = row.contact_ref
  form.description = row.description
  form.status = row.status
  modalError.value = ''
  modalOpen.value = true
}

function openEditService(row: ServiceCatalogRecord) {
  resetForm()
  modalMode.value = 'edit'
  editingId.value = row.id
  form.code = row.code
  form.name = row.name
  form.criticality = row.criticality
  form.owningOrgId = String(row.owning_org_id)
  form.vendorId = String(row.vendor_id)
  form.ownerUsername = row.owner_username
  form.description = row.description
  form.status = row.status
  modalError.value = ''
  modalOpen.value = true
}

function validateClient(): string {
  if (!form.name.trim()) return '名称 name 为必填项。'
  const normalizedCode = form.code.trim().toUpperCase()
  if (modalMode.value === 'create' && (!normalizedCode || normalizedCode.length < 2 || !CODE_RE.test(normalizedCode))) {
    return '编码 code 须以字母开头，2..64 位大写字母/数字及 . _ - 分隔（后端会自动转大写）。'
  }
  if (activeKind.value === 'service' && modalMode.value === 'create') {
    const orgId = Number(form.owningOrgId)
    const vendorId = Number(form.vendorId)
    if (!Number.isInteger(orgId) || orgId < 1 || !Number.isInteger(vendorId) || vendorId < 1) {
      return '服务目录必须选择真实存在的所属组织 owning_org_id 与供应商 vendor_id。'
    }
  }
  return ''
}

async function submitForm() {
  modalError.value = validateClient()
  if (modalError.value) return
  acting.value = true
  try {
    if (activeKind.value === 'org') {
      if (modalMode.value === 'create') {
        await itsmPortalApi.createOrganization({
          code: form.code.trim(),
          name: form.name.trim(),
          owner: form.owner.trim(),
          description: form.description.trim(),
        })
      } else if (editingId.value) {
        await itsmPortalApi.patchOrganization(editingId.value, {
          name: form.name.trim(),
          owner: form.owner.trim(),
          description: form.description.trim(),
          status: form.status,
        })
      }
      actionMsg.value =
        modalMode.value === 'create' ? '组织主数据已创建' : '组织主数据已更新（停用通过 status=inactive 软停用）'
    } else if (activeKind.value === 'vendor') {
      if (modalMode.value === 'create') {
        await itsmPortalApi.createVendor({
          code: form.code.trim(),
          name: form.name.trim(),
          risk_level: form.riskLevel,
          contact_ref: form.contactRef.trim(),
          description: form.description.trim(),
        })
      } else if (editingId.value) {
        await itsmPortalApi.patchVendor(editingId.value, {
          name: form.name.trim(),
          risk_level: form.riskLevel,
          contact_ref: form.contactRef.trim(),
          description: form.description.trim(),
          status: form.status,
        })
      }
      actionMsg.value = modalMode.value === 'create' ? '供应商主数据已创建' : '供应商主数据已更新'
    } else {
      if (modalMode.value === 'create') {
        await itsmPortalApi.createServiceCatalog({
          code: form.code.trim(),
          name: form.name.trim(),
          owning_org_id: Number(form.owningOrgId),
          vendor_id: Number(form.vendorId),
          criticality: form.criticality,
          owner_username: form.ownerUsername.trim(),
          description: form.description.trim(),
        })
      } else if (editingId.value) {
        await itsmPortalApi.patchServiceCatalog(editingId.value, {
          name: form.name.trim(),
          criticality: form.criticality,
          description: form.description.trim(),
          status: form.status,
        })
      }
      actionMsg.value = modalMode.value === 'create' ? '服务目录已创建' : '服务目录已更新'
    }
    modalOpen.value = false
    await loadAll()
  } catch (err) {
    // Server 422 / 409 validation & uniqueness details are surfaced verbatim.
    modalError.value = itsmErrorText(err, '保存主数据失败')
  } finally {
    acting.value = false
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="itsm-panel md-panel" data-testid="master-data-panel">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>主数据最小管理</h2>
          <span class="bank-card-meta">组织 / 供应商 / 服务目录真实 CRUD（更新与软停用走 PATCH，不伪造删除接口）</span>
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="md-refresh-btn" @click="loadAll">刷新</button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            :disabled="activeKind === 'service' && (orgs.length === 0 || vendors.length === 0)"
            :title="
              activeKind === 'service' && (orgs.length === 0 || vendors.length === 0)
                ? '请先创建组织与供应商主数据'
                : undefined
            "
            data-testid="md-new-btn"
            @click="openCreate"
          >
            新建{{ activeKind === 'org' ? '组织' : activeKind === 'vendor' ? '供应商' : '服务目录' }}
          </button>
        </div>
      </div>

      <div class="md-tabs" role="tablist" aria-label="主数据类型">
        <button
          type="button"
          role="tab"
          class="md-tab"
          :class="{ 'is-active': activeKind === 'org' }"
          :aria-selected="activeKind === 'org'"
          data-testid="md-tab-org"
          @click="activeKind = 'org'"
        >
          组织 ({{ orgs.length }})
        </button>
        <button
          type="button"
          role="tab"
          class="md-tab"
          :class="{ 'is-active': activeKind === 'vendor' }"
          :aria-selected="activeKind === 'vendor'"
          data-testid="md-tab-vendor"
          @click="activeKind = 'vendor'"
        >
          供应商 ({{ vendors.length }})
        </button>
        <button
          type="button"
          role="tab"
          class="md-tab"
          :class="{ 'is-active': activeKind === 'service' }"
          :aria-selected="activeKind === 'service'"
          data-testid="md-tab-service"
          @click="activeKind = 'service'"
        >
          服务目录 ({{ services.length }})
        </button>
      </div>

      <p v-if="actionMsg" class="md-ok" role="status" data-testid="md-action-msg">{{ actionMsg }}</p>
      <p v-if="loadError" class="md-error" role="alert" data-testid="md-load-error">{{ loadError }}</p>
      <p v-if="activeKind === 'service' && (orgs.length === 0 || vendors.length === 0)" class="bank-muted md-hint">
        提示：服务目录依赖组织与供应商外键，请先创建组织与供应商后再新建服务目录。
      </p>

      <div v-if="loading" class="bank-empty">加载中…</div>
      <div v-else-if="activeKind === 'org'" class="bank-table-wrap">
        <table class="bank-table" data-testid="md-org-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>编码</th>
              <th>名称</th>
              <th>负责人</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="orgs.length === 0">
              <td colspan="6" class="bank-empty">暂无组织主数据（默认安装零数据）</td>
            </tr>
            <tr v-for="o in orgs" :key="o.id" :data-testid="`md-org-row-${o.id}`">
              <td>{{ o.id }}</td>
              <td>
                <code>{{ o.code }}</code>
              </td>
              <td>{{ o.name }}</td>
              <td>{{ o.owner || '—' }}</td>
              <td>{{ o.status }}</td>
              <td>
                <button
                  v-if="canWrite"
                  type="button"
                  class="bank-btn is-sm"
                  :data-testid="`md-edit-org-${o.id}`"
                  @click="openEditOrg(o)"
                >
                  编辑/停用
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-else-if="activeKind === 'vendor'" class="bank-table-wrap">
        <table class="bank-table" data-testid="md-vendor-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>编码</th>
              <th>名称</th>
              <th>风险等级</th>
              <th>联系引用</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="vendors.length === 0">
              <td colspan="7" class="bank-empty">暂无供应商主数据</td>
            </tr>
            <tr v-for="v in vendors" :key="v.id" :data-testid="`md-vendor-row-${v.id}`">
              <td>{{ v.id }}</td>
              <td>
                <code>{{ v.code }}</code>
              </td>
              <td>{{ v.name }}</td>
              <td>{{ v.risk_level }}</td>
              <td>{{ v.contact_ref || '—' }}</td>
              <td>{{ v.status }}</td>
              <td>
                <button
                  v-if="canWrite"
                  type="button"
                  class="bank-btn is-sm"
                  :data-testid="`md-edit-vendor-${v.id}`"
                  @click="openEditVendor(v)"
                >
                  编辑/停用
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-else-if="!loading" class="bank-table-wrap">
        <table class="bank-table" data-testid="md-service-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>编码 / 名称</th>
              <th>所属组织</th>
              <th>供应商</th>
              <th>重要性</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="services.length === 0">
              <td colspan="7" class="bank-empty">暂无服务目录</td>
            </tr>
            <tr v-for="s in services" :key="s.id" :data-testid="`md-service-row-${s.id}`">
              <td>{{ s.id }}</td>
              <td>
                <code>{{ s.code }}</code> {{ s.name }}
              </td>
              <td>#{{ s.owning_org_id }}</td>
              <td>#{{ s.vendor_id }}</td>
              <td>{{ s.criticality }}</td>
              <td>{{ s.status }}</td>
              <td>
                <button
                  v-if="canWrite"
                  type="button"
                  class="bank-btn is-sm"
                  :data-testid="`md-edit-service-${s.id}`"
                  @click="openEditService(s)"
                >
                  编辑/停用
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <BaseModal
      v-if="modalOpen"
      :title="`${modalMode === 'create' ? '新建' : '编辑'}${activeKind === 'org' ? '组织' : activeKind === 'vendor' ? '供应商' : '服务目录'}`"
      width-class="max-w-lg"
      @close="modalOpen = false"
    >
      <div class="itsm-form-stack">
        <label>编码 code（不可变主数据编码，编辑时不修改）</label>
        <input
          v-model="form.code"
          class="bank-input"
          :disabled="modalMode === 'edit'"
          placeholder="大写字母开头，如 ORG-CORE"
          data-testid="md-form-code"
        />
        <label>名称 name *</label>
        <input v-model="form.name" class="bank-input" data-testid="md-form-name" />

        <template v-if="activeKind === 'org'">
          <label>负责人 owner</label>
          <input v-model="form.owner" class="bank-input" data-testid="md-form-owner" />
        </template>
        <template v-else-if="activeKind === 'vendor'">
          <label>风险等级 risk_level</label>
          <select v-model="form.riskLevel" class="bank-select">
            <option value="low">low</option>
            <option value="medium">medium</option>
            <option value="high">high</option>
            <option value="critical">critical</option>
          </select>
          <label>联系引用 contact_ref</label>
          <input v-model="form.contactRef" class="bank-input" />
        </template>
        <template v-else>
          <label>所属组织 owning_org_id *</label>
          <select
            v-model="form.owningOrgId"
            class="bank-select"
            :disabled="modalMode === 'edit'"
            data-testid="md-form-org"
          >
            <option value="" disabled>选择组织</option>
            <option v-for="o in orgs" :key="o.id" :value="String(o.id)">#{{ o.id }} {{ o.code }} {{ o.name }}</option>
          </select>
          <label>供应商 vendor_id *</label>
          <select
            v-model="form.vendorId"
            class="bank-select"
            :disabled="modalMode === 'edit'"
            data-testid="md-form-vendor"
          >
            <option value="" disabled>选择供应商</option>
            <option v-for="v in vendors" :key="v.id" :value="String(v.id)">
              #{{ v.id }} {{ v.code }} {{ v.name }}
            </option>
          </select>
          <label>重要性 criticality</label>
          <select v-model="form.criticality" class="bank-select">
            <option value="low">low</option>
            <option value="medium">medium</option>
            <option value="high">high</option>
            <option value="critical">critical</option>
          </select>
          <label v-if="modalMode === 'create'">负责人用户名 owner_username</label>
          <input v-if="modalMode === 'create'" v-model="form.ownerUsername" class="bank-input" />
        </template>

        <label>描述 description</label>
        <textarea v-model="form.description" class="bank-textarea" rows="2"></textarea>
        <template v-if="modalMode === 'edit'">
          <label>状态 status（inactive 表示软停用）</label>
          <select v-model="form.status" class="bank-select" data-testid="md-form-status">
            <option value="active">active 启用</option>
            <option value="inactive">inactive 停用</option>
          </select>
        </template>
        <p v-if="modalError" class="md-modal-error" role="alert" data-testid="md-form-error">{{ modalError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="modalOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="md-form-submit"
          @click="submitForm"
        >
          提交保存
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.itsm-panel {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.itsm-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.itsm-form-stack {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.md-tabs {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
  padding: 8px 14px 0;
  border-bottom: 1px solid #e2e5e9;
}
.md-tab {
  border: 1px solid transparent;
  border-bottom: none;
  background: transparent;
  padding: 8px 12px;
  cursor: pointer;
  font-size: 13px;
}
.md-tab.is-active {
  background: #fff;
  border-color: #dc4446;
  color: #8e1b1d;
  font-weight: 700;
}
.md-ok {
  margin: 8px 14px 0;
  padding: 8px 12px;
  background: #f0f7f1;
  color: #1f6b2e;
}
.md-error,
.md-modal-error {
  margin: 8px 14px;
  padding: 8px 12px;
  background: #fbeded;
  color: #8e1b1d;
  border: 1px solid #dc4446;
}
.md-modal-error {
  margin: 0;
}
.md-hint {
  margin: 8px 14px 0;
}
</style>
