<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { DabingStore } from '@/api/lottery'
import { useLotteryDates } from '@/composables/useLotteryDates'
import { TIME_SLOTS, addDays, drawTimeMinutes } from '@/utils/lotteryEntry'
import LotteryDateField from './LotteryDateField.vue'

/** Date, shop and time, all by tapping. */
const props = defineProps<{ stores: DabingStore[]; commonTimes: string[]; today: string }>()
const date = defineModel<string>('date', { required: true })
const storeId = defineModel<string>('storeId', { required: true })
const time = defineModel<string>('time', { required: true })

const { t } = useI18n()
const { shortDay } = useLotteryDates()

const nearDays = computed(() => ['today', 'tomorrow', 'dayAfter'].map((key, i) => ({ iso: addDays(props.today, i), label: t(`lottery.${key}`) })))
const isOtherDay = computed(() => !nearDays.value.some((day) => day.iso === date.value))

const wantAllTimes = ref(false)
const showAllTimes = computed(() => wantAllTimes.value || !props.commonTimes.length)
const shownTimes = computed(() => {
  const times = new Set([...props.commonTimes, ...(showAllTimes.value ? TIME_SLOTS : [])])
  if (time.value) times.add(time.value)
  return [...times].sort((a, b) => drawTimeMinutes(a) - drawTimeMinutes(b))
})

const typing = ref(false)
const typedTime = ref('')
function applyTypedTime() {
  const text = typedTime.value.normalize('NFKC').trim()
  if (!text) return
  time.value = text
  typedTime.value = ''
  typing.value = false
}
</script>

<template>
  <div class="lt-when">
    <h3 class="lt-label">{{ t('lottery.drawDate') }}</h3>
    <div class="lt-options">
      <button v-for="day in nearDays" :key="day.iso" type="button" class="lt-option" :aria-pressed="date === day.iso" @click="date = day.iso">
        <strong>{{ day.label }}</strong><small>{{ shortDay(day.iso) }}</small>
      </button>
      <LotteryDateField v-model="date" :label="t('lottery.otherDate')" class="lt-option" :class="{ 'is-on': isOtherDay }">
        <strong>{{ isOtherDay ? shortDay(date) : t('lottery.otherDate') }}</strong><small>{{ t(isOtherDay ? 'lottery.tapToChange' : 'lottery.openCalendar') }}</small>
      </LotteryDateField>
    </div>

    <h3 class="lt-label">{{ t('lottery.store') }}</h3>
    <div class="lt-options">
      <button v-for="store in stores" :key="store.id" type="button" class="lt-option" :aria-pressed="storeId === store.id" @click="storeId = store.id">
        <strong>{{ store.name }}</strong>
      </button>
    </div>

    <h3 class="lt-label">{{ t('lottery.drawTime') }}</h3>
    <div class="lt-options">
      <button v-for="slot in shownTimes" :key="slot" type="button" class="lt-option" :aria-pressed="time === slot" @click="time = slot"><strong>{{ slot }}</strong></button>
      <button v-if="showAllTimes" type="button" class="lt-option" :aria-pressed="time === ''" @click="time = ''"><strong>{{ t('lottery.timeUnset') }}</strong></button>
    </div>
    <div v-if="typing" class="lt-inline">
      <input v-model="typedTime" class="lt-input" type="text" enterkeyhint="done" maxlength="30" :placeholder="t('lottery.drawTimePlaceholder')" :aria-label="t('lottery.typeTime')" @keyup.enter="applyTypedTime">
      <button type="button" class="lt-btn" :disabled="!typedTime.trim()" @click="applyTypedTime">{{ t('common.confirm') }}</button>
    </div>
    <button v-else-if="showAllTimes" type="button" class="lt-btn is-wide" @click="typing = true">{{ t('lottery.typeTime') }}</button>
    <button v-else type="button" class="lt-btn is-wide" @click="wantAllTimes = true">{{ t('lottery.moreTimes') }}</button>
  </div>
</template>
