import { reactive, ref, type ComputedRef, type Ref } from 'vue'
import {
  createDrDrill,
  createInfraHost,
  deleteInfraHost,
  executeDrDrill,
  rollbackDrDrill,
  updateInfraHost,
  type DrDrill,
  type InfraCluster,
  type InfraHost,
} from '@/api/infraOps'
import { infraErrorMessage } from '@/utils/infraFormat'

interface InfraHostDrillDeps {
  canWrite: ComputedRef<boolean>
  isAdmin: ComputedRef<boolean>
  activeClusterId: Ref<number | null>
  clusters: Ref<InfraCluster[]>
  busy: Ref<string>
  notify: (text: string, tone?: 'ok' | 'bad') => void
  loadClusterData: () => Promise<void>
  refreshClusters: () => Promise<void>
}

export function useInfraHostDrillModals(deps: InfraHostDrillDeps) {
  const hostModal = ref(false)
  const editingHostId = ref<number | null>(null)
  const hostFormError = ref('')
  const hostForm = reactive({
    cluster_id: 0,
    hostname: '',
    role: '应用节点',
    ip: '',
    port: 22,
    ssh_user: 'ops',
    conn_timeout: 10,
    tofu_policy: 'record',
    idc: '张江',
    env: '生产',
    spec: '',
    os_info: '',
    key_state: 'pending',
    fingerprint: '',
    status: 'online',
  })

  function openHostModal(host?: InfraHost): void {
    hostFormError.value = ''
    editingHostId.value = host?.id ?? null
    Object.assign(
      hostForm,
      host
        ? {
            cluster_id: host.cluster_id,
            hostname: host.hostname,
            role: host.role,
            ip: host.ip,
            port: host.port,
            ssh_user: host.ssh_user,
            conn_timeout: host.conn_timeout,
            tofu_policy: host.tofu_policy,
            idc: host.idc,
            env: host.env,
            spec: host.spec,
            os_info: host.os_info,
            key_state: host.key_state,
            fingerprint: host.fingerprint,
            status: host.status,
          }
        : {
            cluster_id: deps.activeClusterId.value ?? deps.clusters.value[0]?.id ?? 0,
            hostname: '',
            role: '应用节点',
            ip: '',
            port: 22,
            ssh_user: 'ops',
            conn_timeout: 10,
            tofu_policy: 'record',
            idc: '张江',
            env: '生产',
            spec: '',
            os_info: '',
            key_state: 'pending',
            fingerprint: '',
            status: 'online',
          },
    )
    hostModal.value = true
  }

  async function saveHost(): Promise<void> {
    if (!hostForm.hostname.trim() || !hostForm.ip.trim()) {
      hostFormError.value = '主机名与 IP 地址为必填项'
      return
    }
    if (!hostForm.cluster_id) {
      hostFormError.value = '请选择所属业务集群'
      return
    }
    try {
      if (editingHostId.value !== null) {
        await updateInfraHost(editingHostId.value, { ...hostForm, hostname: undefined })
        deps.notify(`主机 ${hostForm.hostname} 参数已更新`)
      } else {
        await createInfraHost({ ...hostForm })
        deps.notify(`主机 ${hostForm.hostname} 已纳管`)
      }
      hostModal.value = false
      await Promise.all([deps.loadClusterData(), deps.refreshClusters()])
    } catch (err) {
      hostFormError.value = infraErrorMessage(err)
    }
  }

  async function removeHost(host: InfraHost): Promise<void> {
    if (!deps.isAdmin.value || !window.confirm(`确认从 CMDB 移除主机 ${host.hostname} 及其巡检记录？`)) return
    try {
      await deleteInfraHost(host.id)
      deps.notify(`主机 ${host.hostname} 已移除`)
      await Promise.all([deps.loadClusterData(), deps.refreshClusters()])
    } catch (err) {
      deps.notify(infraErrorMessage(err), 'bad')
    }
  }

  const drillFormTouched = ref(false)
  const drillError = ref('')
  const drillForm = reactive({
    cluster_id: 0,
    name: '',
    mode: 'switchover',
    target_rpo_seconds: 0,
    target_rto_seconds: 300,
    note: '',
  })

  async function submitDrill(): Promise<void> {
    drillError.value = ''
    if (!drillForm.name.trim()) {
      drillError.value = '请填写演练名称'
      return
    }
    if (!drillForm.cluster_id) {
      drillError.value = '请选择演练集群'
      return
    }
    deps.busy.value = 'drill-create'
    try {
      const created = await createDrDrill({ ...drillForm })
      deps.notify(`演练计划 ${created.code} 已创建`)
      drillFormTouched.value = false
      drillForm.note = ''
      await deps.loadClusterData()
    } catch (err) {
      drillError.value = infraErrorMessage(err)
    } finally {
      deps.busy.value = ''
    }
  }

  async function runDrill(drill: DrDrill): Promise<void> {
    if (!deps.canWrite.value || !window.confirm(`确认执行灾备切换演练「${drill.name}」？`)) return
    deps.busy.value = `drill-${drill.id}`
    try {
      const done = await executeDrDrill(drill.id)
      deps.notify(`${done.code} 演练完成，实际 RTO ${done.actual_rto_seconds}s / 目标 ${done.target_rto_seconds}s`)
      await deps.loadClusterData()
    } catch (err) {
      deps.notify(infraErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  async function rollbackDrillAction(drill: DrDrill): Promise<void> {
    if (!deps.canWrite.value || !window.confirm(`确认对「${drill.name}」执行回切并恢复主集群？`)) return
    deps.busy.value = `drill-${drill.id}`
    try {
      await rollbackDrDrill(drill.id)
      deps.notify(`${drill.code} 已回切，主集群恢复完成`)
      await deps.loadClusterData()
    } catch (err) {
      deps.notify(infraErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  return {
    hostModal,
    editingHostId,
    hostForm,
    hostFormError,
    openHostModal,
    saveHost,
    removeHost,
    drillFormTouched,
    drillForm,
    drillError,
    submitDrill,
    runDrill,
    rollbackDrillAction,
  }
}
