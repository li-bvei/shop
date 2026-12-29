import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { getGuestToken } from '@/api/guest'
import { FEATURE_DISABLED_EVENT, SESSION_EXPIRED_EVENT } from '@/api/http'

/** Where an account belongs by default. A platform super admin lives
 * entirely in the /platform console — never the per-chain operational
 * screens. Staff land on their availability page, which needs the
 * scheduling module; without it, the guide is the one page always there. */
export function homeRoute() {
  const auth = useAuthStore()
  if (auth.isSuperuser) return { name: 'platform-overview' }
  if (auth.role === 'staff') {
    if (auth.enabledFeatures.includes('scheduling')) return { name: 'my-availability' }
    if (auth.enabledFeatures.includes('attendance')) return { name: 'my-attendance' }
    return { name: 'guide' }
  }
  return { name: 'dashboard' }
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/register',
      name: 'register',
      component: () => import('@/views/RegisterView.vue'),
      meta: { public: true },
    },
    {
      // Public loyalty-card pages — outside AppShell, no auth. Japanese-first.
      path: '/pc',
      component: () => import('@/layouts/GuestShell.vue'),
      children: [
        {
          path: 'register',
          name: 'guest-register',
          component: () => import('@/views/guest/GuestRegisterView.vue'),
          meta: { public: true },
          // A returning customer who lands here WITHOUT a store token (stale
          // bookmark, typed URL) just goes to their card. With a token they
          // scanned the printed QR — let the view load so it records a
          // self-service check-in, then it redirects to the card itself.
          beforeEnter: (to) =>
            getGuestToken() && to.query.t === undefined && to.query.new === undefined
              ? { name: 'guest-card' }
              : true,
        },
        {
          path: 'card',
          name: 'guest-card',
          component: () => import('@/views/guest/GuestCardView.vue'),
          meta: { public: true },
        },
        {
          path: 'login',
          name: 'guest-login',
          component: () => import('@/views/guest/GuestLoginView.vue'),
          meta: { public: true },
        },
      ],
    },
    {
      // Counter-tablet kiosk pages — logged in (staff/branch/admin), but
      // full-screen with no admin chrome, so not AppShell children.
      path: '/kiosk/verify',
      name: 'promo-verify',
      component: () => import('@/views/staff/PromoVerifyView.vue'),
      meta: { roles: ['staff', 'branch', 'admin'], feature: 'promotions' },
    },
    {
      path: '/kiosk/redeem',
      name: 'promo-redeem',
      component: () => import('@/views/staff/PromoRedeemView.vue'),
      meta: { roles: ['staff', 'branch', 'admin'], feature: 'promotions' },
    },
    {
      // Personal draw-record tool, unrelated to the shops: a phone page of its
      // own, reached by URL (no menu entry on purpose). `public` = no shop
      // login; the page asks for its own passcode (components/lottery/LotteryLock.vue).
      path: '/lottery',
      name: 'lottery',
      component: () => import('@/views/LotteryView.vue'),
      meta: { public: true },
    },
    {
      path: '/',
      component: () => import('@/layouts/AppShell.vue'),
      redirect: () => homeRoute(),
      children: [
        {
          path: 'dashboard',
          name: 'dashboard',
          component: () => import('@/views/DashboardView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'] },
        },
        {
          path: 'monthly-analysis',
          name: 'monthly-analysis',
          component: () => import('@/views/MonthlyAnalysisView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'] },
        },
        {
          path: 'daily-report',
          name: 'daily-report',
          component: () => import('@/views/DailyReportView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'] },
        },
        {
          path: 'purchasing',
          name: 'purchasing',
          component: () => import('@/views/PurchasingView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'], feature: 'purchasing' },
        },
        {
          path: 'suppliers',
          name: 'suppliers',
          component: () => import('@/views/SuppliersView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'], feature: 'suppliers' },
        },
        {
          path: 'billing',
          name: 'billing',
          component: () => import('@/views/BillingView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'], feature: 'billing' },
        },
        {
          path: 'products',
          name: 'products',
          component: () => import('@/views/ProductsView.vue'),
          meta: { roles: ['admin', 'branch'], feature: 'products' },
        },
        {
          path: 'inventory',
          name: 'inventory',
          component: () => import('@/views/InventoryView.vue'),
          meta: { roles: ['admin', 'branch'], feature: 'inventory' },
        },
        {
          path: 'staff',
          name: 'staff',
          component: () => import('@/views/StaffView.vue'),
          meta: { roles: ['admin', 'branch'] },
        },
        {
          path: 'scheduling',
          name: 'scheduling',
          component: () => import('@/views/SchedulingView.vue'),
          meta: { roles: ['admin', 'branch'], feature: 'scheduling' },
        },
        {
          path: 'attendance',
          name: 'attendance',
          component: () => import('@/views/AttendanceView.vue'),
          meta: { roles: ['admin', 'branch'], feature: 'attendance' },
        },
        {
          path: 'wages',
          name: 'wages',
          component: () => import('@/views/WagesView.vue'),
          meta: { roles: ['admin', 'branch', 'accountant'], feature: 'wages' },
        },
        {
          path: 'promotions',
          name: 'promotions',
          component: () => import('@/views/PromotionsView.vue'),
          meta: { roles: ['admin', 'branch'], feature: 'promotions' },
        },
        {
          // The guided product tour. Open to admin and branch accounts —
          // it doubles as onboarding for a new customer, not only as a
          // sales script, and it only ever links to screens the account
          // can already reach.
          path: 'demo',
          name: 'demo',
          component: () => import('@/views/DemoView.vue'),
          meta: { roles: ['admin', 'branch'] },
        },
        {
          // The operating guide is open to every signed-in role, including
          // staff and accountant — chapters filter by role & modules.
          path: 'guide',
          name: 'guide',
          component: () => import('@/views/GuideView.vue'),
          meta: { roles: ['admin', 'branch', 'staff', 'accountant'] },
        },
        {
          path: 'settings',
          name: 'settings',
          component: () => import('@/views/SettingsView.vue'),
          meta: { roles: ['admin', 'branch'] },
        },
        {
          path: 'my-availability',
          name: 'my-availability',
          component: () => import('@/views/staff/MyAvailabilityView.vue'),
          meta: { roles: ['staff'], feature: 'scheduling' },
        },
        {
          path: 'my-shifts',
          name: 'my-shifts',
          component: () => import('@/views/staff/MyShiftsView.vue'),
          meta: { roles: ['staff'], feature: 'scheduling' },
        },
        {
          path: 'my-attendance',
          name: 'my-attendance',
          component: () => import('@/views/staff/MyAttendanceView.vue'),
          meta: { roles: ['staff'], feature: 'attendance' },
        },
        {
          path: 'my-wages',
          name: 'my-wages',
          component: () => import('@/views/staff/MyWagesView.vue'),
          meta: { roles: ['staff'], feature: 'wages' },
        },
        {
          path: 'my-password',
          name: 'my-password',
          component: () => import('@/views/staff/MyPasswordView.vue'),
          meta: { roles: ['staff', 'accountant'] },
        },
        {
          path: 'feature-unavailable',
          name: 'feature-unavailable',
          component: () => import('@/views/FeatureUnavailableView.vue'),
        },
        {
          path: 'platform/overview',
          name: 'platform-overview',
          component: () => import('@/views/platform/PlatformOverviewView.vue'),
          meta: { superuser: true },
        },
        {
          path: 'platform/manage',
          name: 'platform-manage',
          component: () => import('@/views/platform/PlatformFeaturesView.vue'),
          meta: { superuser: true },
        },
      ],
    },
    // Unknown URLs used to render an empty shell.
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach((to) => {
  const auth = useAuthStore()
  if (!to.meta.public && !auth.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  // `?add=1` = deliberately opening the login form in a new tab to sign in
  // as a second account (admin + a branch login side by side). The token is
  // read sessionStorage-first (see api/http.ts), so that tab's login won't
  // disturb the others.
  if (to.name === 'login' && auth.isLoggedIn && !to.query.add) {
    return homeRoute()
  }
  // Platform super admin lives only in the /platform console — the
  // per-chain operational screens (dashboards, daily reports, …) aren't
  // theirs to run.
  // Public pages (/pc guest card, /login?add=1) stay reachable.
  if (auth.isLoggedIn && auth.isSuperuser && !to.meta.public && !String(to.path).startsWith('/platform/')) {
    return homeRoute()
  }
  // Route-level role gate — mirrors the backend's own permission checks,
  // never a substitute for them (every one of these endpoints is also
  // independently enforced server-side).
  const allowedRoles = to.meta.roles as string[] | undefined
  if (allowedRoles && auth.isLoggedIn && !allowedRoles.includes(auth.role)) {
    return homeRoute()
  }
  // Platform super-admin screen.
  if (to.meta.superuser && auth.isLoggedIn && !auth.isSuperuser) {
    return homeRoute()
  }
  // Per-organization module gate — the backend returns 403 `feature-disabled`
  // for the same modules; this just gives a friendlier landing page than a
  // raw error when someone follows a bookmarked/forced link.
  const feature = to.meta.feature as string | undefined
  if (feature && auth.isLoggedIn && !auth.enabledFeatures.includes(feature)) {
    return { name: 'feature-unavailable', query: { m: feature } }
  }
  return true
})

// A stored session that can no longer be refreshed used to leave the app
// "logged in" with every request failing until a manual reload.
window.addEventListener(SESSION_EXPIRED_EVENT, (event) => {
  const auth = useAuthStore()
  if (!auth.isLoggedIn) return
  const demoReset = Boolean((event as CustomEvent<{ demoReset?: boolean }>).detail?.demoReset)
  auth.logout({ notifyServer: false })
  if (demoReset) {
    ElMessage.warning(i18n.global.t('login.demoSessionReset'))
  }
  const current = router.currentRoute.value
  if (!current.meta.public) router.replace({ name: 'login', query: { redirect: current.fullPath } })
})

// The platform switched a module off while this tab was open: refresh the
// entitlement list (so the nav drops it) and show the explanation page.
window.addEventListener(FEATURE_DISABLED_EVENT, (event) => {
  const auth = useAuthStore()
  if (!auth.isLoggedIn) return
  const feature = String((event as CustomEvent).detail ?? '')
  auth.loadMe().catch(() => undefined)
  if (router.currentRoute.value.name !== 'feature-unavailable') {
    router.push({ name: 'feature-unavailable', query: feature ? { m: feature } : {} })
  }
})

export default router
