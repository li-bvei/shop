<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Check, EditPen } from '@element-plus/icons-vue'
import { ApiError, apiErrorText } from '@/api/http'
import {
  createDabingRecord, createKyotoRecord, fetchDabingRecords, fetchKyotoRecords,
  type DabingPerson, type DabingRecord, type DabingStore, type KyotoDrawBatch, type KyotoPerson,
} from '@/api/lottery'
import { useLotteryDates } from '@/composables/useLotteryDates'
import { useLotteryPhones } from '@/composables/useLotteryPhones'
import { splitPersonName } from '@/utils/lotteryEntry'
import LotteryFullSheet from './LotteryFullSheet.vue'
import LotteryPeopleList from './LotteryPeopleList.vue'
import LotteryWhenPicker from './LotteryWhenPicker.vue'

export type LotteryModule = 'dabing' | 'kyoto'
export interface EntryPreset { date: string; storeId?: string; time?: string; batchId?: string; personIds?: string[] }
export interface EntryResult { module: LotteryModule; ids: string[]; skipped: number; date: string; batchId: string; error: string }

/** "记一条": the date / shop / time of last time are already filled in, so
 * the usual entry is tapping people and saving. */
const props = defineProps<{
  modelValue: boolean
  module: LotteryModule
  today: string
  stores: DabingStore[]
  batches: KyotoDrawBatch[]
  dabingPeople: DabingPerson[]
  kyotoPeople: KyotoPerson[]
  commonTimes: string[]
}>()
const emit = defineEmits<{ close: []; saved: [result: EntryResult]; addPerson: [name: string] }>()

const { t } = useI18n()
const { shortDay, longDay, batchName } = useLotteryDates()
const { describePhone } = useLotteryPhones()

const STORE_KEY = 'lottery_dabing_store'
const TIME_KEY = 'lottery_dabing_time'

const date = ref(props.today)
const storeId = ref('')
const time = ref('')
const batchId = ref('')
const selected = ref<string[]>([])
const editingWhen = ref(false)
const saving = ref(false)

/** Called just before the sheet opens. */
function start(preset: EntryPreset) {
  const storedStore = localStorage.getItem(STORE_KEY) ?? ''
  const hasStore = (id: string) => props.stores.some((store) => store.id === id)
  const firstTime = !hasStore(preset.storeId ?? storedStore)
  date.value = preset.date
  storeId.value = [preset.storeId ?? '', storedStore].find(hasStore) ?? props.stores[0]?.id ?? ''
  time.value = preset.time ?? localStorage.getItem(TIME_KEY) ?? ''
  batchId.value = preset.batchId || props.batches[0]?.id || ''
  selected.value = [...(preset.personIds ?? [])]
  editingWhen.value = props.module === 'dabing' && (firstTime || !time.value)
}
function select(id: string) {
  if (!selected.value.includes(id)) selected.value.push(id)
}
function toggle(id: string) {
  if (selected.value.includes(id)) selected.value = selected.value.filter((other) => other !== id)
  else selected.value.push(id)
}
defineExpose({ start, select })

const storeName = computed(() => props.stores.find((store) => store.id === storeId.value)?.name ?? '—')
const people = computed<(DabingPerson | KyotoPerson)[]>(() => (props.module === 'dabing' ? props.dabingPeople : props.kyotoPeople))
const chosen = computed(() => selected.value.flatMap((id) => people.value.filter((person) => person.id === id)))

// ---- who already has a record on that day / in that batch ----
const dayRecords = ref<DabingRecord[]>([])
const batchPersonIds = ref<string[]>([])
let lookup = 0
watch([() => props.modelValue, () => props.module, date, batchId], async () => {
  const ticket = ++lookup
  dayRecords.value = []
  batchPersonIds.value = []
  if (!props.modelValue) return
  // Only a hint next to the names; the server rejects a real duplicate.
  try {
    if (props.module === 'dabing') {
      const rows = await fetchDabingRecords({ date: date.value })
      if (ticket === lookup) dayRecords.value = rows
    } else if (batchId.value) {
      const rows = await fetchKyotoRecords({ batchId: batchId.value })
      if (ticket === lookup) batchPersonIds.value = rows.map((row) => row.personId)
    }
  } catch { /* entry still works without the hint */ }
})
const locked = computed(() => (props.module === 'kyoto'
  ? batchPersonIds.value
  : dayRecords.value.filter((row) => row.storeId === storeId.value && row.drawTime === time.value).map((row) => row.personId)))
