import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, it } from 'node:test'
import zh from '../src/i18n/locales/zh.ts'
import { tourLayout, tourScroll, type Box } from '../src/utils/tour/tourLayout.ts'
import { previousMonth, tourActions, tourSteps, type TourRole } from '../src/utils/tour/tourSteps.ts'

const ROLES: TourRole[] = ['admin', 'branch', 'staff', 'accountant']
const ALL = ['scheduling', 'attendance']
const src = join(import.meta.dirname, '../src')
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

describe('guided tour', () => {
  it('points every step at an element and a page that exist, with its texts', () => {
    for (const role of ROLES) {
      const steps = tourSteps(role, ALL)
      assert.ok(steps.length >= 2 && steps.length <= 5, `${role} has ${steps.length} steps`)
      for (const step of steps) {
        assert.ok(markup.includes(`data-tour="${step.target}"`), `no element for ${step.target}`)
        assert.ok(step.key in zh.tour.steps, `no text for ${step.key}`)
        if (step.route) assert.ok(routes.includes(`path: '${step.route.slice(1)}'`), `no page ${step.route}`)
      }
      for (const action of tourActions(role)) assert.ok(action.key in zh.tour.actions, `no text for ${action.key}`)
    }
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

  it('scrolls only when the target cannot be read where it is', () => {
    assert.equal(tourScroll({ left: 0, top: 120, width: 300, height: 200 }, CARD, DESKTOP, 50), 0)
    assert.equal(tourScroll({ left: 0, top: 900, width: 300, height: 200 }, CARD, DESKTOP, 50), 900 - 64)
  })
})
