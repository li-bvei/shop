/** What the first-visit tour shows, per role. Pure data: the texts are
 * `tour.steps.<key>` in the locale files, and `target` is the `data-tour`
 * value of the element to light up (tests/guidedTour.test.ts checks that
 * both exist). */
export type TourRole = 'admin' | 'branch' | 'staff' | 'accountant'

export interface TourStep {
  key: string
  /** What to light up on the page. */
  target?: string
  /** On a phone: the button of the bottom bar this step is about, lit up
   * together with `target` on the page it opens. */
  tab?: string
  /** The page it is on; left out for what is on every page. */
  route?: string
  /** Opens last month's figures: in the first days of a month this month's
   * are still too few to have anything to say. */
  lastMonth?: boolean
  /** Skipped when the account doesn't have this module. */
  feature?: string
}

export interface TourAction {
  key: string
  route: string
}

const menu: TourStep = { key: 'menu', target: 'menu' }
const monthly: TourStep = { key: 'monthly', route: '/monthly-analysis', target: 'monthly-highlights', lastMonth: true }

const OWNER_STEPS: TourStep[] = [
  { key: 'revenue', route: '/dashboard', target: 'revenue' },
  { key: 'radar', route: '/dashboard', target: 'radar' },
  { key: 'dailyReport', route: '/daily-report', target: 'daily-sales' },
  monthly,
  menu,
]

const STEPS: Record<TourRole, TourStep[]> = {
  admin: OWNER_STEPS,
  branch: OWNER_STEPS,
  staff: [
    { key: 'myShifts', route: '/my-shifts', target: 'next-shift', feature: 'scheduling' },
    { key: 'punch', route: '/my-attendance', target: 'punch', feature: 'attendance' },
  ],
  accountant: [
    monthly,
    { key: 'export', route: '/monthly-analysis', target: 'accounting-export' },
    menu,
  ],
}

// Where to go next, offered on the last card so nobody is left standing.
const ACTIONS: Record<TourRole, TourAction[]> = {
  admin: [{ key: 'dailyReport', route: '/daily-report' }, { key: 'dashboard', route: '/dashboard' }],
  branch: [{ key: 'dailyReport', route: '/daily-report' }, { key: 'dashboard', route: '/dashboard' }],
  staff: [],
  accountant: [],
}

export function tourSteps(role: TourRole, enabledFeatures: readonly string[]): TourStep[] {
  const steps = STEPS[role].filter((step) => !step.feature || enabledFeatures.includes(step.feature))
  return steps.length ? steps : [menu]
}

// On a phone the bottom bar is the way around, so there the tour simply goes
// along it: every button once, from left to right.
const TAB_STEPS: Record<string, TourStep> = {
  '/dashboard': { key: 'home', target: 'revenue' },
  '/monthly-analysis': monthly,
  '/daily-report': { key: 'dailyReport', target: 'daily-sales' },
  '/purchasing': { key: 'purchasing', target: 'purchase-entry' },
  '/my-availability': { key: 'myAvailability', target: 'my-availability' },
  '/my-attendance': { key: 'punch', target: 'punch' },
  '/my-shifts': { key: 'myShifts', target: 'next-shift' },
  '/my-wages': { key: 'myWages', target: 'my-wages' },
}
// The same button, for those who can only look at what is behind it.
const purchasingView: TourStep = { key: 'purchasingView', target: 'purchase-records' }
const TAB_STEPS_OF_ROLE: Partial<Record<TourRole, Record<string, TourStep>>> = {
  admin: { '/purchasing': purchasingView },
  accountant: {
    '/dashboard': { key: 'revenue', target: 'revenue' },
    '/monthly-analysis': { key: 'export', target: 'accounting-export', lastMonth: true },
    '/daily-report': { key: 'dailyReportView', target: 'daily-sales' },
    '/purchasing': purchasingView,
  },
}

/** `tabs`: the pages on the bottom bar, in order. その他 always comes last. */
export function phoneTourSteps(role: TourRole, tabs: readonly string[]): TourStep[] {
  const steps = tabs.flatMap((path): TourStep[] => {
    const step = TAB_STEPS_OF_ROLE[role]?.[path] ?? TAB_STEPS[path]
    return step ? [{ ...step, route: path, tab: path }] : []
  })
  return [...steps, { key: 'menu', tab: 'more' }]
}

export function tourActions(role: TourRole): TourAction[] {
  return ACTIONS[role]
}

/** '2027-01-01' → '2026-12' */
export function previousMonth(today: string): string {
  const [year, month] = today.split('-').map(Number)
  return month === 1 ? `${year! - 1}-12` : `${year}-${String(month! - 1).padStart(2, '0')}`
}