const notes = computed(() => {
  const result: Record<string, string> = {}
  if (props.module === 'kyoto') for (const id of batchPersonIds.value) result[id] = t('lottery.alreadyInBatch')
  for (const row of dayRecords.value) {
    const slot = `${row.storeName} ${row.drawTime}`.trim()
    result[row.personId] = result[row.personId] ? `${result[row.personId]}、${slot}` : t('lottery.alreadyThatDay', { slot })
  }
  return result
})

// ---- save ----
const isDuplicate = (error: unknown) => error instanceof ApiError && error.messages().includes('record-already-exists')

async function save() {
  if (saving.value || !selected.value.length) return
  saving.value = true
  const result: EntryResult = { module: props.module, ids: [], skipped: 0, date: date.value, batchId: batchId.value, error: '' }
  try {
    for (const personId of selected.value.slice()) {
      try {
        const record = props.module === 'dabing'
          ? await createDabingRecord({ storeId: storeId.value, personId, drawDate: date.value, drawTime: time.value })
          : await createKyotoRecord({ batchId: batchId.value, personId })
        result.ids.push(record.id)
      } catch (error) {
        if (!isDuplicate(error)) { result.error = apiErrorText(error, 'lottery.saveFailed'); break }
        result.skipped += 1
      }
      // What failed stays ticked, so saving again only sends the rest.
      selected.value = selected.value.filter((id) => id !== personId)
    }
  } finally {
    saving.value = false
  }
  if (props.module === 'dabing' && result.ids.length) {
    localStorage.setItem(STORE_KEY, storeId.value)
    localStorage.setItem(TIME_KEY, time.value)
  }
  emit('saved', result)
}
</script>

<template>
  <LotteryFullSheet :model-value="modelValue" :title="t(module === 'dabing' ? 'lottery.newDabing' : 'lottery.newKyoto')" :close-label="t('lottery.close')" @close="emit('close')">
    <template v-if="module === 'dabing'">
      <div v-if="editingWhen" class="lt-card">
        <LotteryWhenPicker v-model:date="date" v-model:store-id="storeId" v-model:time="time" :stores="stores" :common-times="commonTimes" :today="today" />
        <button type="button" class="lt-btn is-primary is-wide" @click="editingWhen = false"><el-icon :size="22"><Check /></el-icon>{{ t('lottery.whenDone') }}</button>
      </div>
      <button v-else type="button" class="lt-card lt-summary" @click="editingWhen = true">
        <span><strong>{{ shortDay(date) }}</strong><strong>{{ storeName }} · {{ time || t('lottery.timeUnset') }}</strong></span>
        <span class="lt-summary-edit"><el-icon :size="22"><EditPen /></el-icon>{{ t('lottery.change') }}</span>
      </button>
    </template>
    <div v-else class="lt-card">
      <h3 class="lt-label">{{ t('lottery.drawBatch') }}</h3>
      <div class="lt-options is-single">
        <button v-for="batch in batches" :key="batch.id" type="button" class="lt-option" :aria-pressed="batchId === batch.id" @click="batchId = batch.id">
          <strong>{{ batchName(batch.displayLabel, batch.drawStartDate, batch.drawEndDate) }}</strong><small>{{ t('lottery.publishOn', { day: longDay(batch.publishDate, today) }) }}</small>
        </button>
      </div>
    </div>

    <h3 class="lt-section">{{ t('lottery.pickPeople') }}</h3>
    <LotteryPeopleList
      :key="module" :people="people" :selected="selected" :notes="notes" :locked="locked"
      @toggle="toggle" @add="emit('addPerson', $event)"
    />

    <template #footer>
      <p v-if="chosen.length" class="lt-chosen"><strong v-if="module === 'dabing'">{{ shortDay(date) }} {{ storeName }} {{ time || t('lottery.timeUnset') }}<br></strong>{{ t('lottery.chosen') }}{{ chosen.map((person) => `${splitPersonName(person.name).name}（${describePhone(person)}）`).join('、') }}</p>
      <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="saving || !selected.length || (module === 'kyoto' && !batchId)" @click="save">
        {{ saving ? t('lottery.saving') : selected.length ? t('lottery.saveCount', { count: selected.length }) : t('lottery.pickFirst') }}
      </button>
    </template>
  </LotteryFullSheet>
</template>
