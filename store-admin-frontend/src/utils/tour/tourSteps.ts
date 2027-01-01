/** What the first-visit tour shows, per role. Pure data: the texts are
 * `tour.steps.<key>` in the locale files, and `target` is the `data-tour`
 * value of the element to light up (tests/guidedTour.test.ts checks that
 * both exist). */
export type TourRole = 'admin' | 'branch' | 'staff' | 'accountant'

export interface TourStep {
  key: string
  target: string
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

export function tourActions(role: TourRole): TourAction[] {
  return ACTIONS[role]
}

/** '2027-01-01' → '2026-12' */
export function previousMonth(today: string): string {
  const [year, month] = today.split('-').map(Number)
  return month === 1 ? `${year! - 1}-12` : `${year}-${String(month! - 1).padStart(2, '0')}`
}
