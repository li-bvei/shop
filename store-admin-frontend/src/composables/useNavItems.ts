import { computed } from 'vue'
import {
  Odometer, Document, Box, OfficeBuilding, User, Setting, TrendCharts, Calendar, Money, Lock, Clock,
  Goods, Files, Present, Postcard, Compass, QuestionFilled, Switch as SwitchIcon, Tickets,
} from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/auth'

/** The four screens a manager actually lives in: tabs of their own on the
 * phone's bottom bar, where everything else is behind その他. */
const PRIMARY_PATHS = ['/dashboard', '/monthly-analysis', '/daily-report', '/purchasing']

const SHORT_LABEL_KEYS: Record<string, string> = {
  '/dashboard': 'nav.tabHome',
  '/monthly-analysis': 'nav.tabManagement',
  '/daily-report': 'nav.tabDailyReport',
  '/purchasing': 'nav.tabPurchasing',
}
export function tabLabelKey(item: NavItem) { return SHORT_LABEL_KEYS[item.path] ?? item.labelKey }

export interface NavItem {
  path: string
  icon: unknown
  labelKey: string
  // Opens in a new browser tab instead of navigating the admin shell —
  // the counter-reception kiosk is a separate workstation surface, so
  // clicking it must not replace whatever the manager was looking at.
  external?: boolean
  // Hidden unless the account's Organization is entitled to this module
  // (common.features on the backend).
  feature?: string
}

const adminBranchNavItems: NavItem[] = [
  { path: '/dashboard', icon: Odometer, labelKey: 'nav.dashboard' },
  { path: '/monthly-analysis', icon: TrendCharts, labelKey: 'nav.monthlyAnalysis' },
  { path: '/daily-report', icon: Document, labelKey: 'nav.dailyReport' },
  { path: '/purchasing', icon: Box, labelKey: 'nav.purchasing', feature: 'purchasing' },
  { path: '/suppliers', icon: OfficeBuilding, labelKey: 'nav.suppliers', feature: 'suppliers' },
  { path: '/billing', icon: Tickets, labelKey: 'nav.billing', feature: 'billing' },
  { path: '/products', icon: Goods, labelKey: 'nav.products', feature: 'products' },
  { path: '/inventory', icon: Files, labelKey: 'nav.inventory', feature: 'inventory' },
  { path: '/staff', icon: User, labelKey: 'nav.staff' },
  { path: '/scheduling', icon: Calendar, labelKey: 'nav.scheduling', feature: 'scheduling' },
  { path: '/attendance', icon: Clock, labelKey: 'nav.attendance', feature: 'attendance' },
  { path: '/wages', icon: Money, labelKey: 'nav.wages', feature: 'wages' },
  { path: '/promotions', icon: Present, labelKey: 'nav.promotions', feature: 'promotions' },
  { path: '/kiosk/verify', icon: Postcard, labelKey: 'nav.promoVerify', external: true, feature: 'promotions' },
]

const staffNavItems: NavItem[] = [
  { path: '/my-availability', icon: Calendar, labelKey: 'nav.myAvailability', feature: 'scheduling' },
  { path: '/my-attendance', icon: Clock, labelKey: 'nav.myAttendance', feature: 'attendance' },
  { path: '/my-shifts', icon: Document, labelKey: 'nav.myShifts', feature: 'scheduling' },
  { path: '/my-wages', icon: Money, labelKey: 'nav.myWages', feature: 'wages' },
  { path: '/kiosk/verify', icon: Postcard, labelKey: 'nav.promoVerify', external: true, feature: 'promotions' },
]

const accountantNavItems: NavItem[] = [
  { path: '/dashboard', icon: Odometer, labelKey: 'nav.dashboard' },
  { path: '/monthly-analysis', icon: TrendCharts, labelKey: 'nav.monthlyAnalysis' },
  { path: '/daily-report', icon: Document, labelKey: 'nav.dailyReport' },
  { path: '/purchasing', icon: Box, labelKey: 'nav.purchasing', feature: 'purchasing' },
  { path: '/suppliers', icon: OfficeBuilding, labelKey: 'nav.suppliers', feature: 'suppliers' },
  { path: '/billing', icon: Tickets, labelKey: 'nav.billing', feature: 'billing' },
  { path: '/wages', icon: Money, labelKey: 'nav.wages', feature: 'wages' },
]

// A platform super admin never touches the per-chain operational screens —
// their whole world is the /platform console.
const platformNavItems: NavItem[] = [
  { path: '/platform/overview', icon: TrendCharts, labelKey: 'nav.platformOverview' },
  { path: '/platform/manage', icon: SwitchIcon, labelKey: 'nav.platformManage' },
]

/** The role- and feature-filtered navigation, shared by the desktop sidebar
 * and the phone bottom bar so both always show exactly the same set. */
export function useNavItems() {
  const auth = useAuthStore()

  function visible(items: NavItem[]) {
    return items.filter((i) => !i.feature || auth.enabledFeatures.includes(i.feature))
  }

  const navItems = computed(() => {
    if (auth.isSuperuser) return platformNavItems
    if (auth.role === 'staff') return visible(staffNavItems)
    if (auth.role === 'accountant') return visible(accountantNavItems)
    return visible(adminBranchNavItems)
  })
  const systemItems = computed<NavItem[]>(() => {
    if (auth.isSuperuser) return []
    if (auth.role === 'staff' || auth.role === 'accountant') {
      return [
        { path: '/guide', icon: QuestionFilled, labelKey: 'nav.guide' },
        { path: '/my-password', icon: Lock, labelKey: 'nav.myPassword' },
      ]
    }
    return [
      { path: '/guide', icon: QuestionFilled, labelKey: 'nav.guide' },
      { path: '/demo', icon: Compass, labelKey: 'nav.demo' },
      { path: '/settings', icon: Setting, labelKey: 'nav.settings' },
    ]
  })

  // The phone's bottom bar. PRIMARY_PATHS get a tab each. Everything else —
  // and any item the account isn't entitled to, which `navItems` has already
  // dropped — stays reachable through その他, so role/feature gating is
  // exactly the desktop sidebar's, never a second copy of it.
  const tabItems = computed<NavItem[]>(() => {
    // Staff and platform super admins have none of those four screens; give
    // them their own first few entries directly instead of an empty bar.
    if (auth.isSuperuser || auth.role === 'staff') return navItems.value.filter((i) => !i.external).slice(0, 4)
    return navItems.value.filter((i) => PRIMARY_PATHS.includes(i.path))
  })
  const overflowItems = computed<NavItem[]>(() => [
    ...navItems.value.filter((i) => !tabItems.value.includes(i)),
    ...systemItems.value,
  ])
  return { navItems, systemItems, tabItems, overflowItems }
}
