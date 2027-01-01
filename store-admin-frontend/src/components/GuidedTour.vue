<script setup lang="ts">
/**
 * The first-visit tour: a welcome card, a handful of spots lit up one by one
 * on the real pages, and a last card that says what to do next. On a phone
 * it goes along the buttons of the bottom bar, one by one, and lights up the
 * button together with the page it opens.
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
import { tabLabelKey, useNavItems } from '@/composables/useNavItems'
import { useAuthStore } from '@/stores/auth'
import { todayJst } from '@/utils/format'
import { approach, shadePath, shrunk, tabLayout, tourLayout, tourScroll, type Box } from '@/utils/tour/tourLayout'
import { phoneTourSteps, previousMonth, tourActions, tourSteps, type TourAction, type TourStep } from '@/utils/tour/tourSteps'

const TARGET_TIMEOUT_MS = 6000
const GLIDE_MS = 75 // the lights cover two thirds of the way in this time
const LIGHT_RADIUS = 14

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const isMobile = useIsMobile()
const { navItems, systemItems, tabItems, overflowItems } = useNavItems()
const { isOpen, hasSeen, markSeen } = useGuidedTour()

const steps = computed(() => (isMobile.value
  ? phoneTourSteps(auth.role, tabItems.value.map((i) => i.path))
  : tourSteps(auth.role, auth.enabledFeatures)))
const actions = computed(() => tourActions(auth.role))

// 0 = welcome, 1…n = the spots, n + 1 = the last card.
const index = ref(0)
const busy = ref(false)
const step = computed(() => steps.value[index.value - 1])
const isLast = computed(() => index.value > steps.value.length)

/** The screens the tour didn't stop at, for "everything else is here". */
const otherScreens = computed(() => {
  const shown = new Set(steps.value.map((s) => s.route))
  const items = isMobile.value ? overflowItems.value : [...navItems.value.filter((i) => !shown.has(i.path)), ...systemItems.value]
  const names = items.filter((i) => !i.external).map((i) => t(i.labelKey))
  return names.slice(0, 6).join(locale.value === 'ja' ? '・' : '、')
})

/** What the lit button of the bottom bar is called. */
const tabName = computed(() => {
  const tab = step.value?.tab
  if (!tab) return ''
  const item = tabItems.value.find((i) => i.path === tab)
  return t('tour.tabName', { name: t(item ? tabLabelKey(item) : 'nav.tabMore') })
})

const title = computed(() => {
  if (step.value) return t(`tour.steps.${step.value.key}.title`)
  return t(isLast.value ? 'tour.finish.title' : 'tour.welcome.title')
})
const body = computed(() => {
  if (step.value) return t(`tour.steps.${step.value.key}.body`, { screens: otherScreens.value })
  const card = isLast.value ? 'finish' : 'welcome'
  const places = t(isMobile.value ? 'tour.tabPlaces' : 'tour.places', { count: steps.value.length })
  return t(`tour.${card}.${auth.isDemo ? 'demoBody' : 'liveBody'}`, { places })
})

// --- Position ------------------------------------------------------------

/** What is drawn at the moment; on its way to where it should be. */
interface Scene { card: Box; spot: Box | null; tab: Box | null }

const cardEl = ref<HTMLElement>()
const scene = ref<Scene>()
const screen = ref({ width: 0, height: 0 })
let targetEl: HTMLElement | null = null
let tabEl: HTMLElement | null = null
let frame = 0
let drawnAt = 0

const shade = computed(() => {
  const lights = [scene.value?.spot, scene.value?.tab].filter((box) => !!box)
  return `path(evenodd, "${shadePath(lights, screen.value, LIGHT_RADIUS)}")`
})

