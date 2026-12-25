<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiErrorText } from '@/api/http'
import {
  createDabingPerson, createKyotoPerson, updateDabingPerson, updateKyotoPerson, type DabingPerson, type KyotoPerson,
} from '@/api/lottery'
import { toHalfWidth } from '@/utils/numericInput'
import type { LotteryModule } from './LotteryEntrySheet.vue'
import LotteryFullSheet from './LotteryFullSheet.vue'

/** Add or correct one person / phone. Only the name must be typed. */
const props = defineProps<{ modelValue: boolean; module: LotteryModule; dabingPeople: DabingPerson[] }>()
const emit = defineEmits<{ close: []; saved: [person: DabingPerson | KyotoPerson, isNew: boolean] }>()

const { t } = useI18n()

const DEVICE_KEY = 'lottery_last_mobile_model'
const CONTACT_KEY = 'lottery_last_contact'
const DEVICE_CHOICES = 8

const editingId = ref('')
const form = reactive({ name: '', phone: '', mobileModel: '', contact: '', birthday: '', note: '' })
const showMore = ref(false)
const typingDevice = ref(false)
const saving = ref(false)
const problem = ref('')

/** Called just before the form opens: an existing person to correct, or the
 * fields already known for a new one. */
function start(person: Partial<DabingPerson> & { id?: string }) {
  editingId.value = person.id ?? ''
  const isNew = !person.id
  Object.assign(form, {
    name: person.name ?? '',
    phone: person.phone ?? '',
    mobileModel: person.mobileModel ?? (isNew ? localStorage.getItem(DEVICE_KEY) ?? '' : ''),
    contact: person.contact ?? (isNew ? localStorage.getItem(CONTACT_KEY) ?? '' : ''),
    birthday: person.birthday ?? '',
    note: person.note ?? '',
  })
  // A pre-filled value must be visible, never saved unseen.
  showMore.value = !!(form.note || (props.module === 'dabing' && (form.contact || form.birthday)))
  typingDevice.value = false
  problem.value = ''
}
defineExpose({ start })

const devices = computed(() => {
  const counts = new Map<string, number>()
  for (const person of props.dabingPeople) if (person.mobileModel) counts.set(person.mobileModel, (counts.get(person.mobileModel) ?? 0) + 1)
  const common = [...counts].sort((a, b) => b[1] - a[1]).slice(0, DEVICE_CHOICES).map(([name]) => name)
  return form.mobileModel && !typingDevice.value && !common.includes(form.mobileModel) ? [form.mobileModel, ...common] : common
})
function pickDevice(name: string) {
  typingDevice.value = false
  form.mobileModel = name
}
function remember(key: string, value: string) {
  if (value) localStorage.setItem(key, value)
  else localStorage.removeItem(key)
}

async function save() {
  if (saving.value) return
  const name = form.name.trim()
  if (!name) { problem.value = t('lottery.validateName'); return }
  saving.value = true
  problem.value = ''
  const phone = toHalfWidth(form.phone).trim()
  const note = form.note.trim()
  try {
    let person: DabingPerson | KyotoPerson
    if (props.module === 'dabing') {
      const payload = { name, phone, contact: form.contact.trim(), birthday: form.birthday || null, mobileModel: form.mobileModel.trim(), note }
      person = editingId.value ? await updateDabingPerson(editingId.value, payload) : await createDabingPerson(payload)
      if (!editingId.value) { remember(DEVICE_KEY, payload.mobileModel); remember(CONTACT_KEY, payload.contact) }
    } else {
      person = editingId.value ? await updateKyotoPerson(editingId.value, { name, phone, note }) : await createKyotoPerson({ name, phone, note })
    }
    emit('saved', person, !editingId.value)
  } catch (error) {
    problem.value = apiErrorText(error, 'lottery.saveFailed')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <LotteryFullSheet :model-value="modelValue" :title="t(editingId ? 'lottery.editPerson' : 'lottery.addPerson')" :close-label="t('lottery.close')" @close="emit('close')">
    <label class="lt-field"><span class="lt-label">{{ t('lottery.name') }}</span>
      <input v-model="form.name" class="lt-input" type="text" autocomplete="off" maxlength="100" enterkeyhint="next">
    </label>
    <label class="lt-field"><span class="lt-label">{{ t('lottery.phone') }}</span>
      <input v-model="form.phone" class="lt-input" type="tel" inputmode="tel" autocomplete="off" maxlength="30" enterkeyhint="done">
    </label>

    <div v-if="module === 'dabing'" class="lt-field">
      <span class="lt-label">{{ t('lottery.mobileModel') }}</span>
      <div class="lt-options">
        <button v-for="device in devices" :key="device" type="button" class="lt-option" :aria-pressed="!typingDevice && form.mobileModel === device" @click="pickDevice(device)"><strong>{{ device }}</strong></button>
        <button type="button" class="lt-option" :aria-pressed="typingDevice" @click="typingDevice = true; form.mobileModel = ''"><strong>{{ t('lottery.otherDevice') }}</strong></button>
      </div>
      <input v-if="typingDevice" v-model="form.mobileModel" class="lt-input" type="text" autocomplete="off" maxlength="100" enterkeyhint="done" :aria-label="t('lottery.mobileModel')">
    </div>

    <button v-if="!showMore" type="button" class="lt-btn is-wide" @click="showMore = true">{{ t(module === 'dabing' ? 'lottery.moreFieldsDabing' : 'lottery.moreFieldsKyoto') }}</button>
    <template v-else>
      <template v-if="module === 'dabing'">
        <label class="lt-field"><span class="lt-label">{{ t('lottery.contact') }}</span>
          <input v-model="form.contact" class="lt-input" type="text" inputmode="email" autocapitalize="off" autocomplete="off" maxlength="160" enterkeyhint="next">
        </label>
        <label class="lt-field"><span class="lt-label">{{ t('lottery.birthday') }}</span>
          <input v-model="form.birthday" class="lt-input" type="date">
        </label>
      </template>
      <label class="lt-field"><span class="lt-label">{{ t('common.note') }}</span>
        <textarea v-model="form.note" class="lt-input" rows="2" />
      </label>
    </template>

    <template #footer>
      <p v-if="problem" class="lt-problem" role="alert">{{ problem }}</p>
      <button type="button" class="lt-btn is-primary is-wide is-big" :disabled="saving" @click="save">{{ t(saving ? 'lottery.saving' : 'common.save') }}</button>
    </template>
  </LotteryFullSheet>
</template>
