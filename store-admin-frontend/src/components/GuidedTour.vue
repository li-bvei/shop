<script setup lang="ts">
/**
 * The first-visit tour: a welcome card, a handful of spots lit up one by one
 * on the real pages, and a last card that says what to do next.
 *
 * Opens by itself the first time somebody enters the demo with a role (per
 * browser); everybody else starts it from the operation guide. It only
 * moves between pages — while it is open nothing behind it can be touched,
 * so it can never change any data.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

import { useGuidedTour } from '@/composables/useGuidedTour'
import { useIsMobile } from '@/composables/useIsMobile'
import { PRIMARY_PATHS, useNavItems } from '@/composables/useNavItems'
import { useAuthStore } from '@/stores/auth'
import { todayJst } from '@/utils/format'
import { tourLayout, tourScroll, type Box } from '@/utils/tour/tourLayout'
import { previousMonth, tourActions, tourSteps, type TourAction } from '@/utils/tour/tourSteps'

const TARGET_TIMEOUT_MS = 6000

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const isMobile = useIsMobile()
const { navItems } = useNavItems()
const { isOpen, hasSeen, markSeen } = useGuidedTour()

const steps = computed(() => tourSteps(auth.role, auth.enabledFeatures))
const actions = computed(() => tourActions(auth.role))

// 0 = welcome, 1…n = the spots, n + 1 = the last card.
const index = ref(0)
const busy = ref(false)
const step = computed(() => steps.value[index.value - 1])
const isLast = computed(() => index.value > steps.value.length)

/** The screens the tour didn't stop at, for "everything else is here". */
const otherScreens = computed(() => {
  const shown = new Set([...steps.value.map((s) => s.route), ...(isMobile.value ? PRIMARY_PATHS : [])])
  const names = navItems.value.filter((i) => !i.external && !shown.has(i.path)).map((i) => t(i.labelKey))
  return names.slice(0, 6).join(locale.value === 'ja' ? '・' : '、')
})

const title = computed(() => {
  if (step.value) return t(`tour.steps.${step.value.key}.title`)
  return t(isLast.value ? 'tour.finish.title' : 'tour.welcome.title')
})
const body = computed(() => {
  if (step.value) return t(`tour.steps.${step.value.key}.body`, { screens: otherScreens.value })
  const card = isLast.value ? 'finish' : 'welcome'
  return t(`tour.${card}.${auth.isDemo ? 'demoBody' : 'liveBody'}`, { count: steps.value.length })
})

// --- Position ------------------------------------------------------------

const cardEl = ref<HTMLElement>()
const cardPos = ref({ left: 0, top: 0 })
const spot = ref<Box | null>(null)
let targetEl: HTMLElement | null = null
let frame = 0

const screenSize = () => ({ width: document.documentElement.clientWidth, height: window.innerHeight })
const cardSize = () => ({ width: cardEl.value?.offsetWidth ?? 0, height: cardEl.value?.offsetHeight ?? 0 })
function boxOf(el: HTMLElement): Box {
  const { left, top, width, height } = el.getBoundingClientRect()
  return { left, top, width, height }
}

// Measured on every frame while open: figures arrive after the page does
// and push things around, and the light has to stay on its target.
function follow() {
  frame = requestAnimationFrame(follow)
  if (busy.value || !cardEl.value) return // stay put until the next spot is there
  const next = tourLayout(targetEl && isShown(targetEl) ? boxOf(targetEl) : null, cardSize(), screenSize())
  if (JSON.stringify(next.card) !== JSON.stringify(cardPos.value)) cardPos.value = next.card
  if (JSON.stringify(next.spot) !== JSON.stringify(spot.value)) spot.value = next.spot
}

function isShown(el: HTMLElement) {
  const { left, right, width } = el.getBoundingClientRect()
  return width > 0 && right > 0 && left < window.innerWidth // a closed drawer waits beside the screen
}

async function findTarget(name: string): Promise<HTMLElement | null> {
  const giveUpAt = Date.now() + TARGET_TIMEOUT_MS
  while (isOpen.value && Date.now() < giveUpAt) {
    // The phone layout and the desktop one each have their own element, and
    // only one of the two is on screen.
    const found = [...document.querySelectorAll<HTMLElement>(`[data-tour="${name}"]`)]
      .find(isShown)
    if (found) return found
    await new Promise((resolve) => setTimeout(resolve, 60))
  }
  return null // the card then shows in the middle, without a light
}

