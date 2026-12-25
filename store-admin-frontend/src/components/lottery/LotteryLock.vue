<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError } from '@/api/http'
import { openLottery } from '@/api/lotteryHttp'
import { digitsOnly } from '@/utils/numericInput'

/** The page's own sign-in: one numeric passcode, entered once per device.
 * Success clears `lotteryLocked`, which the page watches. */
const { t } = useI18n()

const passcode = ref('')
const busy = ref(false)
const problem = ref('')
const ready = computed(() => passcode.value.length > 0 && !busy.value)

function onInput(event: Event) {
  const input = event.target as HTMLInputElement
  passcode.value = digitsOnly(input.value)
  input.value = passcode.value
  problem.value = ''
}

async function submit() {
  if (!ready.value) return
  busy.value = true
  problem.value = ''
  try {
    await openLottery(passcode.value)
  } catch (error) {
    const status = error instanceof ApiError ? error.status : 0
    problem.value = t(status === 400 ? 'lottery.passcodeWrong' : status === 429 ? 'lottery.passcodeTooMany' : 'lottery.loadFailed')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <!-- A plain numeric field, not type="password": the browser would offer the
       shop account's saved password here, or save this one over it. -->
  <form class="lt-lock" autocomplete="off" @submit.prevent="submit">
    <h1>{{ t('lottery.pageTitle') }}</h1>
    <label class="lt-field"><span class="lt-label">{{ t('lottery.passcode') }}</span>
      <input
        :value="passcode" class="lt-input lt-passcode" type="text" inputmode="numeric" name="lottery-passcode" autocomplete="off"
        maxlength="20" enterkeyhint="go" :aria-invalid="!!problem" aria-describedby="lt-passcode-help" @input="onInput"
      >
    </label>
    <p v-if="problem" class="lt-problem" role="alert">{{ problem }}</p>
    <p id="lt-passcode-help">{{ t('lottery.passcodeHelp') }}</p>
    <button type="submit" class="lt-btn is-primary is-wide is-big" :disabled="!ready">{{ t(busy ? 'lottery.checking' : 'lottery.enter') }}</button>
  </form>
</template>
