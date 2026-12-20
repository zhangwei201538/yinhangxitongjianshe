<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import type { ObsAlertRule } from '@/api/obsCollab'
import type { useObsIncidentsWiki } from '@/composables/useObsIncidentsWiki'
import type { useObsRules } from '@/composables/useObsRules'

const ObsTraceModal = defineAsyncComponent(() => import('@/components/observability/ObsTraceModal.vue'))
const ObsRuleModal = defineAsyncComponent(() => import('@/components/observability/ObsRuleModal.vue'))
const ObsRoutingModal = defineAsyncComponent(() => import('@/components/observability/ObsRoutingModal.vue'))
const ObsEvalModal = defineAsyncComponent(() => import('@/components/observability/ObsEvalModal.vue'))
const ObsIncidentModal = defineAsyncComponent(() => import('@/components/observability/ObsIncidentModal.vue'))
const ObsShiftModal = defineAsyncComponent(() => import('@/components/observability/ObsShiftModal.vue'))
const ObsWikiModal = defineAsyncComponent(() => import('@/components/observability/ObsWikiModal.vue'))

defineProps<{
  rules: ObsAlertRule[]
  rulesCtrl: ReturnType<typeof useObsRules>
  incWiki: ReturnType<typeof useObsIncidentsWiki>
}>()

const emit = defineEmits<{
  close: [modal: 'trace' | 'rule' | 'routing' | 'eval' | 'incident' | 'shift' | 'wiki']
}>()
</script>

<template>
  <ObsTraceModal
    :open="incWiki.traceModal.value"
    :trace-detail="incWiki.traceDetail.value"
    :bar-style="incWiki.barStyle"
    @close="emit('close', 'trace')"
    @filter-by-trace="incWiki.filterByTrace"
  />
  <ObsRuleModal
    :open="rulesCtrl.ruleModal.value"
    :editing-rule-id="rulesCtrl.editingRuleId.value"
    :rule-form="rulesCtrl.ruleForm"
    :error="rulesCtrl.ruleError.value"
    @close="emit('close', 'rule')"
    @save="rulesCtrl.saveRule"
  />
  <ObsRoutingModal
    :open="rulesCtrl.routingModal.value"
    :editing-routing-id="rulesCtrl.editingRoutingId.value"
    :routing-form="rulesCtrl.routingForm"
    :error="rulesCtrl.routingError.value"
    @close="emit('close', 'routing')"
    @save="rulesCtrl.saveRouting"
  />
  <ObsEvalModal
    :open="rulesCtrl.evalModal.value"
    :eval-rule="rulesCtrl.evalRule.value"
    :eval-form="rulesCtrl.evalForm"
    :eval-result="rulesCtrl.evalResult.value"
    :error="rulesCtrl.evalError.value"
    @close="emit('close', 'eval')"
    @submit="rulesCtrl.submitEvaluate"
  />
  <ObsIncidentModal
    :open="incWiki.incidentModal.value"
    :rules="rules"
    :incident-form="incWiki.incidentForm"
    :error="incWiki.incidentError.value"
    @close="emit('close', 'incident')"
    @save="incWiki.saveIncident"
  />
  <ObsShiftModal
    :open="incWiki.shiftModal.value"
    :shift-form="incWiki.shiftForm"
    :error="incWiki.shiftError.value"
    @close="emit('close', 'shift')"
    @save="incWiki.saveShift"
  />
  <ObsWikiModal
    :open="incWiki.wikiModal.value"
    :editing-wiki-id="incWiki.editingWikiId.value"
    :wiki-form="incWiki.wikiForm"
    :error="incWiki.wikiError.value"
    @close="emit('close', 'wiki')"
    @save="incWiki.saveWiki"
  />
</template>
