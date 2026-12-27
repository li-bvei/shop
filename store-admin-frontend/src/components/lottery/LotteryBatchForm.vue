<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Close, Plus } from '@element-plus/icons-vue'
import { apiErrorText } from '@/api/http'
import { createKyotoBatch, fetchKyotoRecords, updateKyotoBatch, type KyotoDrawBatch, type KyotoPerson } from '@/api/lottery'
import { useLotteryDates } from '@/composables/useLotteryDates'
import LotteryDateField from './LotteryDateField.vue'
import LotteryFullSheet from './LotteryFullSheet.vue'
import LotteryPeopleList from './LotteryPeopleList.vue'

/** One 京都 draw: its days, its products and who enters, saved together. A
 * new one starts with everybody of the last draw ticked. */
const props = defineProps<{ modelValue: boolean; today: string; people: KyotoPerson[]; lastBatch: KyotoDrawBatch | undefined }>()
const emit = defineEmits<{ close: []; saved: [batch: KyotoDrawBatch, count: number]; addPerson: [name: string] }>()

const { t } = useI18n()
const { longDay } = useLotteryDates()

const editingId = ref('')
const form = reactive({ drawStartDate: '', drawEndDate: '', publishDate: '', label: '' })
const products = ref<string[]>([])
const typedProduct = ref('')
const selected = ref<string[]>([])
/** Who is in the saved batch already; empty for a new one. */
let before: string[] = []
/** Drawn entries cannot leave the batch. */
const drawn = ref<string[]>([])
const state = ref<'loading' | 'ready' | 'failed'>('loading')
const saving = ref(false)
const problem = ref('')
let ticket = 0

/** Called just before the form opens. */
async function start(batch: KyotoDrawBatch | null, personIds: string[] = []) {
  const mine = ++ticket
  editingId.value = batch?.id ?? ''
  Object.assign(form, {
    drawStartDate: batch?.drawStartDate ?? props.today,
    drawEndDate: batch?.drawEndDate ?? props.today,
    publishDate: batch?.publishDate ?? props.today,
    label: batch?.label ?? '',
  })
  products.value = [...(batch?.products ?? [])]
  typedProduct.value = ''
  selected.value = []
  before = []
  drawn.value = []
  problem.value = ''
  state.value = 'loading'
  const source = batch ?? props.lastBatch
  try {
    const rows = source ? await fetchKyotoRecords({ batchId: source.id }) : []
    if (mine !== ticket) return
    const ids = [...new Set(rows.map((row) => row.personId))]
    if (batch) {
      before = ids
      drawn.value = rows.filter((row) => row.won).map((row) => row.personId)
    }
    const known = new Set(props.people.map((person) => person.id))
    selected.value = [...new Set([...(batch ? ids : ids.filter((id) => known.has(id))), ...personIds, ...selected.value])]
    state.value = 'ready'
  } catch (error) {
    if (mine !== ticket) return
    problem.value = apiErrorText(error, 'lottery.loadFailed')
    state.value = 'failed'
  }
}
function toggleAll(ids: string[], on: boolean) {
  const rest = selected.value.filter((id) => !ids.includes(id))
  selected.value = on ? [...rest, ...ids] : rest
}
const toggle = (id: string) => toggleAll([id], !selected.value.includes(id))
defineExpose({ start, select: (id: string) => toggleAll([id], true) })

const notes = computed(() => Object.fromEntries(drawn.value.map((id) => [id, t('lottery.won')])))

// Moving the start past the end drags the later dates along, so the usual
// case never ends in an error message.
function setStart(value: string) {
  form.drawStartDate = value
  if (form.drawEndDate < value) setEnd(value)
}
function setEnd(value: string) {
  form.drawEndDate = value
  if (form.publishDate < value) form.publishDate = value
}

