import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, it } from 'node:test'
import zh from '../src/i18n/locales/zh.ts'
import { approach, shadePath, tabLayout, tourLayout, tourScroll, type Box } from '../src/utils/tour/tourLayout.ts'
import { phoneTourSteps, previousMonth, tourActions, tourSteps, type TourRole, type TourStep } from '../src/utils/tour/tourSteps.ts'

const ROLES: TourRole[] = ['admin', 'branch', 'staff', 'accountant']
const ALL = ['scheduling', 'attendance']
const src = join(import.meta.dirname, '../src')
const MANAGER_TABS = ['/dashboard', '/monthly-analysis', '/daily-report', '/purchasing']
const TABS: Record<TourRole, string[]> = {
  admin: MANAGER_TABS,
  branch: MANAGER_TABS,
  accountant: MANAGER_TABS,
  staff: ['/my-availability', '/my-attendance', '/my-shifts', '/my-wages'],
}
const vueFiles = (readdirSync(src, { recursive: true }) as string[]).filter((f) => f.endsWith('.vue'))
const markup = vueFiles.map((f) => readFileSync(join(src, f), 'utf8')).join('\n')
const routes = readFileSync(join(src, 'router/index.ts'), 'utf8')

const DESKTOP = { width: 1360, height: 800 }
const PHONE = { width: 375, height: 667 }
const CARD = { width: 351, height: 210 }

function assertOnScreen(card: { left: number; top: number }, screen: typeof PHONE) {
  assert.ok(card.left >= 0 && card.left + CARD.width <= screen.width, `left ${card.left}`)
  assert.ok(card.top >= 0 && card.top + CARD.height <= screen.height, `top ${card.top}`)
}
function overlaps(card: { left: number; top: number }, spot: Box) {
  return card.left < spot.left + spot.width && card.left + CARD.width > spot.left
    && card.top < spot.top + spot.height && card.top + CARD.height > spot.top
}

function assertStepExists(step: TourStep) {
  if (step.target) assert.ok(markup.includes(`data-tour="${step.target}"`), `no element for ${step.target}`)
  assert.ok(step.key in zh.tour.steps, `no text for ${step.key}`)
  if (step.route) assert.ok(routes.includes(`path: '${step.route.slice(1)}'`), `no page ${step.route}`)
}

