import '@/assets/styles/variables.css'
import 'element-plus/dist/index.css'
import '@/assets/styles/element-overrides.css'
import '@/assets/styles/global.css'
import '@/assets/styles/guest.css'

import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus, { ElMessage } from 'element-plus'
import VChart from 'vue-echarts'
import '@/echarts'

import App from './App.vue'
import router from './router'
import i18n from './i18n'
import { ApiError } from './api/http'
import { usePreferenceStore } from './stores/preference'
import { useAuthStore } from './stores/auth'

// 开发模式专用：控制台“自动登录并打开”通过网址 #dev_login= 交接令牌（生产构建不包含）
if (import.meta.env.DEV && location.hash.startsWith('#dev_login=')) {
  try {
    const t = JSON.parse(decodeURIComponent(location.hash.slice('#dev_login='.length)))
    sessionStorage.setItem('sa_access_token', t.access)
    sessionStorage.setItem('sa_refresh_token', t.refresh)
  } catch { /* ignore */ }
  history.replaceState(null, '', location.pathname + location.search)
}

const app = createApp(App)

app.use(createPinia())
app.use(i18n)
app.use(ElementPlus)
app.component('v-chart', VChart)

// A single bad row (a missing DTO field, a malformed number) should never be
// able to take down the whole app's navigation — without this, an uncaught
// render-time exception can leave Vue's internal patch state broken, and
// every subsequent route change silently does nothing (the sidebar highlight
// moves but the page never updates). This is a backstop, not a substitute
// for fixing the actual bug — it just keeps the app usable in the meantime.
let lastUnexpectedErrorAt = 0
function reportUnexpectedError(error: unknown) {
  console.error(error)
  // A 401 has already sent the user to /login (session over, or the demo was
  // restored, which says so itself); a red toast on top reads as a crash.
  if (error instanceof ApiError && error.status === 401) return
  const now = Date.now()
  if (now - lastUnexpectedErrorAt < 4000) return // avoid toast-spamming a repeating failure
  lastUnexpectedErrorAt = now
  ElMessage.error(i18n.global.t('common.unexpectedError'))
}

// Native <input type="number"> steps its value on mouse-wheel scroll while
// focused — easy to trigger by accident just scrolling the page over a
// number field (daily-report counts, cash-register denominations, purchase
// quantity/unit price...), silently changing a value nobody meant to touch.
// Blurring the field on wheel (capture phase, so it fires before the
// browser's own step-the-value handling) stops that without blocking the
// page's own scroll.
window.addEventListener(
  'wheel',
  () => {
    const el = document.activeElement
    if (el instanceof HTMLInputElement && el.type === 'number') el.blur()
  },
  { capture: true, passive: true },
)

// An <el-form> renders a real <form>; one with a single text field gets
// the browser's implicit submission on Enter, which reloaded the whole page
// (dialog, drawer and anything typed gone). Nothing in this SPA ever wants
// a native form submission — `@submit.prevent` handlers still run.
document.addEventListener(
  'submit',
  (event) => {
    if (event.target instanceof HTMLFormElement && event.target.classList.contains('el-form')) event.preventDefault()
  },
  { capture: true },
)

app.config.errorHandler = (err) => reportUnexpectedError(err)
// Vue's own scheduler routes most render/effect errors through errorHandler
// above, but a rejected promise outside any Vue-tracked async context (e.g.
// a plain fetch chain) surfaces only as an unhandledrejection event instead.
window.addEventListener('unhandledrejection', (event) => reportUnexpectedError(event.reason))

const auth = useAuthStore()
const preference = usePreferenceStore()

// Both must resolve before router is installed — app.use(router) is what
// fires the router's first navigation (and its beforeEach guard), not
// app.mount(). Installing it any earlier would let that guard run while
// isLoggedIn is still false, bouncing a still-valid session to /login
// before the stored token had a chance to be checked.
const session = auth.restoreSession()
Promise.all([session, preference.init(session.then(() => auth.isDemo))]).finally(() => {
  app.use(router)
  app.mount('#app')
})

// 开发模式：路由就绪后再清一次网址里的 #dev_login（路由会在加载时读走 hash）
if (import.meta.env.DEV) router.isReady().then(() => { if (location.hash.startsWith('#dev_login=')) history.replaceState(null, '', location.pathname + location.search) })