/** Several can be typed at once: "1号、4号、OP-18". */
function addProducts() {
  const names = typedProduct.value.split(/[、,，;；\n]/).map((name) => name.trim()).filter(Boolean)
  products.value = [...new Set([...products.value, ...names])]
  typedProduct.value = ''
}

async function save() {
  if (saving.value) return
  addProducts()
  saving.value = true
  problem.value = ''
  try {
    const payload = {
      ...form, label: form.label.trim(), products: products.value,
      addPeople: selected.value.filter((id) => !before.includes(id)),
      removePeople: before.filter((id) => !selected.value.includes(id)),
    }
    emit('saved', editingId.value ? await updateKyotoBatch(editingId.value, payload) : await createKyotoBatch(payload), selected.value.length)
  } catch (error) {
    problem.value = apiErrorText(error, 'lottery.saveFailed')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <LotteryFullSheet :model-value="modelValue" :title="t(editingId ? 'lottery.editBatch' : 'lottery.addBatch')" :close-label="t('lottery.close')" @close="emit('close')">
    <div class="lt-options">
      <LotteryDateField :model-value="form.drawStartDate" :label="t('lottery.drawStartDate')" class="lt-option" @update:model-value="setStart"><small>{{ t('lottery.drawStartDate') }}</small><strong>{{ longDay(form.drawStartDate || today, today) }}</strong></LotteryDateField>
      <LotteryDateField :model-value="form.drawEndDate" :label="t('lottery.drawEndDate')" class="lt-option" @update:model-value="setEnd"><small>{{ t('lottery.drawEndDate') }}</small><strong>{{ longDay(form.drawEndDate || today, today) }}</strong></LotteryDateField>
      <LotteryDateField v-model="form.publishDate" :label="t('lottery.publishDate')" class="lt-option is-full"><small>{{ t('lottery.publishDate') }}</small><strong>{{ longDay(form.publishDate || today, today) }}</strong></LotteryDateField>
    </div>
    <label v-if="editingId && form.label" class="lt-field"><span class="lt-label">{{ t('lottery.batchLabel') }}</span>
      <input v-model="form.label" class="lt-input" type="text" autocomplete="off" maxlength="100" enterkeyhint="done">
    </label>

    <div class="lt-field">
      <h3 class="lt-section">{{ t('lottery.products') }}</h3>
      <div v-if="products.length" class="lt-chips">
        <button v-for="name in products" :key="name" type="button" class="lt-btn" :aria-label="t('lottery.removeProduct', { name })" @click="products = products.filter((other) => other !== name)">{{ name }}<el-icon :size="20"><Close /></el-icon></button>
      </div>
      <form class="lt-inline" @submit.prevent="addProducts">
        <input v-model="typedProduct" class="lt-input" type="text" autocomplete="off" maxlength="200" enterkeyhint="done" :placeholder="t('lottery.productPlaceholder')" :aria-label="t('lottery.products')">
        <button type="submit" class="lt-btn" :disabled="!typedProduct.trim()"><el-icon :size="22"><Plus /></el-icon>{{ t('lottery.addProduct') }}</button>
      </form>
    </div>

    <div>
      <h3 class="lt-section">{{ t('lottery.entrants') }}</h3>
      <p v-if="!editingId && lastBatch" class="lt-count">{{ t('lottery.sameAsLast') }}</p>
    </div>
    <p v-if="state === 'loading'" class="lt-empty">{{ t('lottery.loading') }}</p>
    <LotteryPeopleList v-else-if="state === 'ready'" :people="people" :selected="selected" :locked="drawn" :notes="notes" by-name @toggle="toggle" @toggle-all="toggleAll" @add="emit('addPerson', $event)" />

    <template #footer>
      <p v-if="problem" class="lt-problem" role="alert">{{ problem }}</p>
      <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="saving || state !== 'ready'" @click="save">{{ saving ? t('lottery.saving') : t('lottery.savePhones', { count: selected.length }) }}</button>
    </template>
  </LotteryFullSheet>
</template>