function bringIntoView(el: HTMLElement) {
  if (getComputedStyle(el).position === 'fixed' || el.closest('.app-sidebar, .mnav')) return
  const header = document.querySelector('.demo-banner')?.getBoundingClientRect().height ?? 0
  const top = tourScroll(boxOf(el), cardSize(), screenSize(), header)
  if (top) window.scrollBy({ top, behavior: 'instant' })
}

// --- Moving around -------------------------------------------------------

function focusPrimary() {
  cardEl.value?.querySelector<HTMLElement>('.is-primary')?.focus({ preventScroll: true })
}

async function goTo(next: number) {
  if (busy.value) return
  busy.value = true
  try {
    const target = steps.value[next - 1]
    if (target?.route && route.path !== target.route) {
      await router.push({ path: target.route, query: target.lastMonth ? { month: previousMonth(todayJst()) } : {} })
      // Unsaved figures on the page and the person chose to stay with them.
      if (route.path !== target.route) { close(); return }
    }
    targetEl = target ? await findTarget(target.target) : null
    if (!isOpen.value) return
    index.value = next
    if (isLast.value) markSeen(auth.role)
    await nextTick()
    if (targetEl) bringIntoView(targetEl)
  } finally {
    busy.value = false
  }
  await nextTick()
  focusPrimary()
}

function close() {
  markSeen(auth.role)
  isOpen.value = false
}

function take(action: TourAction) {
  close()
  router.push(action.route)
}

function onKeydown(event: KeyboardEvent) {
  if (busy.value) return // a dialog of the page may be open
  if (event.key === 'Escape') close()
  else if (event.key === 'ArrowRight' && !isLast.value) void goTo(index.value + 1)
  else if (event.key === 'ArrowLeft' && index.value > 1) void goTo(index.value - 1)
  else if (event.key === 'Tab') {
    // Keep the focus inside the card; the page behind is out of reach.
    const buttons = [...(cardEl.value?.querySelectorAll<HTMLElement>('button:not(:disabled)') ?? [])]
    const at = buttons.indexOf(document.activeElement as HTMLElement)
    buttons[(at + (event.shiftKey ? -1 : 1) + buttons.length) % buttons.length]?.focus()
  } else return
  event.preventDefault()
  event.stopPropagation()
}

watch(isOpen, async (open) => {
  cancelAnimationFrame(frame)
  window.removeEventListener('keydown', onKeydown, true)
  if (!open) return
  index.value = 0
  targetEl = null
  spot.value = null
  await nextTick()
  window.addEventListener('keydown', onKeydown, true)
  follow()
  focusPrimary()
})