const screenSize = () => ({ width: document.documentElement.clientWidth, height: window.innerHeight })
const cardSize = () => ({ width: cardEl.value?.offsetWidth ?? 0, height: cardEl.value?.offsetHeight ?? 0 })
function boxOf(el: HTMLElement): Box {
  const { left, top, width, height } = el.getBoundingClientRect()
  return { left, top, width, height }
}
const shownBox = (el: HTMLElement | null) => (el && isShown(el) ? boxOf(el) : null)
const px = (box: Box) => ({ left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` })

function wantedScene(): Scene {
  const size = cardSize()
  const tab = shownBox(tabEl)
  if (tab) {
    const { card, ...lights } = tabLayout(tab, shownBox(targetEl), size, screenSize())
    return { card: { ...card, ...size }, ...lights }
  }
  const { card, spot } = tourLayout(shownBox(targetEl), size, screenSize())
  return { card: { ...card, ...size }, spot, tab: null }
}

// Measured on every frame while open: figures arrive after the page does
// and push things around, and the light has to stay on its target — and the
// target clear of the card.
function follow() {
  frame = requestAnimationFrame(follow)
  const now = performance.now()
  const passed = now - drawnAt
  drawnAt = now
  if (!cardEl.value || (busy.value && !tabEl)) return // stay put until the next spot is there
  if (targetEl && !busy.value && isShown(targetEl)) bringIntoView(targetEl)
  const from = scene.value
  const to = wantedScene()
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const share = still || !from ? 1 : 1 - Math.exp(-passed / GLIDE_MS)
  const light = (was: Box | null | undefined, box: Box | null) => box && approach(was ?? shrunk(box, 0.6), box, share)
  const next = { card: from ? approach(from.card, to.card, share) : to.card, spot: light(from?.spot, to.spot), tab: light(from?.tab, to.tab) }
  if (JSON.stringify(next) !== JSON.stringify(from)) scene.value = next
  const size = screenSize()
  if (size.width !== screen.value.width || size.height !== screen.value.height) screen.value = size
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
  if (getComputedStyle(el).position === 'fixed' || el.closest('.app-sidebar')) return
  const header = document.querySelector('.demo-banner')?.getBoundingClientRect().height ?? 0
  const { width, height } = screenSize()
  const bar = shownBox(tabEl)
  const top = tourScroll(boxOf(el), cardSize(), { width, height: bar ? bar.top : height }, header)
  if (Math.abs(top) >= 1) window.scrollBy({ top, behavior: 'instant' })
}

// --- Moving around -------------------------------------------------------

function focusPrimary() {
  cardEl.value?.querySelector<HTMLElement>('.is-primary')?.focus({ preventScroll: true })
}

/** Opens the step's page; false when the person chose to stay, with unsaved
 * figures, on the one they were on. */
async function openPage(target: TourStep | undefined) {
  if (!target?.route || route.path === target.route) return true
  await router.push({ path: target.route, query: target.lastMonth ? { month: previousMonth(todayJst()) } : {} })
  return route.path === target.route
}

async function goTo(next: number) {
  if (busy.value) return
  busy.value = true
  try {
    const target = steps.value[next - 1]
    if (target?.tab) {
      // The button first, at once; its page follows when it has loaded.
      targetEl = null
      tabEl = await findTarget(`tab:${target.tab}`)
      index.value = next
      if (!await openPage(target)) { close(); return }
    } else {
      if (!await openPage(target)) { close(); return }
      targetEl = target?.target ? await findTarget(target.target) : null
      tabEl = null
      if (!isOpen.value) return
      index.value = next
      if (isLast.value) markSeen(auth.role)
    }
  } finally {
    busy.value = false
  }
  await nextTick()
  focusPrimary()
  if (step.value?.tab && step.value.target) void lightUpPage(step.value)
}

async function lightUpPage(of: TourStep) {
  const el = await findTarget(of.target!)
  if (step.value?.key === of.key) targetEl = el // unless moved on in the meantime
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
  targetEl = tabEl = null
  scene.value = undefined
  await nextTick()
  window.addEventListener('keydown', onKeydown, true)
  follow()
  await nextTick()
  focusPrimary()
})

// Turned the phone, or resized the window across the breakpoint: the same
// step may be another one now, and its element is another one for sure.
watch(isMobile, () => {
  if (isOpen.value && index.value > 0) void goTo(Math.min(index.value, steps.value.length))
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
      <div class="tour-shade" :style="{ clipPath: shade }" />
      <div class="tour-shield" @wheel.prevent @touchmove.prevent />
      <div v-if="scene?.spot" class="tour-light" :style="px(scene.spot)" />
      <div v-if="scene?.tab" class="tour-light is-tab" :style="px(scene.tab)" />
      <section
        ref="cardEl" class="tour-card" role="dialog" aria-modal="true" aria-labelledby="tour-title" aria-describedby="tour-body"
        :style="{ left: `${scene?.card.left ?? 0}px`, top: `${scene?.card.top ?? 0}px` }"
      >
        <div v-if="step" class="tour-progress">
          <span class="tour-dots" aria-hidden="true">
            <i v-for="n in steps.length" :key="n" :class="{ on: n <= index }" />
          </span>
          <span>{{ index }} / {{ steps.length }}</span>
          <button type="button" class="tour-skip" @click="close">{{ t('tour.skip') }}</button>
        </div>
        <p v-if="tabName" class="tour-tab-name">{{ tabName }}</p>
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

.tour-shade,
.tour-shield {
  position: absolute;
  inset: 0;
}

.tour-shade {
  background: rgba(15, 18, 28, 0.62);
}

.tour-shield {
  touch-action: none;
}

.tour-light {
  position: absolute;
  border-radius: 14px;
  box-shadow: 0 0 0 3px #fff;
  pointer-events: none;
}

.tour-light.is-tab::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: inherit;
  box-shadow: 0 0 0 3px var(--accent);
  animation: tour-pulse 1.5s ease-out infinite;
}

@keyframes tour-pulse {
  from { transform: scale(1); opacity: 1; }
  80%, to { transform: scale(1.25); opacity: 0; }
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

.tour-card .tour-tab-name {
  margin-bottom: 2px;
  font-size: 14px;
  font-weight: 700;
  color: var(--accent);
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
  .tour-light.is-tab::after {
    animation: none;
  }
}
</style>
