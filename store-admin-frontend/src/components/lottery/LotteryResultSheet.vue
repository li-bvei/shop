<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiErrorText } from '@/api/http'
import { saveKyotoResults, type KyotoRecord } from '@/api/lottery'
import type { PersonLike } from '@/utils/lotteryEntry'
import LotteryFullSheet from './LotteryFullSheet.vue'
import LotteryPeopleList from './LotteryPeopleList.vue'

/** Who was drawn in one 京都 batch: tick them among its entries. Names and
 * phones come from the entries, nothing is typed. */
const props = defineProps<{ modelValue: boolean; batchTitle: string; records: KyotoRecord[] }>()
const emit = defineEmits<{ close: []; saved: [count: number] }>()

const { t } = useI18n()
const selected = ref<string[]>([])
/** As it was on opening: only what was changed here is sent, so that results
 * entered on another phone meanwhile stay. */
let before: string[] = []
const saving = ref(false)
const problem = ref('')
watch(() => props.modelValue, (open) => {
  if (!open) return
  before = props.records.filter((row) => row.won).map((row) => row.id)
  selected.value = before
  problem.value = ''
})

const entries = computed<PersonLike[]>(() => props.records.map((row) => ({
  id: row.id, name: row.personName, phone: row.phone, phoneLastFour: row.phoneLastFour, lastUsed: null,
})))
const changes = computed(() => ({
  won: selected.value.filter((id) => !before.includes(id)),
  notWon: before.filter((id) => !selected.value.includes(id)),
}))
const changed = computed(() => changes.value.won.length + changes.value.notWon.length > 0)

function toggle(id: string) {
  selected.value = selected.value.includes(id) ? selected.value.filter((other) => other !== id) : [...selected.value, id]
}
async function save() {
  saving.value = true
  problem.value = ''
  try {
    await saveKyotoResults(changes.value)
    emit('saved', selected.value.length)
  } catch (error) {
    problem.value = apiErrorText(error, 'lottery.saveFailed')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <LotteryFullSheet :model-value="modelValue" :title="t('lottery.recordWon')" :close-label="t('lottery.close')" @close="emit('close')">
    <div>
      <h3 class="lt-section">{{ batchTitle }}</h3>
      <p class="lt-count">{{ t('lottery.pickWon') }}</p>
    </div>
    <LotteryPeopleList :people="entries" :selected="selected" fixed @toggle="toggle" />
    <template #footer>
      <p v-if="problem" class="lt-problem" role="alert">{{ problem }}</p>
      <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="saving || !changed" @click="save">
        {{ saving ? t('lottery.saving') : t('lottery.saveWon', { count: selected.length }) }}
      </button>
    </template>
  </LotteryFullSheet>
</template>