let autoStart: ReturnType<typeof setTimeout> | undefined
onMounted(() => {
  // A moment for the page to appear first, so it is clear what is being shown.
  if (auth.isDemo && !hasSeen(auth.role)) autoStart = setTimeout(() => { isOpen.value = true }, 600)
})
onBeforeUnmount(() => {
  clearTimeout(autoStart)
  cancelAnimationFrame(frame)
  window.removeEventListener('keydown', onKeydown, true)
  isOpen.value = false // logged out half-way: not "seen"
})
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="tour no-print">
      <div class="tour-shield" :class="{ 'is-dark': !spot }" @wheel.prevent @touchmove.prevent />
      <div
        v-if="spot" class="tour-spot"
        :style="{ left: `${spot.left}px`, top: `${spot.top}px`, width: `${spot.width}px`, height: `${spot.height}px` }"
      />
      <section
        ref="cardEl" class="tour-card" role="dialog" aria-modal="true" aria-labelledby="tour-title" aria-describedby="tour-body"
        :style="{ left: `${cardPos.left}px`, top: `${cardPos.top}px` }"
      >
        <div v-if="step" class="tour-progress">
          <span class="tour-dots" aria-hidden="true">
            <i v-for="n in steps.length" :key="n" :class="{ on: n <= index }" />
          </span>
          <span>{{ index }} / {{ steps.length }}</span>
          <button type="button" class="tour-skip" @click="close">{{ t('tour.skip') }}</button>
        </div>
        <h3 id="tour-title">{{ title }}</h3>
        <p id="tour-body">{{ body }}</p>

        <div v-if="step" class="tour-buttons">
          <button v-if="index > 1" type="button" class="tour-btn" :disabled="busy" @click="goTo(index - 1)">{{ t('tour.prev') }}</button>
          <button type="button" class="tour-btn is-primary" :disabled="busy" @click="goTo(index + 1)">{{ t('tour.next') }}</button>
        </div>
        <div v-else-if="!isLast" class="tour-buttons is-stacked">
          <button type="button" class="tour-btn is-primary" :disabled="busy" @click="goTo(1)">{{ t('tour.begin') }}</button>
          <button type="button" class="tour-btn is-quiet" @click="close">{{ t('tour.later') }}</button>
        </div>
        <div v-else class="tour-buttons is-stacked">
          <button
            v-for="(action, i) in actions" :key="action.key" type="button" class="tour-btn" :class="{ 'is-primary': i === 0 }"
            @click="take(action)"
          >
            {{ t(`tour.actions.${action.key}`) }}
          </button>
          <button type="button" class="tour-btn" :class="actions.length ? 'is-quiet' : 'is-primary'" @click="close">{{ t('tour.explore') }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
/* Above the whole app, but below Element Plus's dialogs (from 2000 up): the
   page being left may have to ask about unsaved figures first. */
.tour {
  position: fixed;
  inset: 0;
  z-index: 1900;
}

.tour-shield {
  position: absolute;
  inset: 0;
  touch-action: none;
}

.tour-shield.is-dark {
  background: rgba(15, 18, 28, 0.62);
}

.tour-spot {
  position: absolute;
  border-radius: 14px;
  box-shadow: 0 0 0 3px #fff, 0 0 0 200vmax rgba(15, 18, 28, 0.62);
  pointer-events: none;
  transition: left 240ms ease, top 240ms ease, width 240ms ease, height 240ms ease;
}

.tour-card {
  position: absolute;
  box-sizing: border-box;
  width: min(360px, calc(100vw - 24px));
  max-height: calc(100vh - 24px);
  overflow-y: auto;
  padding: 18px 20px 20px;
  border-radius: 16px;
  background: var(--surface);
  color: var(--text-primary);
  box-shadow: 0 18px 50px rgba(0, 0, 0, 0.35);
  transition: left 240ms ease, top 240ms ease;
}

.tour-progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 13px;
  color: var(--text-secondary);
}

.tour-dots {
  display: inline-flex;
  gap: 5px;
}

.tour-dots i {
  width: 16px;
  height: 4px;
  border-radius: 2px;
  background: var(--track-bg);
}

.tour-dots i.on {
  background: var(--accent);
}

.tour-skip {
  margin: -8px -8px -8px auto;
  padding: 8px;
  border: 0;
  background: none;
  color: var(--text-secondary);
  font: inherit;
  cursor: pointer;
}

.tour-card h3 {
  margin: 0 0 8px;
  font-size: 19px;
  line-height: 1.4;
}

.tour-card p {
  margin: 0;
  font-size: 15px;
  line-height: 1.7;
  color: var(--text-secondary);
}

.tour-buttons {
  display: flex;
  gap: 10px;
  margin-top: 18px;
}

.tour-buttons.is-stacked {
  flex-direction: column;
}

.tour-btn {
  flex: 1;
  min-height: 46px;
  padding: 8px 14px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
  color: var(--text-primary);
  font: inherit;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
}

.tour-btn.is-primary {
  border-color: var(--accent);
  background: var(--accent);
  color: #fff;
}

.tour-btn.is-quiet {
  border-color: transparent;
  background: none;
  color: var(--text-secondary);
}

.tour-btn:disabled {
  opacity: 0.6;
  cursor: default;
}

.tour-btn:focus-visible,
.tour-skip:focus-visible {
  outline: 3px solid var(--accent);
  outline-offset: 2px;
}

@media (prefers-reduced-motion: reduce) {
  .tour-spot,
  .tour-card {
    transition: none;
  }
}
</style>
