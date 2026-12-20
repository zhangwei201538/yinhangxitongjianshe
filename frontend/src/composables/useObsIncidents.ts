import { reactive, ref, type ComputedRef, type Ref } from 'vue'
import {
  ackObsIncidentResponder,
  addObsIncidentResponder,
  addObsIncidentTimeline,
  createObsIncident,
  fetchObsIncident,
  promoteObsIncidentToWiki,
  updateObsIncidentStatus,
  updateObsOncall,
  type ObsAlertRule,
  type ObsIncident,
  type ObsOncallShift,
} from '@/api/obsCollab'
import { fmtObsDuration, INCIDENT_STATUS, obsErrorMessage, type ObsTabId } from '@/utils/obsFormat'

interface ObsIncDeps {
  activeTab: Ref<ObsTabId>
  busy: Ref<string>
  canWrite: ComputedRef<boolean>
  currentUserName: ComputedRef<string>
  oncall: Ref<ObsOncallShift[]>
  notify: (text: string, tone?: 'ok' | 'bad') => void
  loadOverview: () => Promise<void>
  loadIncidents: () => Promise<void>
  loadOncall: () => Promise<void>
  loadWiki: () => Promise<void>
}

export function useObsIncidents(deps: ObsIncDeps) {
  const selectedIncidentId = ref<number | null>(null)
  const selectedIncident = ref<ObsIncident | null>(null)
  const incidentLoading = ref(false)
  const timelineText = ref('')
  const timelineKind = ref('human')
  const responderForm = reactive({ name: '', role: '处置成员', team: '' })

  async function selectIncident(id: number): Promise<void> {
    selectedIncidentId.value = id
    incidentLoading.value = true
    try {
      selectedIncident.value = await fetchObsIncident(id)
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    } finally {
      incidentLoading.value = false
    }
  }

  async function reloadIncident(): Promise<void> {
    if (selectedIncidentId.value !== null) await selectIncident(selectedIncidentId.value)
    await Promise.all([deps.loadIncidents(), deps.loadOverview()])
  }

  async function changeIncidentStatus(status: string): Promise<void> {
    if (!selectedIncident.value || !deps.canWrite.value) return
    deps.busy.value = `incident-status-${status}`
    try {
      selectedIncident.value = await updateObsIncidentStatus(selectedIncident.value.id, { status })
      deps.notify(`事件 ${selectedIncident.value.code} 状态已更新为「${INCIDENT_STATUS[status]?.label || status}」`)
      await Promise.all([deps.loadIncidents(), deps.loadOverview()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  async function submitTimeline(): Promise<void> {
    if (!selectedIncident.value || !timelineText.value.trim()) return
    deps.busy.value = 'timeline'
    try {
      await addObsIncidentTimeline(selectedIncident.value.id, {
        kind: timelineKind.value,
        text: timelineText.value.trim(),
      })
      timelineText.value = ''
      await reloadIncident()
      deps.notify('处置进展已追加')
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  async function ackResponder(responderId: number): Promise<void> {
    if (!selectedIncident.value) return
    try {
      await ackObsIncidentResponder(selectedIncident.value.id, responderId)
      await reloadIncident()
      deps.notify('响应人已确认响应')
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  async function submitResponder(): Promise<void> {
    if (!selectedIncident.value || !responderForm.name.trim()) {
      deps.notify('请填写响应人姓名', 'bad')
      return
    }
    try {
      await addObsIncidentResponder(selectedIncident.value.id, { ...responderForm })
      responderForm.name = ''
      responderForm.team = ''
      responderForm.role = '处置成员'
      await reloadIncident()
      deps.notify('响应人已添加')
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  async function promoteToWiki(): Promise<void> {
    if (!selectedIncident.value || !deps.canWrite.value) return
    deps.busy.value = 'promote-wiki'
    try {
      const res = await promoteObsIncidentToWiki(selectedIncident.value.id, { extra_notes: '' })
      selectedIncident.value = res.incident
      deps.notify(
        res.created
          ? `已沉淀为复盘 Wiki 文档 #${res.wiki_doc.id}《${res.wiki_doc.title}》`
          : `该事件已沉淀为 Wiki 文档 #${res.wiki_doc.id}`,
      )
      await Promise.all([deps.loadIncidents(), deps.loadWiki()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  const incidentModal = ref(false)
  const incidentError = ref('')
  const incidentForm = reactive({
    title: '',
    severity: 'P2',
    summary: '',
    commander: '',
    owner: '',
    impactText: '',
    systemsText: '',
    alert_rule_id: null as number | null,
  })

  function openIncidentModal(rule?: ObsAlertRule): void {
    incidentError.value = ''
    Object.assign(incidentForm, {
      title: rule ? `${rule.name}（${rule.target}）` : '',
      severity: rule?.severity || 'P2',
      summary: rule
        ? `规则 ${rule.code} 触发：${rule.metric} ${rule.operator} ${rule.threshold}${rule.unit}，持续 ${fmtObsDuration(rule.duration_seconds)}`
        : '',
      commander: deps.currentUserName.value,
      owner: '',
      impactText: '',
      systemsText: rule ? rule.target : '',
      alert_rule_id: rule?.id ?? null,
    })
    incidentModal.value = true
  }

  async function saveIncident(): Promise<void> {
    incidentError.value = ''
    if (!incidentForm.title.trim()) {
      incidentError.value = '请填写事件标题'
      return
    }
    try {
      const split = (s: string) =>
        s
          .split(/[,，]/)
          .map((x) => x.trim())
          .filter(Boolean)
      const created = await createObsIncident({
        title: incidentForm.title.trim(),
        severity: incidentForm.severity,
        summary: incidentForm.summary,
        commander: incidentForm.commander,
        owner: incidentForm.owner,
        impact: split(incidentForm.impactText),
        systems: split(incidentForm.systemsText),
        alert_rule_id: incidentForm.alert_rule_id,
      })
      incidentModal.value = false
      deps.notify(`应急事件 ${created.code} 已创建`)
      await deps.loadIncidents()
      await deps.loadOverview()
      selectedIncidentId.value = null
      deps.activeTab.value = 'incident'
      await selectIncident(created.id)
    } catch (err) {
      incidentError.value = obsErrorMessage(err)
    }
  }

  const shiftModal = ref(false)
  const shiftError = ref('')
  const shiftForm = reactive({
    shift_date: '',
    primary_name: '',
    secondary_name: '',
    phone_masked: '',
    change_note: '',
  })

  function openShiftModal(shift?: ObsOncallShift): void {
    shiftError.value = ''
    const today = new Date().toISOString().slice(0, 10)
    Object.assign(
      shiftForm,
      shift
        ? {
            shift_date: shift.shift_date,
            primary_name: shift.primary_name,
            secondary_name: shift.secondary_name,
            phone_masked: shift.phone_masked,
            change_note: '',
          }
        : {
            shift_date: deps.oncall.value.find((s) => s.shift_date === today)?.shift_date || today,
            primary_name: '',
            secondary_name: '',
            phone_masked: '',
            change_note: '',
          },
    )
    shiftModal.value = true
  }

  async function saveShift(): Promise<void> {
    shiftError.value = ''
    if (!shiftForm.shift_date || !shiftForm.primary_name.trim()) {
      shiftError.value = '请选择值班日期并填写主值班人'
      return
    }
    try {
      await updateObsOncall(shiftForm.shift_date, {
        primary_name: shiftForm.primary_name.trim(),
        secondary_name: shiftForm.secondary_name.trim(),
        phone_masked: shiftForm.phone_masked.trim(),
        change_note: shiftForm.change_note.trim(),
      })
      shiftModal.value = false
      deps.notify(`${shiftForm.shift_date} 值班安排已更新`)
      await Promise.all([deps.loadOncall(), deps.loadOverview()])
    } catch (err) {
      shiftError.value = obsErrorMessage(err)
    }
  }

  return {
    selectedIncidentId,
    selectedIncident,
    incidentLoading,
    timelineText,
    timelineKind,
    responderForm,
    selectIncident,
    changeIncidentStatus,
    submitTimeline,
    ackResponder,
    submitResponder,
    promoteToWiki,
    incidentModal,
    incidentError,
    incidentForm,
    openIncidentModal,
    saveIncident,
    shiftModal,
    shiftError,
    shiftForm,
    openShiftModal,
    saveShift,
  }
}