describe('guided tour', () => {
  it('points every step at an element and a page that exist, with its texts', () => {
    for (const role of ROLES) {
      const steps = tourSteps(role, ALL)
      assert.ok(steps.length >= 2 && steps.length <= 5, `${role} has ${steps.length} steps`)
      steps.forEach(assertStepExists)
      for (const action of tourActions(role)) assert.ok(action.key in zh.tour.actions, `no text for ${action.key}`)
    }
  })

  it('goes along every button of the phone\'s bottom bar, from left to right', () => {
    assert.ok(markup.includes(':data-tour="`tab:${item.path}`"') && markup.includes('data-tour="tab:more"'))
    for (const role of ROLES) {
      const steps = phoneTourSteps(role, TABS[role])
      assert.deepEqual(steps.map((s) => s.tab), [...TABS[role], 'more'], role)
      assert.ok(steps.slice(0, -1).every((s) => s.route === s.tab && s.target), role)
      steps.forEach(assertStepExists)
    }
    // A module the account doesn't have has no button, and so no step.
    assert.deepEqual(phoneTourSteps('branch', ['/dashboard']).map((s) => s.tab), ['/dashboard', 'more'])
  })

  it('tells only those who can enter figures to enter them', () => {
    const keys = (role: TourRole) => phoneTourSteps(role, TABS[role]).map((s) => s.key)
    assert.ok(keys('branch').includes('purchasing') && keys('branch').includes('dailyReport'))
    assert.ok(keys('admin').includes('purchasingView'))
    assert.ok(keys('accountant').includes('purchasingView') && keys('accountant').includes('dailyReportView'))
  })

  it('leaves out modules the account does not have', () => {
    assert.deepEqual(tourSteps('staff', ['attendance']).map((s) => s.key), ['punch'])
    assert.deepEqual(tourSteps('staff', []).map((s) => s.key), ['menu'])
  })

  it('opens the month before the current one, across a new year too', () => {
    assert.equal(previousMonth('2027-01-01'), '2026-12')
    assert.equal(previousMonth('2027-11-30'), '2027-10')
  })

  it('puts the card in the middle when there is nothing to light up', () => {
    const { card, spot } = tourLayout(null, CARD, PHONE)
    assert.equal(spot, null)
    assertOnScreen(card, PHONE)
  })

  it('never covers the lit area and never leaves the screen', () => {
    const targets: [Box, typeof PHONE][] = [
      [{ left: 0, top: 80, width: 224, height: 720 }, DESKTOP], // the sidebar
      [{ left: 250, top: 120, width: 700, height: 300 }, DESKTOP],
      [{ left: 250, top: 120, width: 1080, height: 300 }, DESKTOP],
      [{ left: 900, top: 120, width: 430, height: 560 }, DESKTOP],
      [{ left: 300, top: 607, width: 75, height: 60 }, PHONE], // the bottom bar
      [{ left: 16, top: 90, width: 343, height: 200 }, PHONE],
      [{ left: 16, top: 90, width: 343, height: 900 }, PHONE], // taller than the screen
    ]
    for (const [target, screen] of targets) {
      const { card, spot } = tourLayout(target, CARD, screen)
      assertOnScreen(card, screen)
      assert.ok(spot && spot.height > 40, `nothing lit for ${JSON.stringify(target)}`)
      assert.ok(!overlaps(card, spot), `card covers ${JSON.stringify(target)}`)
    }
  })

  it('lights up a button of the bottom bar and its page, with the card in between', () => {
    for (const screen of [PHONE, { width: 667, height: 375 }]) {
      const width = screen.width / 5
      for (let i = 0; i < 5; i++) {
        const tab = { left: i * width, top: screen.height - 60, width, height: 60 }
        for (const target of [null, { left: 16, top: 90, width: screen.width - 32, height: 900 }, { left: 16, top: 90, width: 90, height: 32 }]) {
          const { card, tab: lit, spot } = tabLayout(tab, target, CARD, screen)
          assertOnScreen(card, screen)
          assert.ok(!overlaps(card, lit), 'card covers the button')
          assert.ok(lit.left >= tab.left && lit.left + lit.width <= tab.left + tab.width, 'lights up a neighbour too')
          if (spot) assert.ok(!overlaps(card, spot), 'card covers the page')
          if (target && screen === PHONE) assert.ok(spot, 'page not lit')
        }
      }
    }
  })

  it('moves a light step by step and arrives exactly', () => {
    const to = { left: 300, top: 600, width: 75, height: 60 }
    let box: Box = { left: 0, top: 600, width: 75, height: 60 }
    let frames = 0
    while (box !== to && frames < 100) {
      const next = approach(box, to, 0.2)
      assert.ok(next.left > box.left && next.left <= to.left)
      box = next
      frames++
    }
    assert.ok(box === to && frames > 5, `${frames} frames`)
    assert.equal(approach({ ...to, left: 0 }, to, 1), to) // reduced motion
  })

  it('draws one closed hole per light, and no impossible corners', () => {
    const path = shadePath([{ left: 10, top: 10, width: 100, height: 50 }, { left: 0, top: 0, width: 6, height: 4 }], PHONE, 14)
    assert.equal(path.match(/z/g)?.length, 3)
    assert.ok(!/NaN|h-?0?\.?\d*e/.test(path) && path.includes('a2 2 '))
  })

  it('scrolls only when the target cannot be read where it is', () => {
    assert.equal(tourScroll({ left: 0, top: 120, width: 300, height: 200 }, CARD, DESKTOP, 50), 0)
    assert.equal(tourScroll({ left: 0, top: 900, width: 300, height: 200 }, CARD, DESKTOP, 50), 900 - 64)
  })
})
