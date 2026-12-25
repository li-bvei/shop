<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiErrorText } from '@/api/http'
import { createKyotoBatch, updateKyotoBatch, type KyotoDrawBatch } from '@/api/lottery'
import { useLotteryDates } from '@/composables/useLotteryDates'
import LotteryDateField from './LotteryDateField.vue'
import LotteryFullSheet from './LotteryFullSheet.vue'

const props = defineProps<{ modelValue: boolean; today: string }>()
const emit = defineEmits<{ close: []; saved: [batch: KyotoDrawBatch] }>()

const { t } = useI18n()
const { longDay } = useLotteryDates()

const editingId = ref('')
const form = reactive({ drawStartDate: '', drawEndDate: '', publishDate: '', label: '' })
const saving = ref(false)
const problem = ref('')

function start(batch: KyotoDrawBatch | null) {
  editingId.value = batch?.id ?? ''
  Object.assign(form, {
    drawStartDate: batch?.drawStartDate ?? props.today,
    drawEndDate: batch?.drawEndDate ?? props.today,
    publishDate: batch?.publishDate ?? props.today,
    label: batch?.label ?? '',
  })
  problem.value = ''
}
defineExpose({ start })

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

async function save() {
  if (saving.value) return
  saving.value = true
  problem.value = ''
  try {
    const payload = { ...form, label: form.label.trim() }
    emit('saved', editingId.value ? await updateKyotoBatch(editingId.value, payload) : await createKyotoBatch(payload))
  } catch (error) {
    problem.value = apiErrorText(error, 'lottery.saveFailed')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <LotteryFullSheet :model-value="modelValue" :title="t(editingId ? 'lottery.editBatch' : 'lottery.addBatch')" :close-label="t('lottery.close')" @close="emit('close')">
    <div class="lt-options is-single">
      <LotteryDateField :model-value="form.drawStartDate" :label="t('lottery.drawStartDate')" class="lt-option" @update:model-value="setStart"><small>{{ t('lottery.drawStartDate') }}</small><strong>{{ longDay(form.drawStartDate || today, today) }}</strong></LotteryDateField>
      <LotteryDateField :model-value="form.drawEndDate" :label="t('lottery.drawEndDate')" class="lt-option" @update:model-value="setEnd"><small>{{ t('lottery.drawEndDate') }}</small><strong>{{ longDay(form.drawEndDate || today, today) }}</strong></LotteryDateField>
      <LotteryDateField v-model="form.publishDate" :label="t('lottery.publishDate')" class="lt-option"><small>{{ t('lottery.publishDate') }}</small><strong>{{ longDay(form.publishDate || today, today) }}</strong></LotteryDateField>
    </div>
    <label class="lt-field"><span class="lt-label">{{ t('lottery.batchLabel') }}</span>
      <input v-model="form.label" class="lt-input" type="text" autocomplete="off" maxlength="100" enterkeyhint="done" :placeholder="t('lottery.batchLabelPlaceholder')">
    </label>
    <template #footer>
      <p v-if="problem" class="lt-problem" role="alert">{{ problem }}</p>
      <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="saving" @click="save">{{ t(saving ? 'lottery.saving' : 'common.save') }}</button>
    </template>
  </LotteryFullSheet>
</template>
