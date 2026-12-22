<script setup lang="ts">
import { digitsOnly } from '@/utils/numericInput'
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import confetti from 'canvas-confetti'
import {
  ArrowRight, Bell, Camera, Close, Coin, House, Location, Lock, MuteNotification, Present, Setting, Trophy,
} from '@element-plus/icons-vue'
import { ApiError } from '@/api/http'
import {
  SELF_SERVE_REWARD_TYPES,
  fetchCard,
  fetchPrizes,
  fetchRedemptions,
  guestCheckin,
  guestLogin,
  liveQrProofFrom,
  pulseCard,
  redeem,
  selfServeRedeem,
  setPin,
  useDrawChance,
  type DrawResult,
  type GuestCard,
  type GuestVoucher,
  type LiveQrProof,
  type RedemptionItem,
  type WheelPrize,
} from '@/api/guest'
import QrCanvas from '@/components/QrCanvas.vue'
import GuestBottomSheet from '@/components/guest/GuestBottomSheet.vue'
import GuestOnboarding from '@/components/GuestOnboarding.vue'
import AnimatedNumber from '@/components/AnimatedNumber.vue'
import WheelOfFortune from '@/components/WheelOfFortune.vue'
import SlideToConfirm from '@/components/SlideToConfirm.vue'
import QrScanner from '@/components/QrScanner.vue'
import type { AppLocale } from '@/i18n'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()

// Bottom-nav tabs — the card is a small app, not one long scroll.
type Tab = 'home' | 'visits' | 'settings'
const tab = ref<Tab>('home')

// Language, mirrored into localStorage like GuestShell does.
function setLang(next: AppLocale) {
  locale.value = next
  try {
    localStorage.setItem('pc_lang', next)
  } catch {
    /* ignore */
  }
}

const ONBOARDED_KEY = 'pc_onboarded'
function hasOnboarded() {
  try {
    return localStorage.getItem(ONBOARDED_KEY) === '1'
  } catch {
    return false
  }
}
const showOnboarding = ref(false)
function openOnboarding() {
  showOnboarding.value = true
}
function closeOnboarding() {
  showOnboarding.value = false
  try {
    localStorage.setItem(ONBOARDED_KEY, '1')
  } catch {
    /* ignore */
  }
  if (route.query.welcome) router.replace({ name: 'guest-card' })
}

function shortDateTime(iso: string) {
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return new Intl.DateTimeFormat('ja-JP', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Tokyo',
  }).format(dt)
}

function shortDate(iso: string) {
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return new Intl.DateTimeFormat('ja-JP', {
    year: 'numeric', month: 'numeric', day: 'numeric', timeZone: 'Asia/Tokyo',
  }).format(dt)
}

const card = ref<GuestCard | null>(null)
const loading = ref(true)
const loadError = ref(false)
const readonly = ref(route.query.readonly === '1')

const busy = ref(false)
// The member QR lives behind a primary button in a mobile sheet (never for
// readonly viewers, who must not be able to show a scannable member code).
const memberSheet = ref(false)
const drawResult = ref<DrawResult | null>(null)
const voucherModal = ref<GuestVoucher | null>(null)

// Lottery wheel
const wheelModal = ref(false)
const wheelSource = ref<'points' | 'chance'>('points')
const wheelPrizes = ref<WheelPrize[]>([])
const wheelRef = ref<InstanceType<typeof WheelOfFortune>>()

// ポイント交換所 catalog
const redemptions = ref<RedemptionItem[]>([])

// One-time "set a recovery PIN" prompt, shown on a full card that has none.
const pinPromptDismissed = ref(false)
const pinValue = ref('')
const pinSaving = ref(false)
const pinError = ref('')
const showPinPrompt = computed(
  () => !readonly.value && card.value != null && !card.value.hasPin && !pinPromptDismissed.value,
)

async function savePin() {
  if (!/^\d{6}$/.test(pinValue.value) || pinSaving.value) return
  pinSaving.value = true
  pinError.value = ''
  try {
    await setPin(pinValue.value)
    pinValue.value = ''
    pinPromptDismissed.value = true
    await load()
  } catch (err) {
    pinError.value =
      err instanceof ApiError && JSON.stringify(err.body).includes('pin-too-common')
        ? t('guest.errPinCommon')
        : t('guest.errPinFormat')
  } finally {
    pinSaving.value = false
  }
}

const stampFilled = computed(() => {
  const target = card.value?.stampTarget ?? 0
  if (!target) return 0
  return (card.value?.stampCount ?? 0) % target
})
const stampCells = computed(() => {
  const target = card.value?.stampTarget ?? 0
  return Array.from({ length: target }, (_, i) => i < stampFilled.value)
})

const c = computed(() => card.value?.campaign ?? {})
const orgLogo = computed(() => card.value?.orgLogoUrl ?? '')
const orgName = computed(() =>
  card.value ? (locale.value === 'ja' ? card.value.orgNameJa : card.value.orgNameZh) : '',
)
const branchName = computed(() =>
  card.value ? (locale.value === 'ja' ? card.value.branchNameJa : card.value.branchNameZh) : '',
)
/** "○○グループ 心斎橋店" — shown next to the logo, not instead of it (the
 *  logo may be just a mark), so the chain name always appears. */
const brandName = computed(() =>
  card.value ? [orgName.value, branchName.value].filter(Boolean).join(' ') : '',
)
const canDrawWithPoints = computed(
  () => !!c.value.hasPrizes && !!c.value.pointsPerDraw && (card.value?.pointsBalance ?? 0) >= c.value.pointsPerDraw,
)
const canRedeemVoucher = computed(
  () => !!c.value.pointsPerVoucher && (card.value?.pointsBalance ?? 0) >= c.value.pointsPerVoucher,
)
const activeVouchers = computed(() => card.value?.vouchers.filter((v) => v.status === 'active') ?? [])

// Show a short slice of the ledger by default; "もっと見る" reveals more.
const LEDGER_STEP = 8
const ledgerLimit = ref(LEDGER_STEP)
const shownLedger = computed(() => card.value?.ledger.slice(0, ledgerLimit.value) ?? [])
const hasMoreLedger = computed(() => (card.value?.ledger.length ?? 0) > ledgerLimit.value)

const reasonLabel = (reason: string) => t(`guest.reason.${reason}`, reason)

