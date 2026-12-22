<script setup lang="ts">
import { digitsOnly } from '@/utils/numericInput'
import { birthdayDaysInMonth } from '@/utils/birthday'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ApiError } from '@/api/http'
import {
  AlreadyRegisteredError,
  fetchStoreContext,
  getGuestToken,
  guestCheckin,
  liveQrProofFrom,
  register,
  type StoreContext,
} from '@/api/guest'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()

const storeToken = computed(() => (route.query.t as string) || '')
const submitting = ref(false)
const errorMsg = ref('')
// Why the automatic check-in of a returning customer did not happen. It used
// to be swallowed by a silent jump to the card page, so the customer
// believed they had checked in. `registerHere`: their card belongs to
// another chain, so this store's sign-up choice is shown with the notice.
const checkinFailure = ref<{ message: string; registerHere: boolean } | null>(null)

// First screen after scanning the store QR gives a new customer and a
// returning one equal footing: two choices, not a sign-up form with a
// buried "already have a card?" link. `?new` (or no store token) skips
// straight to the form.
const stage = ref<'choose' | 'form'>(route.query.new !== undefined ? 'form' : 'choose')

function goLogin() {
  const query: Record<string, string> = {}
  if (storeToken.value) query.t = storeToken.value
  const live = liveQrProofFrom(route.query)
  if (live) {
    query.w = live.w
    query.c = live.c
  }
  router.push({ name: 'guest-login', query })
}

// The chain's brand, resolved from the store-QR token — shown before the
// customer fills anything in so they know whose card they're opening.
const store = ref<StoreContext | null>(null)
const brandLogo = computed(() => store.value?.orgLogoUrl ?? '')
// Chain + branch, e.g. "○○グループ 心斎橋店" — shown next to the logo (not
// instead of it): a logo may be just a mark, so the name always appears.
const brandName = computed(() => {
  if (!store.value) return ''
  const chain = locale.value === 'ja' ? store.value.orgNameJa : store.value.orgNameZh
  const branch = locale.value === 'ja' ? store.value.branchNameJa : store.value.branchNameZh
  return [chain, branch].filter(Boolean).join(' ')
})

onMounted(async () => {
  if (!storeToken.value) return

  // Returning customer scanned a store QR — that's a self-service check-in,
  // not a re-registration. Record it (forwarding any in-store rotating
  // proof) and open their card.
  if (getGuestToken() && route.query.new === undefined) {
    try {
      const r = await guestCheckin(storeToken.value, liveQrProofFrom(route.query))
      router.replace({
        name: 'guest-card',
        query: { visited: r.alreadyCheckedIn ? 'again' : '1' },
      })
      return
    } catch (err) {
      const body = err instanceof ApiError ? JSON.stringify(err.body) : ''
      if (err instanceof ApiError && err.status === 404) {
        // The card saved on this phone no longer exists: treat as a new
        // visitor and show this store's normal first screen.
      } else if (body.includes('customer-outside-organization')) {
        checkinFailure.value = { message: t('guest.checkinOtherChain'), registerHere: true }
      } else {
        let message = t('guest.checkinFailed')
        if (body.includes('live-qr')) message = t('guest.checkinNeedsLiveQr')
        else if (body.includes('store-token-invalid')) message = t('guest.errStoreToken')
        checkinFailure.value = { message, registerHere: false }
        return
      }
    }
  }

  try {
    store.value = await fetchStoreContext(storeToken.value)
  } catch {
    /* a bad/closed token surfaces on submit — no need to pre-empt it here */
  }
})

const form = reactive({
  phone: '',
  name: '',
  birthdayMonth: '',
  birthdayDay: '',
  pin: '',
  consent: false,
})

const pinError = computed(() => form.pin.length > 0 && !/^\d{6}$/.test(form.pin))

