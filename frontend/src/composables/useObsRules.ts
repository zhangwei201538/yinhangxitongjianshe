import { reactive, ref, type ComputedRef, type Ref } from 'vue'
import {
  createObsRoutingRule,
  createObsRule,
  deleteObsRoutingRule,
  deleteObsRule,
  evaluateObsRule,
  updateObsRoutingRule,
  updateObsRule,
  type ObsAlertRule,
  type ObsRoutingRule,
} from '@/api/obsCollab'
import { obsErrorMessage } from '@/utils/obsFormat'

interface ObsRuleDeps {
  activeApp: Ref<string>
  canWrite: ComputedRef<boolean>
  isAdmin: ComputedRef<boolean>
  notify: (text: string, tone?: 'ok' | 'bad') => void
  loadRules: () => Promise<void>
  loadRouting: () => Promise<void>
  loadOverview: () => Promise<void>
  loadIncidents: () => Promise<void>
}

export function useObsRules(deps: ObsRuleDeps) {
  const ruleModal = ref(false)
  const editingRuleId = ref<number | null>(null)
  const ruleError = ref('')
  const ruleForm = reactive({
    name: '',
    target: 'CBS',
    metric: '',
    operator: '>',
    threshold: 0,
    unit: '',
    duration_seconds: 300,
    severity: 'P2',
    enabled: true,
    channels: ['钉钉'] as string[],
  })

  function openRuleModal(rule?: ObsAlertRule): void {
    ruleError.value = ''
    editingRuleId.value = rule?.id ?? null
    Object.assign(
      ruleForm,
      rule
        ? {
            name: rule.name,
            target: rule.target,
            metric: rule.metric,
            operator: rule.operator,
            threshold: rule.threshold,
            unit: rule.unit,
            duration_seconds: rule.duration_seconds,
            severity: rule.severity,
            enabled: rule.enabled,
            channels: [...rule.channels],
          }
        : {
            name: '',
            target: deps.activeApp.value !== 'all' ? deps.activeApp.value : 'CBS',
            metric: '',
            operator: '>',
            threshold: 0,
            unit: '',
            duration_seconds: 300,
            severity: 'P2',
            enabled: true,
            channels: ['钉钉'],
          },
    )
    ruleModal.value = true
  }

  async function saveRule(): Promise<void> {
    ruleError.value = ''
    if (!ruleForm.name.trim() || !ruleForm.metric.trim() || !ruleForm.target.trim()) {
      ruleError.value = '规则名称、监控目标与指标名称为必填项'
      return
    }
    if (!Number.isFinite(Number(ruleForm.threshold))) {
      ruleError.value = '阈值必须为有效数值'
      return
    }
    try {
      const payload = {
        ...ruleForm,
        threshold: Number(ruleForm.threshold),
        duration_seconds: Number(ruleForm.duration_seconds),
      }
      if (editingRuleId.value !== null) {
        await updateObsRule(editingRuleId.value, payload)
        deps.notify(`告警规则「${ruleForm.name}」已更新`)
      } else {
        await createObsRule(payload)
        deps.notify(`告警规则「${ruleForm.name}」已创建`)
      }
      ruleModal.value = false
      await Promise.all([deps.loadRules(), deps.loadOverview()])
    } catch (err) {
      ruleError.value = obsErrorMessage(err)
    }
  }

  async function toggleRule(rule: ObsAlertRule): Promise<void> {
    if (!deps.canWrite.value) return
    try {
      await updateObsRule(rule.id, { enabled: !rule.enabled })
      deps.notify(`规则「${rule.name}」已${rule.enabled ? '停用' : '启用'}`)
      await Promise.all([deps.loadRules(), deps.loadOverview()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  async function removeRule(rule: ObsAlertRule): Promise<void> {
    if (!deps.isAdmin.value || !window.confirm(`确认删除告警规则「${rule.name}」？`)) return
    try {
      await deleteObsRule(rule.id)
      deps.notify(`告警规则「${rule.name}」已删除`)
      await Promise.all([deps.loadRules(), deps.loadOverview()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  const evalModal = ref(false)
  const evalRule = ref<ObsAlertRule | null>(null)
  const evalForm = reactive({ value: 0, create_incident: false })
  const evalResult = ref('')
  const evalError = ref('')

  function openEvalModal(rule: ObsAlertRule): void {
    evalRule.value = rule
    evalForm.value = rule.threshold
    evalForm.create_incident = false
    evalResult.value = ''
    evalError.value = ''
    evalModal.value = true
  }

  async function submitEvaluate(): Promise<void> {
    if (!evalRule.value) return
    evalError.value = ''
    evalResult.value = ''
    try {
      const res = await evaluateObsRule(evalRule.value.id, {
        value: Number(evalForm.value),
        create_incident: evalForm.create_incident,
      })
      const routes = res.matched_routing_rules.map((r) => `${r.name} → ${r.channels.join('/')}`).join('；')
      evalResult.value = res.firing
        ? `触发告警：${res.rule.metric} = ${evalForm.value}${res.rule.unit}，命中 ${res.matched_routing_rules.length} 条路由${routes ? `（${routes}）` : ''}${res.incident ? `；事件 ${res.incident.code}` : ''}`
        : `未触发：${res.rule.metric} = ${evalForm.value}${res.rule.unit}，规则保持正常状态`
      await Promise.all([deps.loadRules(), deps.loadOverview(), deps.loadIncidents()])
    } catch (err) {
      evalError.value = obsErrorMessage(err)
    }
  }

  const routingModal = ref(false)
  const editingRoutingId = ref<number | null>(null)
  const routingError = ref('')
  const routingForm = reactive({
    name: '',
    match_severity: '',
    match_target: '',
    channels: ['钉钉'] as string[],
    dedup_window_seconds: 300,
    enabled: true,
    description: '',
  })

  function openRoutingModal(route?: ObsRoutingRule): void {
    routingError.value = ''
    editingRoutingId.value = route?.id ?? null
    Object.assign(
      routingForm,
      route
        ? {
            name: route.name,
            match_severity: route.match_severity,
            match_target: route.match_target,
            channels: [...route.channels],
            dedup_window_seconds: route.dedup_window_seconds,
            enabled: route.enabled,
            description: route.description,
          }
        : {
            name: '',
            match_severity: '',
            match_target: '',
            channels: ['钉钉'],
            dedup_window_seconds: 300,
            enabled: true,
            description: '',
          },
    )
    routingModal.value = true
  }

  async function saveRouting(): Promise<void> {
    routingError.value = ''
    if (!routingForm.name.trim()) {
      routingError.value = '请填写路由规则名称'
      return
    }
    try {
      const payload = { ...routingForm, dedup_window_seconds: Number(routingForm.dedup_window_seconds) }
      if (editingRoutingId.value !== null) {
        await updateObsRoutingRule(editingRoutingId.value, payload)
        deps.notify(`路由规则「${routingForm.name}」已更新`)
      } else {
        await createObsRoutingRule(payload)
        deps.notify(`路由规则「${routingForm.name}」已创建`)
      }
      routingModal.value = false
      await Promise.all([deps.loadRouting(), deps.loadOverview()])
    } catch (err) {
      routingError.value = obsErrorMessage(err)
    }
  }

  async function toggleRouting(route: ObsRoutingRule): Promise<void> {
    if (!deps.canWrite.value) return
    try {
      await updateObsRoutingRule(route.id, { enabled: !route.enabled })
      deps.notify(`路由规则「${route.name}」已${route.enabled ? '停用' : '启用'}`)
      await Promise.all([deps.loadRouting(), deps.loadOverview()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  async function removeRouting(route: ObsRoutingRule): Promise<void> {
    if (!deps.isAdmin.value || !window.confirm(`确认删除路由规则「${route.name}」？`)) return
    try {
      await deleteObsRoutingRule(route.id)
      deps.notify(`路由规则「${route.name}」已删除`)
      await Promise.all([deps.loadRouting(), deps.loadOverview()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  return {
    ruleModal,
    editingRuleId,
    ruleError,
    ruleForm,
    openRuleModal,
    saveRule,
    toggleRule,
    removeRule,
    evalModal,
    evalRule,
    evalForm,
    evalResult,
    evalError,
    openEvalModal,
    submitEvaluate,
    routingModal,
    editingRoutingId,
    routingError,
    routingForm,
    openRoutingModal,
    saveRouting,
    toggleRouting,
    removeRouting,
  }
}
