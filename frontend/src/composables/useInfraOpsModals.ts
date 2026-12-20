import { reactive, ref, type ComputedRef, type Ref } from 'vue'
import {
  createMiddlewareParam,
  createNetworkPolicy,
  deleteMiddlewareParam,
  deleteNetworkPolicy,
  updateMiddlewareParam,
  updateNetworkPolicy,
  type InfraCluster,
  type MiddlewareParam,
  type NetworkPolicy,
} from '@/api/infraOps'
import { useInfraHostDrillModals } from '@/composables/useInfraHostDrillModals'
import { infraErrorMessage } from '@/utils/infraFormat'

interface InfraModalDeps {
  canWrite: ComputedRef<boolean>
  isAdmin: ComputedRef<boolean>
  activeClusterId: Ref<number | null>
  clusters: Ref<InfraCluster[]>
  busy: Ref<string>
  notify: (text: string, tone?: 'ok' | 'bad') => void
  loadClusterData: () => Promise<void>
  refreshClusters: () => Promise<void>
}

export function useInfraOpsModals(deps: InfraModalDeps) {
  const hostDrill = useInfraHostDrillModals(deps)

  const paramModal = ref(false)
  const editingParamId = ref<number | null>(null)
  const paramError = ref('')
  const paramForm = reactive({
    cluster_id: 0,
    component: 'Nginx',
    instance: '',
    env: '生产',
    param_key: '',
    param_value: '',
    unit: '',
    risk_level: 'medium',
    description: '',
  })

  function openParamModal(param?: MiddlewareParam): void {
    paramError.value = ''
    editingParamId.value = param?.id ?? null
    Object.assign(
      paramForm,
      param
        ? {
            cluster_id: param.cluster_id,
            component: param.component,
            instance: param.instance,
            env: param.env,
            param_key: param.param_key,
            param_value: param.param_value,
            unit: param.unit,
            risk_level: param.risk_level,
            description: param.description,
          }
        : {
            cluster_id: deps.activeClusterId.value ?? deps.clusters.value[0]?.id ?? 0,
            component: 'Nginx',
            instance: '',
            env: '生产',
            param_key: '',
            param_value: '',
            unit: '',
            risk_level: 'medium',
            description: '',
          },
    )
    paramModal.value = true
  }

  async function saveParam(): Promise<void> {
    paramError.value = ''
    if (!paramForm.param_key.trim() || !paramForm.param_value.trim()) {
      paramError.value = '参数键与参数值不能为空'
      return
    }
    if (!paramForm.cluster_id) {
      paramError.value = '请选择所属集群'
      return
    }
    try {
      if (editingParamId.value !== null) {
        await updateMiddlewareParam(editingParamId.value, {
          instance: paramForm.instance,
          env: paramForm.env,
          param_value: paramForm.param_value,
          unit: paramForm.unit,
          risk_level: paramForm.risk_level,
          description: paramForm.description,
        })
        deps.notify(`参数 ${paramForm.component}/${paramForm.param_key} 已更新`)
      } else {
        await createMiddlewareParam({ ...paramForm })
        deps.notify(`参数 ${paramForm.component}/${paramForm.param_key} 已新增`)
      }
      paramModal.value = false
      await deps.loadClusterData()
    } catch (err) {
      paramError.value = infraErrorMessage(err)
    }
  }

  async function removeParam(param: MiddlewareParam): Promise<void> {
    if (!deps.isAdmin.value || !window.confirm(`确认删除参数 ${param.component}/${param.param_key}？`)) return
    try {
      await deleteMiddlewareParam(param.id)
      deps.notify(`参数 ${param.param_key} 已删除`)
      await deps.loadClusterData()
    } catch (err) {
      deps.notify(infraErrorMessage(err), 'bad')
    }
  }

  const policyModal = ref(false)
  const editingPolicyId = ref<number | null>(null)
  const policyError = ref('')
  const policyForm = reactive({
    cluster_id: 0,
    name: '',
    kind: 'network',
    source: '',
    destination: '',
    port: 443 as number | null,
    protocol: 'TCP',
    action: 'allow',
    priority: 100,
    tls_mode: '',
    enabled: true,
    description: '',
  })

  function openPolicyModal(policy?: NetworkPolicy): void {
    policyError.value = ''
    editingPolicyId.value = policy?.id ?? null
    Object.assign(
      policyForm,
      policy
        ? {
            cluster_id: policy.cluster_id,
            name: policy.name,
            kind: policy.kind,
            source: policy.source,
            destination: policy.destination,
            port: policy.port,
            protocol: policy.protocol,
            action: policy.action,
            priority: policy.priority,
            tls_mode: policy.tls_mode,
            enabled: policy.enabled,
            description: policy.description,
          }
        : {
            cluster_id: deps.activeClusterId.value ?? deps.clusters.value[0]?.id ?? 0,
            name: '',
            kind: 'network',
            source: '',
            destination: '',
            port: 443,
            protocol: 'TCP',
            action: 'allow',
            priority: 100,
            tls_mode: '',
            enabled: true,
            description: '',
          },
    )
    policyModal.value = true
  }

  async function savePolicy(): Promise<void> {
    policyError.value = ''
    if (!policyForm.name.trim() || !policyForm.destination.trim()) {
      policyError.value = '策略名称与目标地址为必填项'
      return
    }
    if (policyForm.kind === 'network' && !policyForm.source.trim()) {
      policyError.value = '网络策略必须填写源地址 / CIDR'
      return
    }
    if (!policyForm.cluster_id) {
      policyError.value = '请选择所属集群'
      return
    }
    try {
      const payload = { ...policyForm, port: policyForm.port || null }
      if (editingPolicyId.value !== null) {
        await updateNetworkPolicy(editingPolicyId.value, payload)
        deps.notify(`策略「${policyForm.name}」已更新`)
      } else {
        await createNetworkPolicy(payload)
        deps.notify(`策略「${policyForm.name}」已新增`)
      }
      policyModal.value = false
      await deps.loadClusterData()
    } catch (err) {
      policyError.value = infraErrorMessage(err)
    }
  }

  async function togglePolicy(policy: NetworkPolicy): Promise<void> {
    if (!deps.canWrite.value) return
    try {
      await updateNetworkPolicy(policy.id, { enabled: !policy.enabled })
      deps.notify(`策略「${policy.name}」已${policy.enabled ? '停用' : '启用'}`)
      await deps.loadClusterData()
    } catch (err) {
      deps.notify(infraErrorMessage(err), 'bad')
    }
  }

  async function removePolicy(policy: NetworkPolicy): Promise<void> {
    if (!deps.isAdmin.value || !window.confirm(`确认删除策略「${policy.name}」？`)) return
    try {
      await deleteNetworkPolicy(policy.id)
      deps.notify(`策略「${policy.name}」已删除`)
      await deps.loadClusterData()
    } catch (err) {
      deps.notify(infraErrorMessage(err), 'bad')
    }
  }

  function syncClusterDefaults(cid: number | null, firstClusterId: number, activeName: string): void {
    if (!hostDrill.drillForm.name || !hostDrill.drillFormTouched.value) {
      hostDrill.drillForm.cluster_id = cid ?? firstClusterId
      if (!hostDrill.drillFormTouched.value) hostDrill.drillForm.name = `${activeName}灾备切换演练`
    }
    if (!paramForm.cluster_id) paramForm.cluster_id = cid ?? firstClusterId
    if (!policyForm.cluster_id) policyForm.cluster_id = cid ?? firstClusterId
  }

  return {
    ...hostDrill,
    paramModal,
    editingParamId,
    paramForm,
    paramError,
    openParamModal,
    saveParam,
    removeParam,
    policyModal,
    editingPolicyId,
    policyForm,
    policyError,
    openPolicyModal,
    savePolicy,
    togglePolicy,
    removePolicy,
    syncClusterDefaults,
  }
}