function newRequestId() {
  return `pc-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

// --- self-service check-in (scan the store QR from inside the app) ----------
const checkinScanning = ref(false)

function parseCheckinScan(payload: string): { token: string; live: LiveQrProof | null } {
  try {
    const u = new URL(payload)
    return { token: (u.searchParams.get('t') || payload).trim(), live: liveQrProofFrom(u.searchParams) }
  } catch {
    return { token: payload.trim(), live: null }
  }
}

// The camera hands every code it reads to this, and stays on until one is a
// store QR that checks in. Anything else (a menu QR, a stale live code) comes
// back as a message for the scanner to show instead of closing it.
async function onCheckinScan(payload: string): Promise<string | null> {
  const { token, live } = parseCheckinScan(payload)
  busy.value = true
  try {
    const r = await guestCheckin(token, live)
    bonusMsg.value = r.alreadyCheckedIn ? t('guest.checkinAgain') : t('guest.checkinWelcome')
    confettiKey.value += 1
    window.setTimeout(() => (bonusMsg.value = ''), 3400)
    await load()
    tab.value = 'home'
    return null
  } catch (err) {
    const body = err instanceof ApiError ? JSON.stringify(err.body) : ''
    if (body.includes('live-qr-required') || body.includes('live-qr-stale')) return t('guest.checkinNeedsLiveQr')
    if (body.includes('store-token-invalid')) return t('guest.checkinNotStoreQr')
    return t('guest.checkinFailed')
  } finally {
    busy.value = false
  }
}

async function load() {
  // The placeholder only stands in for the first load. A refresh (the 3 s
  // poll, after a spin or an exchange) keeps the card on screen: swapping it
  // out for 「読み込み中」 made the whole page flash and dropped focus.
  const firstLoad = !card.value
  if (firstLoad) loading.value = true
  loadError.value = false
  try {
    if (readonly.value) {
      const state = history.state as { phone?: string; birthdayMd?: string; org?: string }
      if (!state?.phone || !state?.birthdayMd) {
        router.replace({ name: 'guest-login' })
        return
      }
      const r = await guestLogin(state.phone, state.birthdayMd, state.org || undefined)
      if ('options' in r) {
        router.replace({ name: 'guest-login' })
        return
      }
      card.value = r.card
    } else {
      card.value = await fetchCard()
    }
    if (!readonly.value && card.value) {
      fetchRedemptions()
        .then((items) => (redemptions.value = items))
        .catch(() => {})
    }
    if (!readonly.value && card.value && route.query.welcome === '1' && !hasOnboarded()) {
      showOnboarding.value = true
    }
    // Came here from scanning the table QR (self-service check-in).
    if (!readonly.value && card.value && route.query.visited) {
      bonusMsg.value =
        route.query.visited === 'again' ? t('guest.checkinAgain') : t('guest.checkinWelcome')
      confettiKey.value += 1
      window.setTimeout(() => (bonusMsg.value = ''), 3400)
      router.replace({ name: 'guest-card' })
    }
  } catch {
    // A failed refresh keeps showing the card it already has.
    if (firstLoad) loadError.value = true
  } finally {
    loading.value = false
  }
}

const wheelPrizesError = ref(false)
const wheelPrizesLoading = ref(false)

async function loadWheelPrizes() {
  wheelPrizesLoading.value = true
  wheelPrizesError.value = false
  try {
    wheelPrizes.value = await fetchPrizes()
    if (wheelPrizes.value.length === 0) wheelPrizesError.value = true
  } catch {
    wheelPrizesError.value = true
  } finally {
    wheelPrizesLoading.value = false
  }
}

const SOUND_KEY = 'pc_wheel_sound'
const wheelSound = ref(false)
try {
  wheelSound.value = localStorage.getItem(SOUND_KEY) === '1'
} catch {
  /* ignore */
}
function toggleWheelSound() {
  wheelSound.value = !wheelSound.value
  try {
    localStorage.setItem(SOUND_KEY, wheelSound.value ? '1' : '0')
  } catch {
    /* ignore */
  }
}

async function openWheel(source: 'points' | 'chance') {
  if (busy.value || readonly.value) return
  wheelSource.value = source
  drawResult.value = null
  wheelModal.value = true
  // A failed or empty prize load must not leave a wheel that "spins" without
  // knowing where to land — the spin stays disabled until a retry succeeds.
  if (wheelPrizes.value.length === 0) await loadWheelPrizes()
}

const BRAND_CONFETTI = ['#06c755', '#05aa49', '#ffd166', '#e2483d', '#ffffff']

function celebrate() {
  // disableForReducedMotion: canvas-confetti itself skips the burst for
  // visitors who asked their OS for reduced motion.
  void confetti({
    particleCount: 140, spread: 85, startVelocity: 42, origin: { y: 0.62 }, colors: BRAND_CONFETTI,
    zIndex: 200, disableForReducedMotion: true,
  })
}

async function onWheelSpin() {
  if (busy.value || wheelPrizesError.value || !wheelRef.value?.ready) return
  busy.value = true
  try {
    const res =
      wheelSource.value === 'points'
        ? await redeem('draw', newRequestId())
        : await useDrawChance(newRequestId())
    const result = res.result ?? null
    // The backend already drew; the wheel only animates to that prize id. If
    // the id isn't on the wheel we loaded (prize list changed meanwhile),
    // reload once and retry, and otherwise show the result without a spin —
    // never a made-up landing spot.
    if (result) {
      let landed = await wheelRef.value?.spinToPrize(result.prizeId) ?? null
      if (landed === null && result.prizeId !== null) {
        await loadWheelPrizes()
        await nextTick()
        landed = await wheelRef.value?.spinToPrize(result.prizeId) ?? null
      }
    }
    await new Promise((r) => setTimeout(r, 650)) // let it land before the reveal
    drawResult.value = result
    if (result?.status === 'won') celebrate()
    await load()
  } catch (err) {
    wheelModal.value = false
    handleError(err)
  } finally {
    busy.value = false
  }
}

function closeWheel() {
  wheelModal.value = false
  drawResult.value = null
}

// --- self-serve redeem (drink / dessert / side dish, on the guest's phone) ---
const s2cRef = ref<InstanceType<typeof SlideToConfirm>>()
const selfServeBusy = ref(false)
const selfServeError = ref('')

function canSelfServe(v: GuestVoucher) {
  return v.status === 'active' && SELF_SERVE_REWARD_TYPES.includes(v.rewardType)
}

async function onSelfServe() {
  const v = voucherModal.value
  if (!v || selfServeBusy.value) return
  selfServeBusy.value = true
  selfServeError.value = ''
  try {
    await selfServeRedeem(v.redemptionCode)
    voucherModal.value = null
    bonusMsg.value = t('guest.selfServeDone')
    confettiKey.value += 1
    window.setTimeout(() => (bonusMsg.value = ''), 3000)
    await load()
  } catch (err) {
    selfServeError.value =
      err instanceof ApiError && JSON.stringify(err.body).includes('already-redeemed')
        ? t('guest.selfServeAlready')
        : t('guest.errGeneric')
    s2cRef.value?.reset()
  } finally {
    selfServeBusy.value = false
  }
}

async function redeemVoucher() {
  if (busy.value || readonly.value) return
  busy.value = true
  try {
    const res = await redeem('voucher', newRequestId())
    await load()
    if (res.voucher) voucherModal.value = res.voucher
  } catch (err) {
    handleError(err)
  } finally {
    busy.value = false
  }
}

function canAfford(cost: number) {
  return (card.value?.pointsBalance ?? 0) >= cost
}

async function redeemOption(opt: RedemptionItem) {
  if (busy.value || readonly.value || opt.soldOut) return
  if (!canAfford(opt.pointsCost)) {
    window.alert(t('guest.errInsufficientPoints'))
    return
  }
  if (!window.confirm(t('guest.redeemOptionConfirm', { name: opt.name, pts: opt.pointsCost }))) return
  busy.value = true
  try {
    const res = await redeem('option', newRequestId(), opt.id)
    await load()
    if (res.voucher) voucherModal.value = res.voucher
  } catch (err) {
    handleError(err)
  } finally {
    busy.value = false
  }
}

function handleError(err: unknown) {
  if (!(err instanceof ApiError)) {
    window.alert(t('guest.errGeneric'))
    return
  }
  const body = JSON.stringify(err.body)
  if (body.includes('insufficient-points')) window.alert(t('guest.errInsufficientPoints'))
  else if (body.includes('daily-draw-limit')) window.alert(t('guest.errDrawLimit'))
  else if (body.includes('no-prizes')) window.alert(t('guest.errNoPrizes'))
  else window.alert(t('guest.errGeneric'))
}

// --- live updates: poll a tiny endpoint, animate when the counter acts ---
const pointsGain = ref(0)
const showGain = ref(false)
const bonusMsg = ref('')
const justFilledStamp = ref(-1)
const confettiKey = ref(0)
let pollTimer: ReturnType<typeof setInterval> | undefined

function startPolling() {
  stopPolling()
  if (readonly.value) return
  pollTimer = setInterval(pollTick, 3000)
}
function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = undefined
}

async function pollTick() {
  if (document.visibilityState !== 'visible' || busy.value || !card.value || showOnboarding.value) return
  let p
  try {
    p = await pulseCard()
  } catch {
    return
  }
  if (!card.value) return
  const pointsUp = p.pointsBalance - card.value.pointsBalance
  const stampUp = p.stampCount - card.value.stampCount
  const drawUp = p.drawChances - card.value.drawChances
  const voucherUp = p.voucherCount - activeVouchers.value.length
  if (pointsUp <= 0 && stampUp <= 0 && drawUp <= 0 && voucherUp <= 0) return

  const stampBefore = stampFilled.value
  await load()
  confettiKey.value += 1 // one fresh key per celebration so animations replay cleanly

  if (pointsUp > 0) {
    pointsGain.value = pointsUp
    showGain.value = true
    window.setTimeout(() => (showGain.value = false), 2400)
  }
  if (stampUp > 0 && card.value?.stampTarget) {
    justFilledStamp.value = stampBefore % card.value.stampTarget
    window.setTimeout(() => (justFilledStamp.value = -1), 800)
  }
  if (drawUp > 0 || voucherUp > 0) {
    bonusMsg.value =
      drawUp > 0 ? t('guest.liveDrawChance', { n: drawUp }) : t('guest.liveNewVoucher')
    window.setTimeout(() => (bonusMsg.value = ''), 3400)
  }
}

function onVisibility() {
  if (document.visibilityState === 'visible') pollTick()
}

onMounted(async () => {
  await load()
  startPolling()
  document.addEventListener('visibilitychange', onVisibility)
})
onBeforeUnmount(() => {
  confetti.reset()
  stopPolling()
  document.removeEventListener('visibilitychange', onVisibility)
})
</script>

<template>
  <div class="wrap">
    <div v-if="loading" class="card skeleton">{{ t('guest.loading') }}</div>

    <div v-else-if="loadError" class="card error-card">
      <h1>{{ t('guest.notFoundTitle') }}</h1>
      <p class="lead">{{ t('guest.notFoundBody') }}</p>
      <router-link :to="{ name: 'guest-login' }" class="btn-primary">{{ t('guest.goLogin') }}</router-link>
    </div>

    <template v-else-if="card">
      <div v-if="bonusMsg" :key="`t${confettiKey}`" class="live-toast">{{ bonusMsg }}</div>

      <!-- ================= HOME ================= -->
      <div v-show="tab === 'home'" class="tabpanel">
        <section class="hero">
          <div v-if="orgLogo || brandName" class="g-brand">
            <img v-if="orgLogo" :src="orgLogo" alt="" class="g-brand-logo" />
            <span v-if="brandName" class="g-brand-name">{{ brandName }}</span>
          </div>

          <div class="greeting">
            <span class="hello">{{ card.name ? t('guest.helloName', { name: card.name }) : t('guest.hello') }}</span>
            <span v-if="readonly" class="readonly-badge">{{ t('guest.readonlyBadge') }}</span>
          </div>

          <div class="hero-main">
            <div class="points-block">
              <p class="g-eyebrow">{{ t('guest.pointsNow') }}</p>
              <div class="points" :class="{ bump: showGain }">
                <span class="points-value"><AnimatedNumber :value="card.pointsBalance" /></span>
                <span class="points-unit">{{ t('guest.points') }}</span>
                <span v-if="showGain" :key="`g${confettiKey}`" class="points-gain">+{{ pointsGain }}</span>
                <div v-if="showGain" :key="`c${confettiKey}`" class="confetti" aria-hidden="true">
                  <span v-for="n in 16" :key="n" :style="{ '--i': n }" />
                </div>
              </div>
            </div>

            <button
              v-if="!readonly"
              type="button"
              class="g-btn-primary member-btn"
              @click="memberSheet = true"
            >
              {{ t('guest.showMember') }}
            </button>
          </div>

          <p v-if="readonly" class="readonly-hint">{{ t('guest.loginReadonlyNote') }}</p>

          <div v-if="card.stampTarget" class="stamps">
            <div class="g-section-head">
              <div><h2>{{ t('guest.stampsTitle') }}</h2></div>
              <span class="g-count-pill">{{ stampFilled }} / {{ card.stampTarget }}</span>
            </div>
            <div class="stamp-row">
              <span
                v-for="(filled, i) in stampCells"
                :key="i"
                class="stamp"
                :class="{ filled, pop: i === justFilledStamp }"
              />
            </div>
          </div>
        </section>

        <button
          v-if="showPinPrompt"
          type="button"
          class="card pin-nudge"
          @click="tab = 'settings'"
        >
          <el-icon :size="24" aria-hidden="true"><Lock /></el-icon>
          <span class="pin-nudge-text">{{ t('guest.setPinNudge') }}</span>
          <el-icon :size="20" class="pin-nudge-arrow" aria-hidden="true"><ArrowRight /></el-icon>
        </button>

        <!-- Coupons available (summary; tap a row for the redemption detail) -->
        <section v-if="activeVouchers.length" class="coupon-summary">
          <div class="coupon-summary-head">
            <span>{{ t('guest.couponsAvailable') }}</span>
            <strong>{{ activeVouchers.length }}</strong>
          </div>
          <button
            v-for="(v, i) in activeVouchers"
            :key="v.redemptionCode || `readonly-${i}`"
            type="button"
            class="coupon-row"
            @click="voucherModal = v"
          >
            <span class="coupon-copy">
              <strong>{{ v.label }}</strong>
              <small>
                {{ t('guest.voucherExpires', { date: shortDate(v.expiresAt) }) }}
                <template v-if="v.minSpendYen"> · {{ t('guest.voucherMinSpend', { yen: v.minSpendYen.toLocaleString('ja-JP') }) }}</template>
              </small>
            </span>
            <!-- The read-only (phone + birthday) view gets no codes. -->
            <span v-if="v.redemptionCode" class="coupon-code">{{ v.redemptionCode }}</span>
          </button>
          <p class="coupon-hint">{{ t('guest.voucherHint') }}</p>
        </section>

        <!-- 大抽選会 — the headline way to spend points -->
        <div v-if="!readonly && c.hasPrizes" class="card lottery-hero">
          <div class="lottery-hero-top">
            <span class="lottery-hero-badge">{{ t('guest.lotteryBadge') }}</span>
            <el-icon :size="26" class="lottery-hero-spark" aria-hidden="true"><Present /></el-icon>
          </div>
          <h2 class="lottery-hero-title">{{ t('guest.lotteryHeroTitle') }}</h2>
          <p class="lottery-hero-sub">{{ t('guest.lotteryHeroSub') }}</p>
          <div class="lottery-hero-actions">
            <button
              v-if="card.drawChances > 0"
              type="button"
              class="lottery-cta free"
              :disabled="busy"
              @click="openWheel('chance')"
            >
              <span class="cta-line"><el-icon :size="24" aria-hidden="true"><Present /></el-icon>{{ t('guest.drawFree') }}</span>
              <small>{{ t('guest.drawChancesLeft', { n: card.drawChances }) }}</small>
            </button>
            <button
              v-if="canDrawWithPoints"
              type="button"
              class="lottery-cta"
              :disabled="busy"
              @click="openWheel('points')"
            >
              {{ t('guest.drawWithPoints') }}
              <small>{{ c.pointsPerDraw }} {{ t('guest.points') }}</small>
            </button>
            <p
              v-if="card.drawChances === 0 && !canDrawWithPoints && c.pointsPerDraw"
              class="lottery-hero-locked"
            >
              {{ t('guest.drawNeedMore', { n: c.pointsPerDraw - card.pointsBalance }) }}
            </p>
          </div>
        </div>

        <!-- ポイント交換所 -->
        <div v-if="!readonly && (redemptions.length || canRedeemVoucher)" class="card spend-card">
          <h2>{{ t('guest.exchangeTitle') }}</h2>
          <p class="spend-hint">{{ t('guest.exchangeHint') }}</p>

          <ul v-if="redemptions.length" class="exchange-list">
            <li
              v-for="opt in redemptions"
              :key="opt.id"
              class="exchange-row"
              :class="{ dim: opt.soldOut || !canAfford(opt.pointsCost) }"
            >
              <span class="exchange-name">{{ opt.name }}</span>
              <span class="exchange-cost">{{ opt.pointsCost }}<small>{{ t('guest.pt') }}</small></span>
              <button
                type="button"
                class="exchange-btn"
                :disabled="busy || opt.soldOut || !canAfford(opt.pointsCost)"
                @click="redeemOption(opt)"
              >
                {{ opt.soldOut ? t('guest.soldOut') : t('guest.exchange') }}
              </button>
            </li>
          </ul>

          <button
            v-else-if="canRedeemVoucher"
            type="button"
            class="spend-btn"
            :disabled="busy"
            @click="redeemVoucher"
          >
            <span class="spend-btn-main">{{ t('guest.redeemVoucher', { yen: c.voucherYenPerUnit }) }}</span>
            <span class="spend-btn-sub">{{ c.pointsPerVoucher }} {{ t('guest.points') }}</span>
          </button>
        </div>

        <!-- Milestones -->
        <div v-if="card.milestones.length" class="card milestone-card">
          <h2>{{ t('guest.milestonesTitle') }}</h2>
          <ul class="milestones">
            <li v-for="m in card.milestones" :key="m.threshold" :class="{ reached: m.reached }">
              <span class="ms-dot" />
              <span class="ms-label">{{ m.label }}</span>
              <span class="ms-threshold">{{ m.threshold }} {{ t('guest.points') }}</span>
            </li>
          </ul>
          <p class="ms-progress">{{ t('guest.lifetimePoints', { n: card.lifetimePoints.toLocaleString('ja-JP') }) }}</p>
        </div>
      </div>

      <!-- ================= 来店・記録 ================= -->
      <div v-show="tab === 'visits'" class="tabpanel">
        <section v-if="!readonly" class="card checkin-cta">
          <h2>{{ t('guest.checkinTitle') }}</h2>
          <p class="checkin-sub">{{ t('guest.checkinSub') }}</p>
          <button type="button" class="g-btn-primary" :disabled="busy" @click="checkinScanning = true">
            <el-icon :size="24" aria-hidden="true"><Camera /></el-icon>{{ t('guest.checkinScan') }}
          </button>
        </section>

        <div class="card ledger-card">
          <h2>{{ t('guest.history') }}</h2>
          <ul v-if="card.ledger.length" class="ledger">
            <li v-for="row in shownLedger" :key="row.id">
              <div class="ledger-main">
                <span class="ledger-reason">{{ reasonLabel(row.reason) }}</span>
                <span class="ledger-date">{{ shortDateTime(row.createdAt) }}</span>
              </div>
              <span v-if="row.delta" class="ledger-delta" :class="{ minus: row.delta < 0 }">
                {{ row.delta > 0 ? '+' : '' }}{{ row.delta }}
              </span>
            </li>
          </ul>
          <p v-else class="empty">{{ t('guest.historyEmpty') }}</p>
          <button
            v-if="hasMoreLedger"
            type="button"
            class="ledger-more"
            @click="ledgerLimit += 12"
          >
            {{ t('guest.showMore') }}
          </button>
        </div>

        <div v-if="c.pointsPer1000yen" class="card info-card">
          <h2>{{ c.name || t('guest.campaignFallback') }}</h2>
          <ul>
            <li>{{ t('guest.rateEarn', { yen: 1000, pts: c.pointsPer1000yen }) }}</li>
            <li v-if="c.pointsPerVoucher && c.voucherYenPerUnit">
              {{ t('guest.rateVoucher', { pts: c.pointsPerVoucher, yen: c.voucherYenPerUnit }) }}
            </li>
            <li v-if="c.pointsPerDraw && c.hasPrizes">{{ t('guest.rateDraw', { pts: c.pointsPerDraw }) }}</li>
          </ul>
        </div>
      </div>

      <!-- ================= 設定 ================= -->
      <div v-show="tab === 'settings'" class="tabpanel">
        <div class="card settings-card">
          <h2>{{ t('guest.accountSection') }}</h2>
          <div class="settings-row">
            <span>{{ t('guest.name') }}</span><strong>{{ card.name || '—' }}</strong>
          </div>
        </div>

        <div class="card settings-card">
          <h2>{{ t('guest.langSection') }}</h2>
          <div class="lang-choice">
            <button type="button" :class="{ on: locale === 'ja' }" @click="setLang('ja')">日本語</button>
            <button type="button" :class="{ on: locale === 'zh' }" @click="setLang('zh')">中文</button>
          </div>
        </div>

        <div v-if="!readonly" class="card pin-card">
          <h2>{{ card.hasPin ? t('guest.pinChangeTitle') : t('guest.setPinTitle') }}</h2>
          <p class="pin-body">{{ t('guest.setPinBody') }}</p>
          <input
            v-model="pinValue"
            class="pin-input"
            type="text"
            inputmode="numeric"
            autocomplete="off"
            maxlength="6"
            :placeholder="t('guest.pinPlaceholder')"
            @input="pinValue = digitsOnly(pinValue, 6)"
          />
          <p v-if="pinError" class="pin-error">{{ pinError }}</p>
          <button
            type="button"
            class="pin-save"
            :disabled="pinSaving || !/^\d{6}$/.test(pinValue)"
            @click="savePin"
          >
            {{ pinSaving ? t('guest.submitting') : t('guest.setPinCta') }}
          </button>
        </div>

        <div class="card settings-card">
          <button type="button" class="settings-link" @click="openOnboarding">{{ t('guest.howToUse') }} ›</button>
          <p class="settings-note">{{ t('guest.saveHint') }}</p>
          <p class="settings-note">{{ t('guest.migrateHint') }}</p>
        </div>
      </div>

      <nav class="g-bottomnav">
        <button type="button" :class="{ on: tab === 'home' }" @click="tab = 'home'">
          <el-icon :size="24" class="bn-icon" aria-hidden="true"><House /></el-icon><span>{{ t('guest.tabHome') }}</span>
        </button>
        <button type="button" :class="{ on: tab === 'visits' }" @click="tab = 'visits'">
          <el-icon :size="24" class="bn-icon" aria-hidden="true"><Location /></el-icon><span>{{ t('guest.tabVisits') }}</span>
        </button>
        <button type="button" :class="{ on: tab === 'settings' }" @click="tab = 'settings'">
          <el-icon :size="24" class="bn-icon" aria-hidden="true"><Setting /></el-icon><span>{{ t('guest.tabSettings') }}</span>
        </button>
      </nav>
    </template>

    <QrScanner v-if="checkinScanning" :handle="onCheckinScan" @close="checkinScanning = false" />

    <GuestOnboarding v-if="showOnboarding && card" :card="card" @close="closeOnboarding" />

    <!-- Member QR — real QrCanvas, never shown for readonly viewers -->
    <GuestBottomSheet
      :open="memberSheet && !readonly && !!card"
      :title="t('guest.memberSheetTitle')"
      :description="t('guest.memberSheetDesc')"
      @close="memberSheet = false"
    >
      <div v-if="card" class="member-sheet">
        <div class="member-qr">
          <QrCanvas :value="card.cardToken" :size="200" />
        </div>
        <span class="member-code">{{ card.cardToken }}</span>
        <p class="member-hint">{{ t('guest.qrHint') }}</p>
        <button type="button" class="g-btn-secondary" @click="memberSheet = false">{{ t('guest.close') }}</button>
      </div>
    </GuestBottomSheet>

    <!-- Lottery wheel -->
    <div v-if="wheelModal" class="modal-overlay wheel-overlay">
      <div class="wheel-sheet">
        <button
          v-if="!busy && !drawResult" type="button" class="wheel-x" :aria-label="t('guest.wheelClose')" @click="closeWheel"
        >
          <el-icon :size="26"><Close /></el-icon>
        </button>

        <template v-if="!drawResult">
          <p class="wheel-heading">
            {{ wheelSource === 'points' ? t('guest.drawWithPoints') : t('guest.drawFree') }}
          </p>
          <div v-if="wheelPrizesError" class="wheel-error" role="alert">
            <p>{{ t('guest.wheelLoadFailed') }}</p>
            <button type="button" class="btn-primary" :disabled="wheelPrizesLoading" @click="loadWheelPrizes">
              {{ t('guest.wheelRetry') }}
            </button>
          </div>
          <WheelOfFortune
            v-else ref="wheelRef" :prizes="wheelPrizes" :busy="busy || wheelPrizesLoading" :sound="wheelSound"
            @spin="onWheelSpin"
          />
          <p class="wheel-cost">
            {{ wheelSource === 'points'
              ? t('guest.wheelCostPoints', { n: c.pointsPerDraw })
              : t('guest.drawChancesLeft', { n: card?.drawChances ?? 0 }) }}
          </p>
          <button v-if="!wheelPrizesError" type="button" class="wheel-sound" :aria-pressed="wheelSound" @click="toggleWheelSound">
            <el-icon :size="22" aria-hidden="true"><component :is="wheelSound ? Bell : MuteNotification" /></el-icon>
            {{ wheelSound ? t('guest.wheelSoundOn') : t('guest.wheelSoundOff') }}
          </button>
        </template>

        <template v-else>
          <div class="modal-icon" :class="drawResult.status === 'won' ? 'is-won' : 'is-refund'" aria-hidden="true">
            <el-icon :size="40"><component :is="drawResult.status === 'won' ? Trophy : Coin" /></el-icon>
          </div>
          <p class="modal-title">
            {{ drawResult.status === 'won' ? t('guest.drawWon') : t('guest.drawRefund', { n: drawResult.pointsRefunded }) }}
          </p>
          <p v-if="drawResult.status === 'won'" class="modal-prize">{{ drawResult.prizeName }}</p>
          <div v-if="drawResult.voucher" class="modal-voucher">
            <span class="voucher-code big">{{ drawResult.voucher.redemptionCode }}</span>
            <span class="modal-voucher-note">{{ t('guest.voucherAddedNote') }}</span>
          </div>
          <button type="button" class="btn-primary inline" @click="closeWheel">{{ t('guest.close') }}</button>
        </template>
      </div>
    </div>

    <!-- Voucher detail modal -->
    <div v-if="voucherModal" class="modal-overlay" @click.self="voucherModal = null">
      <div class="modal">
        <p class="modal-title">{{ voucherModal.label }}</p>
        <template v-if="voucherModal.redemptionCode">
          <QrCanvas :value="voucherModal.redemptionCode" :size="180" />
          <span class="voucher-code big">{{ voucherModal.redemptionCode }}</span>
        </template>
        <p class="modal-voucher-note">
          {{ t('guest.voucherExpires', { date: shortDate(voucherModal.expiresAt) }) }}
          <template v-if="voucherModal.minSpendYen">
            <br />{{ t('guest.voucherMinSpend', { yen: voucherModal.minSpendYen.toLocaleString('ja-JP') }) }}
          </template>
          <template v-if="voucherModal.requiresManualApproval">
            <br />{{ t('guest.voucherNeedsApproval') }}
          </template>
        </p>

        <template v-if="!readonly && canSelfServe(voucherModal)">
          <p class="s2c-hint">{{ t('guest.selfServeHint') }}</p>
          <SlideToConfirm
            ref="s2cRef"
            class="s2c-wrap"
            :label="t('guest.selfServeSlide')"
            :disabled="selfServeBusy"
            @confirm="onSelfServe"
          />
          <p v-if="selfServeError" class="s2c-error">{{ selfServeError }}</p>
        </template>

        <button type="button" class="btn-primary inline" @click="voucherModal = null">{{ t('guest.close') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.wrap {
  display: flex;
  flex-direction: column;
}

/* Generic block: a plain white section separated by a 1px rule rather than a
   stacked shadow card (design brief §4). */
.card {
  padding: 24px 0;
  border-bottom: 1px solid var(--guest-rule);
}

.skeleton {
  text-align: center;
  color: var(--guest-muted);
  font-size: 13px;
  padding: 48px 0;
  border: 0;
}

.error-card {
  border-bottom: 0;
  padding-top: 12px;
}

.error-card .btn-primary {
  margin-top: 4px;
}

h1 {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--guest-ink);
  margin: 8px 0 8px;
}

h2 {
  font-size: 16px;
  font-weight: 700;
  color: var(--guest-ink);
  margin: 0 0 12px;
}

.lead {
  font-size: 13px;
  color: var(--guest-muted);
  line-height: 1.65;
  margin: 0 0 18px;
}

/* ---- hero ---------------------------------------------------------------- */

.hero {
  padding: 4px 0 24px;
  border-bottom: 1px solid var(--guest-rule);
}

.greeting {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 6px 0 22px;
}

.hello {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--guest-ink);
}

.readonly-badge {
  flex: 0 0 auto;
  font-size: 10.5px;
  font-weight: 700;
  color: var(--warning);
  background: var(--warning-light);
  border-radius: 999px;
  padding: 3px 9px;
}

.hero-main {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.points-block {
  min-width: 0;
}

.points {
  position: relative;
  display: flex;
  align-items: baseline;
  gap: 7px;
  color: var(--guest-green);
  transition: transform 0.25s ease;
}

.points.bump {
  transform: scale(1.06);
}

.points-value {
  font-size: 50px;
  line-height: 1;
  font-weight: 700;
  letter-spacing: -0.04em;
}

.points-unit {
  font-size: 16px;
  font-weight: 700;
}

.points-gain {
  position: absolute;
  top: -6px;
  left: 0;
  font-size: 15px;
  font-weight: 700;
  color: var(--guest-green-dark);
  pointer-events: none;
  white-space: nowrap;
  animation: gain-float 2.2s cubic-bezier(0.2, 0.7, 0.3, 1) forwards;
}

@keyframes gain-float {
  0% { opacity: 0; transform: translateY(14px); }
  15% { opacity: 1; transform: translateY(-20px); }
  75% { opacity: 1; transform: translateY(-30px); }
  100% { opacity: 0; transform: translateY(-40px); }
}

.confetti {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: visible;
}

.confetti span {
  position: absolute;
  top: 50%;
  left: 30%;
  width: 6px;
  height: 9px;
  border-radius: 1px;
  background: hsl(calc(var(--i) * 42deg), 82%, 62%);
  animation: confetti-fly 0.9s ease-out forwards;
}

@keyframes confetti-fly {
  0% { opacity: 1; transform: rotate(calc(var(--i) * 22.5deg)) translateY(0) scale(1); }
  100% { opacity: 0; transform: rotate(calc(var(--i) * 22.5deg)) translateY(-66px) rotate(220deg) scale(0.35); }
}

.member-btn {
  flex: 0 0 auto;
  width: auto;
  min-width: 150px;
  min-height: 50px;
  padding: 0 18px;
}

.readonly-hint {
  margin: 14px 0 0;
  padding: 12px 13px;
  border-radius: 10px;
  background: var(--guest-soft);
  color: var(--guest-muted);
  font-size: 11.5px;
  line-height: 1.55;
}

.live-toast {
  position: sticky;
  top: 8px;
  z-index: 20;
  align-self: center;
  background: var(--guest-green);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  padding: 8px 16px;
  border-radius: 999px;
  box-shadow: 0 8px 18px rgba(6, 199, 85, 0.24);
  animation: toast-in 3.4s ease forwards;
}

@keyframes toast-in {
  0% { opacity: 0; transform: translateY(-8px); }
  8%, 90% { opacity: 1; transform: translateY(0); }
  100% { opacity: 0; transform: translateY(-8px); }
}

/* ---- stamps ------------------------------------------------------------- */

.stamps {
  margin-top: 24px;
}

.stamp-row {
  display: flex;
  justify-content: space-between;
  margin-top: 18px;
}

.stamp {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  border: 2px solid #dfe3e5;
  display: grid;
  place-items: center;
}

.stamp::after {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #e4e7e9;
}

.stamp.filled {
  border-color: var(--guest-green);
  background: #fff;
  box-shadow: 0 4px 10px rgba(6, 199, 85, 0.12);
}

.stamp.filled::after {
  width: 16px;
  height: 16px;
  background: var(--guest-green);
}

.stamp.pop {
  animation: stamp-pop 0.6s ease;
}

@keyframes stamp-pop {
  0% { transform: scale(0.4); }
  55% { transform: scale(1.3); }
  100% { transform: scale(1); }
}

/* ---- coupon summary --------------------------------------------------------- */

.coupon-summary {
  margin: 0 -22px;
  padding: 24px 22px 26px;
  background: var(--guest-mint);
  border-bottom: 1px solid var(--guest-mint-rule);
}

.coupon-summary-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  font-size: 15px;
  font-weight: 800;
  color: var(--guest-ink);
}

.coupon-summary-head strong {
  min-width: 21px;
  height: 21px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: var(--guest-green);
  color: #fff;
  font-size: 11px;
}

.coupon-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 15px 15px;
  margin-bottom: 8px;
  border: 1px solid var(--guest-mint-rule);
  border-radius: 14px;
  background: #fff;
  color: var(--guest-ink);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.coupon-row:last-of-type {
  margin-bottom: 0;
}

.coupon-copy {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.coupon-copy strong {
  font-size: 14px;
  font-weight: 700;
}

.coupon-copy small {
  color: var(--guest-muted);
  font-size: 10.5px;
  line-height: 1.4;
}

.coupon-code {
  flex: 0 0 auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.06em;
  color: var(--guest-green-dark);
}

.coupon-hint {
  margin: 12px 0 0;
  color: #5f7a69;
  font-size: 10.5px;
  line-height: 1.5;
}

/* ---- tab panels + bottom nav ---------------------------------------------- */

.tabpanel {
  display: flex;
  flex-direction: column;
  /* clear the fixed bottom nav */
  padding-bottom: calc(84px + env(safe-area-inset-bottom, 0px));
}

.tabpanel > .card:last-child,
.tabpanel > .hero:last-child {
  border-bottom: none;
}

.g-bottomnav {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 40;
  display: flex;
  max-width: 460px;
  margin: 0 auto;
  padding-bottom: env(safe-area-inset-bottom, 0px);
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(8px);
  border-top: 1px solid var(--guest-rule);
}

.g-bottomnav button {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  align-items: center;
  justify-content: center;
  gap: 2px;
  min-height: 60px;
  padding: 6px 4px 6px;
  border: none;
  background: transparent;
  color: var(--guest-muted);
  font: inherit;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.g-bottomnav button.on {
  color: var(--guest-green-dark);
}

.bn-icon {
  line-height: 1;
}

/* ---- PIN nudge banner (home) -------------------------------------------------- */

.pin-nudge {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 56px;
  padding: 12px 4px;
  border: none;
  border-bottom: 1px solid var(--guest-rule);
  background: transparent;
  font: inherit;
  font-size: 15px;
  font-weight: 700;
  color: var(--guest-ink);
  text-align: left;
  cursor: pointer;
}

.pin-nudge-text {
  flex: 1;
}

.pin-nudge-arrow {
  margin-left: auto;
  color: var(--guest-muted);
}

/* ---- check-in call-to-action (visits) --------------------------------------- */

.checkin-cta h2 {
  margin-bottom: 4px;
}

.checkin-sub {
  font-size: 12px;
  color: var(--guest-muted);
  line-height: 1.55;
  margin: 0 0 14px;
}

/* ---- settings ------------------------------------------------------------- */

.settings-card h2 {
  margin-bottom: 10px;
}

.settings-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  color: var(--guest-muted);
}

.settings-row strong {
  font-weight: 700;
  color: var(--guest-ink);
}

.lang-choice {
  display: flex;
  gap: 8px;
}

.lang-choice button {
  flex: 1;
  min-height: 44px;
  border: 1px solid var(--guest-field-border);
  border-radius: 12px;
  background: #fff;
  color: var(--guest-muted);
  font: inherit;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
}

.lang-choice button.on {
  border-color: var(--guest-green);
  background: var(--guest-mint);
  color: var(--guest-green-dark);
}

.settings-link {
  border: none;
  background: transparent;
  padding: 0;
  font: inherit;
  font-size: 13px;
  font-weight: 700;
  color: var(--guest-green-dark);
  cursor: pointer;
}

.settings-note {
  margin: 10px 0 0;
  font-size: 11px;
  color: var(--guest-muted);
  line-height: 1.55;
}

/* ---- set-PIN prompt ---------------------------------------------------------- */

.pin-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0 -22px;
  padding: 22px;
  border-bottom: 1px solid var(--guest-rule);
  background: var(--guest-soft);
}

.pin-body {
  font-size: 12px;
  color: var(--guest-muted);
  line-height: 1.55;
  margin: 0;
}

.pin-input {
  width: 100%;
  height: 50px;
  padding: 0 14px;
  font-size: 20px;
  letter-spacing: 0.3em;
  text-align: center;
  border: 1px solid var(--guest-field-border);
  border-radius: 12px;
  background: #fff;
  color: var(--guest-ink);
  outline: none;
  box-sizing: border-box;
}

.pin-input:focus {
  border-color: var(--guest-green);
  box-shadow: 0 0 0 3px rgba(6, 199, 85, 0.12);
}

.pin-error {
  font-size: 11.5px;
  color: var(--guest-danger);
  margin: 0;
}

.pin-save {
  width: 100%;
  height: 46px;
  border: none;
  border-radius: 12px;
  background: var(--guest-green);
  color: #fff;
  font: inherit;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
}

.pin-save:disabled {
  background: #c8ccce;
  cursor: not-allowed;
}

/* ---- spend points --------------------------------------------------------- */

.spend-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.spend-btn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  padding: 15px 16px;
  border: 1px solid var(--guest-field-border);
  border-radius: 14px;
  background: var(--guest-soft);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.spend-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.spend-btn.accent {
  background: var(--guest-mint);
  border-color: var(--guest-green);
}

.spend-btn-main {
  font-size: 14px;
  font-weight: 700;
  color: var(--guest-ink);
}

.spend-btn-sub {
  font-size: 11.5px;
  color: var(--guest-muted);
}

.spend-hint {
  font-size: 11.5px;
  color: var(--guest-muted);
  margin: -4px 0 4px;
}

/* ---- 大抽選会 hero ----------------------------------------------------------- */

.lottery-hero {
  /* White card, brand-green hairline; the lottery red only appears on the
     badge and the free-draw button. */
  background: #fff;
  border: 1px solid var(--guest-mint-rule);
  text-align: center;
  overflow: hidden;
}

.lottery-hero-top {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
}

.lottery-hero-badge {
  display: inline-block;
  padding: 3px 12px;
  border-radius: 999px;
  background: #e2483d;
  color: #fff;
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.04em;
}

.lottery-hero-spark {
  color: var(--guest-green-dark);
}

.lottery-hero-title {
  font-size: 22px;
  font-weight: 900;
  color: var(--guest-ink);
  margin: 10px 0 2px;
}

.lottery-hero-sub {
  font-size: 14px;
  color: var(--guest-muted);
  margin: 0 0 14px;
}

.lottery-hero-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.lottery-cta {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  min-height: 60px;
  padding: 8px 14px;
  border: 2px solid var(--guest-green);
  border-radius: 14px;
  background: #fff;
  color: var(--guest-green-dark);
  font: inherit;
  font-size: 17px;
  font-weight: 800;
  cursor: pointer;
}

.cta-line {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.lottery-cta small {
  font-size: 13px;
  font-weight: 600;
  color: var(--guest-muted);
}

.lottery-cta.free {
  background: #e2483d;
  border-color: #e2483d;
  color: #fff;
  box-shadow: 0 6px 16px rgba(226, 72, 61, 0.22);
}

.lottery-cta.free small {
  color: rgba(255, 255, 255, 0.85);
}

.lottery-cta:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.lottery-hero-locked {
  font-size: 14px;
  color: var(--guest-muted);
  margin: 2px 0 0;
}

/* ---- ポイント交換所 -------------------------------------------------------- */

.exchange-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}

.exchange-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 0;
  border-bottom: 1px solid var(--guest-rule);
}

.exchange-row:last-child {
  border-bottom: none;
}

.exchange-row.dim {
  opacity: 0.5;
}

.exchange-name {
  flex: 1;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--guest-ink);
}

.exchange-cost {
  font-size: 14px;
  font-weight: 800;
  color: var(--guest-green-dark);
  white-space: nowrap;
}

.exchange-cost small {
  font-size: 10px;
  font-weight: 700;
  margin-left: 1px;
}

.exchange-btn {
  min-width: 72px;
  min-height: 48px;
  padding: 7px 14px;
  border: 1px solid var(--guest-green);
  border-radius: 999px;
  background: var(--guest-mint);
  color: var(--guest-green-dark);
  font: inherit;
  font-size: 15px;
  font-weight: 800;
  cursor: pointer;
}

.exchange-btn:disabled {
  border-color: var(--guest-field-border);
  background: var(--guest-soft);
  color: var(--guest-muted);
  cursor: not-allowed;
}

/* ---- milestones --------------------------------------------------------- */

.milestones {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.milestones li {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
  color: var(--guest-muted);
}

.milestones li.reached {
  color: var(--guest-ink);
}

.ms-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 2px solid var(--guest-field-border);
  flex-shrink: 0;
}

.milestones li.reached .ms-dot {
  background: var(--guest-green);
  border-color: var(--guest-green);
}

.ms-label {
  flex: 1;
}

.ms-threshold {
  font-size: 11px;
}

.ms-progress {
  font-size: 11.5px;
  color: var(--guest-muted);
  margin: 12px 0 0;
}

/* ---- campaign info ------------------------------------------------------- */

.info-card ul {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.info-card li {
  font-size: 12.5px;
  color: var(--guest-muted);
  line-height: 1.55;
}

/* ---- full ledger ------------------------------------------------------------ */

.ledger-card {
  scroll-margin-top: 60px;
}

.ledger {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}

.ledger li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 0;
  border-bottom: 1px solid var(--guest-rule);
}

.ledger li:last-child {
  border-bottom: none;
}

.ledger-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ledger-reason {
  font-size: 13px;
  color: var(--guest-ink);
}

.ledger-date {
  font-size: 11px;
  color: var(--guest-muted);
}

.ledger-delta {
  font-size: 15px;
  font-weight: 700;
  color: var(--guest-green-dark);
}

.ledger-delta.minus {
  color: var(--guest-danger);
}

.empty {
  font-size: 12.5px;
  color: var(--guest-muted);
  text-align: center;
  padding: 12px 0;
  margin: 0;
}

/* ---- buttons / footnote ---------------------------------------------------- */

.btn-primary {
  display: flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  min-height: 52px;
  border-radius: 12px;
  background: var(--guest-green);
  color: #fff;
  font: inherit;
  font-size: 16px;
  font-weight: 700;
  border: none;
  cursor: pointer;
  width: 100%;
  box-shadow: 0 8px 18px rgba(6, 199, 85, 0.18);
}

.btn-primary.inline {
  margin-top: 16px;
}

.ledger-more {
  width: 100%;
  margin-top: 14px;
  padding: 10px;
  border: 1px solid var(--guest-field-border);
  border-radius: 10px;
  background: #fff;
  color: var(--guest-green-dark);
  font: inherit;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
}

/* ---- member sheet ------------------------------------------------------------ */

.member-sheet {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.member-qr {
  padding: 14px;
  background: #fff;
  border: 1px solid var(--guest-rule);
  border-radius: 14px;
}

.member-code {
  margin-top: 4px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: var(--guest-muted);
  word-break: break-all;
  text-align: center;
}

.member-hint {
  margin: 0 0 6px;
  font-size: 11.5px;
  color: var(--guest-muted);
  text-align: center;
  line-height: 1.5;
}

/* ---- modals (wheel + voucher detail) ------------------------------------- */

.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(20, 23, 26, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  z-index: 130;
}

.modal {
  background: #fff;
  border-radius: 20px;
  padding: 28px 24px;
  max-width: 320px;
  width: 100%;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.modal-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--guest-ink);
  margin: 12px 0 0;
}

.modal-prize {
  font-size: 15px;
  color: var(--guest-green-dark);
  font-weight: 700;
  margin: 6px 0 0;
}

.modal-icon {
  width: 76px;
  height: 76px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--guest-mint);
  border: 2px solid var(--guest-mint-rule);
  color: var(--guest-green-dark);
}

.modal-icon.is-won {
  background: #fff;
  border-color: var(--guest-green);
}

.modal-voucher {
  display: flex;
  flex-direction: column;
  align-items: center;
  margin-top: 8px;
}

.modal-voucher-note {
  font-size: 11.5px;
  color: var(--guest-muted);
  line-height: 1.55;
}

.voucher-code.big {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: var(--guest-ink);
  margin: 8px 0;
}

.wheel-overlay {
  padding: 16px;
}

.wheel-sheet {
  position: relative;
  background: #fff;
  border-radius: 20px;
  padding: 26px 20px 22px;
  max-width: 360px;
  width: 100%;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.wheel-x {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 52px;
  height: 52px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  color: var(--guest-muted);
  cursor: pointer;
}

.wheel-sound {
  min-height: 52px;
  margin-top: 10px;
  padding: 0 18px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: 1px solid var(--guest-field-border);
  border-radius: 12px;
  background: #fff;
  color: var(--guest-ink);
  font: inherit;
  font-size: 15px;
  font-weight: 700;
  cursor: pointer;
}

.wheel-error {
  width: 100%;
  color: var(--guest-ink);
  font-size: 15px;
  line-height: 1.6;
}

.wheel-heading {
  font-size: 18px;
  font-weight: 700;
  color: var(--guest-ink);
  margin: 0 0 6px;
}

.wheel-cost {
  font-size: 14px;
  color: var(--guest-muted);
  margin: 18px 0 0;
}

.s2c-hint {
  font-size: 12px;
  color: var(--guest-muted);
  line-height: 1.5;
  margin: 16px 0 8px;
  text-align: center;
}

.s2c-wrap {
  width: 100%;
}

.s2c-error {
  font-size: 11.5px;
  color: var(--guest-danger);
  margin: 8px 0 0;
}

@media (prefers-reduced-motion: reduce) {
  .points.bump,
  .stamp.pop,
  .confetti,
  .points-gain,
  .live-toast {
    animation: none;
    transition: none;
  }
  .points.bump {
    transform: none;
  }
}

@media (max-width: 360px) {
  .coupon-summary,
  .pin-card {
    margin-inline: -18px;
    padding-inline: 18px;
  }
  .points-value {
    font-size: 44px;
  }
  .member-btn {
    min-width: 132px;
    padding-inline: 12px;
  }
  .stamp {
    width: 40px;
    height: 40px;
  }
}
</style>
