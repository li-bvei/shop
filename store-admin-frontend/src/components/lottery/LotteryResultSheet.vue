<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiErrorText } from '@/api/http'
import { saveKyotoResults, type KyotoRecord } from '@/api/lottery'
import type { PersonLike } from '@/utils/lotteryEntry'
import LotteryFullSheet from './LotteryFullSheet.vue'
import LotteryPeopleList from './LotteryPeopleList.vue'

/** Who was drawn in one 京都 batch: pick a product, tick its winners, go on
 * to the next product, save once. Names and phones come from the entries,
 * nothing is typed. */
const props = defineProps<{ modelValue: boolean; batchTitle: string; products: string[]; records: KyotoRecord[] }>()
const emit = defineEmits<{ close: []; saved: [count: number] }>()

const { t } = useI18n()
/** '' stands for "drawn", in a batch that names no products. */
const slots = computed(() => (props.products.length ? props.products : ['']))
const product = ref('')
const selected = ref<Record<string, string[]>>({})
/** As it was on opening: only what was changed here is sent, so that results
 * entered on another phone meanwhile stay. */
let before: Record<string, string[]> = {}
const saving = ref(false)
const problem = ref('')
watch(() => props.modelValue, (open) => {
  if (!open) return
  before = Object.fromEntries(slots.value.map((name) => [
    name, props.records.filter((row) => (name ? row.wonProducts.includes(name) : row.won)).map((row) => row.id),
  ]))
  selected.value = { ...before }
  product.value = slots.value[0]!
  problem.value = ''
})

const entries = computed<PersonLike[]>(() => props.records.map((row) => ({
  id: row.id, name: row.personName, phone: row.phone, phoneLastFour: row.phoneLastFour, lastUsed: null,
})))
const picked = computed(() => selected.value[product.value] ?? [])
const changes = computed(() => Object.entries(selected.value).map(([name, ids]) => ({
  product: name,
  won: ids.filter((id) => !before[name]!.includes(id)),
  notWon: before[name]!.filter((id) => !ids.includes(id)),
})).filter((row) => row.won.length + row.notWon.length > 0))
const total = computed(() => Object.values(selected.value).reduce((sum, ids) => sum + ids.length, 0))

function toggleAll(ids: string[], on: boolean) {
  const rest = picked.value.filter((id) => !ids.includes(id))
  selected.value = { ...selected.value, [product.value]: on ? [...rest, ...ids] : rest }
}
const toggle = (id: string) => toggleAll([id], !picked.value.includes(id))

async function save() {
  saving.value = true
  problem.value = ''
  try {
    await saveKyotoResults(changes.value)
    emit('saved', total.value)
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
      <p class="lt-count">{{ t(products.length ? 'lottery.pickWonByProduct' : 'lottery.pickWon') }}</p>
    </div>
    <div v-if="products.length" class="lt-chips is-sticky" role="group" :aria-label="t('lottery.products')">
      <button v-for="name in products" :key="name" type="button" class="lt-btn" :class="{ 'is-primary': product === name }" :aria-pressed="product === name" @click="product = name">{{ name }}<b>{{ selected[name]?.length ?? 0 }}</b></button>
    </div>
    <LotteryPeopleList :people="entries" :selected="picked" fixed by-name @toggle="toggle" @toggle-all="toggleAll" />
    <template #footer>
      <p v-if="problem" class="lt-problem" role="alert">{{ problem }}</p>
      <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="saving || !changes.length" @click="save">
        {{ saving ? t('lottery.saving') : t('lottery.saveWon', { count: total }) }}
      </button>
    </template>
  </LotteryFullSheet>
</template>