const months = Array.from({ length: 12 }, (_, i) => i + 1)
const days = computed(() => Array.from({ length: birthdayDaysInMonth(form.birthdayMonth) }, (_, i) => i + 1))
// 1/31 → change the month to 4: the 31st no longer exists, so ask again.
watch(() => form.birthdayMonth, () => {
  if (Number(form.birthdayDay) > days.value.length) form.birthdayDay = ''
})

// Shown under the greyed-out button, so it's clear what's still missing.
const missingItems = computed(() => {
  const items: string[] = []
  if (form.phone.trim().length < 10) items.push(t('guest.phone'))
  if (!birthdayMd.value) items.push(t('guest.birthday'))
  if (!form.consent) items.push(t('guest.consentShort'))
  return items
})

const canSubmit = computed(
  () =>
    storeToken.value &&
    form.phone.trim().length >= 10 &&
    !!birthdayMd.value &&
    form.consent &&
    !pinError.value &&
    !submitting.value,
)

const birthdayMd = computed(() => {
  if (!form.birthdayMonth || !form.birthdayDay) return ''
  return `${String(form.birthdayMonth).padStart(2, '0')}-${String(form.birthdayDay).padStart(2, '0')}`
})

async function submit() {
  if (!canSubmit.value) return
  submitting.value = true
  errorMsg.value = ''
  try {
    await register({
      storeToken: storeToken.value,
      phone: form.phone.trim(),
      name: form.name.trim(),
      birthdayMd: birthdayMd.value,
      pin: form.pin,
      consent: form.consent,
    })
    router.replace({ name: 'guest-card', query: { welcome: '1' } })
  } catch (err) {
    if (err instanceof AlreadyRegisteredError) {
      // This number already has a card — send them to the recovery login.
      router.replace({ name: 'guest-login', query: { existing: '1' } })
      return
    }
    if (err instanceof ApiError) {
      const body = JSON.stringify(err.body)
      if (body.includes('store-token-invalid')) errorMsg.value = t('guest.errStoreToken')
      else if (body.includes('phone-invalid')) errorMsg.value = t('guest.errPhone')
      else if (body.includes('pin-too-common')) errorMsg.value = t('guest.errPinCommon')
      else if (body.includes('pin-must-be-6-digits')) errorMsg.value = t('guest.errPinFormat')
      else if (body.includes('consent')) errorMsg.value = t('guest.errConsent')
      else errorMsg.value = t('guest.errGeneric')
    } else {
      errorMsg.value = t('guest.errGeneric')
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="register-view">
    <div v-if="brandLogo || brandName" class="g-brand">
      <img v-if="brandLogo" :src="brandLogo" alt="" class="g-brand-logo" />
      <span v-if="brandName" class="g-brand-name">{{ brandName }}</span>
    </div>

    <section class="g-intro">
      <p class="g-eyebrow">{{ t('guest.eyebrowRegister') }}</p>
      <h1 class="g-title">{{ t('guest.registerTitle') }}</h1>
      <p class="g-lead">{{ stage === 'choose' ? t('guest.landingLead') : t('guest.registerLead') }}</p>
    </section>

    <div v-if="!storeToken" class="g-notice is-error">{{ t('guest.errStoreToken') }}</div>

    <template v-else-if="checkinFailure && !checkinFailure.registerHere">
      <div class="g-notice is-error" role="alert">{{ checkinFailure.message }}</div>
      <button type="button" class="g-btn-primary" @click="router.replace({ name: 'guest-card' })">
        {{ t('guest.openMyCard') }}
      </button>
    </template>

    <!-- Equal-weight choice: new customer / returning customer -->
    <template v-else-if="stage === 'choose'">
      <div v-if="checkinFailure" class="g-notice is-info" role="status">{{ checkinFailure.message }}</div>
      <div class="choice">
        <button type="button" class="choice-card" @click="stage = 'form'">
          <span class="choice-title">{{ t('guest.landingNew') }}</span>
          <span class="choice-sub">{{ t('guest.landingNewSub') }}</span>
        </button>
        <button type="button" class="choice-card" @click="goLogin">
          <span class="choice-title">{{ t('guest.landingHave') }}</span>
          <span class="choice-sub">{{ t('guest.landingHaveSub') }}</span>
        </button>
      </div>
    </template>

    <form v-else class="g-form" @submit.prevent="submit">
      <button type="button" class="g-back" @click="stage = 'choose'">← {{ t('common.back') }}</button>

      <label class="g-field">
        <span class="g-field-label">{{ t('guest.phone') }} <em class="g-req">{{ t('guest.required') }}</em></span>
        <input
          v-model="form.phone"
          class="g-input"
          type="tel"
          inputmode="numeric"
          autocomplete="tel"
          :placeholder="t('guest.phonePlaceholder')"
        />
      </label>

      <label class="g-field">
        <span class="g-field-label">{{ t('guest.name') }} <em class="g-opt">{{ t('guest.optional') }}</em></span>
        <input v-model="form.name" class="g-input" type="text" autocomplete="name" :placeholder="t('guest.namePlaceholder')" />
      </label>

      <div class="g-field">
        <span class="g-field-label">{{ t('guest.birthday') }} <em class="g-req">{{ t('guest.required') }}</em></span>
        <div class="g-date-row">
          <select v-model="form.birthdayMonth" class="g-select" :aria-label="t('guest.month')">
            <option value="">--</option>
            <option v-for="m in months" :key="m" :value="m">{{ m }}</option>
          </select>
          <span>{{ t('guest.month') }}</span>
          <select v-model="form.birthdayDay" class="g-select" :aria-label="t('guest.day')">
            <option value="">--</option>
            <option v-for="d in days" :key="d" :value="d">{{ d }}</option>
          </select>
          <span>{{ t('guest.day') }}</span>
        </div>
        <span class="g-hint">{{ t('guest.birthdayHintRequired') }}</span>
      </div>

      <label class="g-field">
        <span class="g-field-label">{{ t('guest.pin') }} <em class="g-opt">{{ t('guest.optional') }}</em></span>
        <input
          v-model="form.pin"
          class="g-input"
          type="text"
          inputmode="numeric"
          autocomplete="off"
          maxlength="6"
          :placeholder="t('guest.pinPlaceholder')"
          @input="form.pin = digitsOnly(form.pin, 6)"
        />
        <span class="g-hint" :class="{ 'is-error': pinError }">
          {{ pinError ? t('guest.errPinFormat') : t('guest.pinHint') }}
        </span>
      </label>

      <label class="g-consent">
        <input v-model="form.consent" type="checkbox" />
        <span>{{ t('guest.consent') }}</span>
      </label>

      <div v-if="errorMsg" class="g-notice is-error">{{ errorMsg }}</div>

      <button type="submit" class="g-btn-primary" :disabled="!canSubmit">
        {{ submitting ? t('guest.submitting') : t('guest.registerSubmit') }}
      </button>
      <p v-if="!submitting && missingItems.length" class="g-hint g-missing" aria-live="polite">
        {{ t('guest.stillNeeded', { items: missingItems.join('、') }) }}
      </p>
      <button type="button" class="g-link" @click="goLogin">{{ t('guest.haveCard') }}</button>
    </form>
  </div>
</template>

<style scoped>
.register-view {
  padding-top: 4px;
}

/* Keep the parenthetical "(任意)" style label from the copy readable next to
   the tag chips. */
.g-field-label {
  flex-wrap: wrap;
}

/* ---- new / returning choice (equal weight) ------------------------------- */

.choice {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.choice-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-height: 72px;
  padding: 16px 18px;
  border: 1px solid var(--guest-field-border);
  border-radius: 14px;
  background: #fff;
  text-align: left;
  font: inherit;
  cursor: pointer;
}

.choice-card:active {
  background: var(--guest-soft);
}

.choice-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--guest-ink);
}

.choice-sub {
  font-size: 12px;
  color: var(--guest-muted);
}

.g-back {
  align-self: flex-start;
  margin-bottom: 4px;
  padding: 4px 0;
  border: none;
  background: transparent;
  color: var(--guest-muted);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
</style>
