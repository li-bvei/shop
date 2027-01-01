import { defineStore } from 'pinia'
import { API_BASE, http, setTokens, clearTokens, getAccessToken, ApiError } from '@/api/http'
import { useBranchStore } from './branches'
import { usePreferenceStore } from './preference'

function notifyDemoLeave(explicit: boolean) {
  const token = getAccessToken()
  if (!token) return
  try {
    void fetch(`${API_BASE}/public/demo-leave/`, {
      method: 'POST',
      keepalive: true,
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ explicit }),
    })
  } catch {
    // best-effort beacon on logout / pagehide
  }
}

export type UserRole = 'admin' | 'branch' | 'staff' | 'accountant'

interface MeResponse {
  account: string
  displayName: string
  role: UserRole
  organizationNameZh: string
  organizationNameJa: string
  branchId: string | null
  branchNameZh: string | null
  branchNameJa: string | null
  staffMemberId: string | null
  isSuperuser: boolean
  enabledFeatures: string[]
  entitledFeatures?: string[]
  hiddenFeatures?: string[]
  subscriptionStatus?: string
  plan?: string
  expiresAt?: string | null
  isDemo: boolean
}

export const useAuthStore = defineStore('auth', {
  state: () => ({
    isLoggedIn: false,
    account: '',
    displayName: '',
    role: 'branch' as UserRole,
    organizationNameZh: '',
    organizationNameJa: '',
    branchId: null as string | null,
    branchNameZh: null as string | null,
    branchNameJa: null as string | null,
    staffMemberId: null as string | null,
    isSuperuser: false,
    isDemo: false,
    enabledFeatures: [] as string[],
    entitledFeatures: [] as string[],
    hiddenFeatures: [] as string[],
    subscriptionStatus: 'active',
    plan: 'starter',
    expiresAt: null as string | null,
  }),
  getters: {
    hasFeature: (state) => (feature: string) => state.enabledFeatures.includes(feature),
    isAccountant: (state) => state.role === 'accountant',
    isReadOnly: (state) => state.role === 'accountant' || state.subscriptionStatus === 'readonly_expired',
  },
  actions: {
    async login(account: string, password: string) {
      try {
        const { access, refresh } = await http.post<{ access: string; refresh: string }>('/token/', {
          username: account,
          password,
        })
        setTokens(access, refresh)
      } catch (err) {
        // Repeated attempts against this account/IP got rate-limited — a
        // real, distinguishable reason worth telling the user, unlike a
        // wrong password vs. no-such-account (never distinguished, so a
        // failed login can't be used to enumerate valid account names).
        if (err instanceof ApiError && err.status === 429) throw new Error('too-many-attempts')
        // Only a rejected account/password is "wrong credentials" — a
        // suspended tenant, a server error or no network each get their own
        // message, so nobody retypes a correct password over and over.
        if (err instanceof ApiError && err.messages().includes('organization-suspended')) throw new Error('organization-suspended')
        if (err instanceof ApiError && err.messages().includes('registration-pending')) throw new Error('registration-pending')
        if (err instanceof ApiError && err.messages().includes('registration-rejected')) throw new Error('registration-rejected')
        if (err instanceof ApiError && (err.status === 400 || err.status === 401)) throw new Error('invalid-credentials')
        if (err instanceof ApiError) throw new Error('server-error')
        throw new Error('network-error')
      }
      await this.loadMe()
      // The boot-time preference.init() in main.ts already ran with no
      // token and settled on defaults — re-run it now that one exists so
      // this account's actual saved locale/theme take effect immediately.
      await usePreferenceStore().init(this.isDemo)
    },
    async loginDemo(role: 'admin' | 'branch' | 'staff' | 'accountant' = 'admin') {
      const res = await fetch(`${API_BASE}/public/demo-login/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role }),
      })
      if (!res.ok) {
        if (res.status === 404) throw new Error('demo-not-available')
        if (res.status === 429) throw new Error('too-many-attempts')
        throw new Error('server-error')
      }
      const { access, refresh } = (await res.json()) as { access: string; refresh: string }
      setTokens(access, refresh)
      await this.loadMe()
      await usePreferenceStore().init(this.isDemo)
    },
    async loadMe() {
      const me = await http.get<MeResponse>('/auth/me/')
      this.isLoggedIn = true
      this.account = me.account
      this.displayName = me.displayName
      this.role = me.role
      this.organizationNameZh = me.organizationNameZh
      this.organizationNameJa = me.organizationNameJa
      this.branchId = me.branchId
      this.branchNameZh = me.branchNameZh
      this.branchNameJa = me.branchNameJa
      this.staffMemberId = me.staffMemberId
      this.isSuperuser = me.isSuperuser ?? false
      this.isDemo = me.isDemo ?? false
      this.enabledFeatures = me.enabledFeatures ?? []
      this.entitledFeatures = me.entitledFeatures ?? me.enabledFeatures ?? []
      this.hiddenFeatures = me.hiddenFeatures ?? []
      this.subscriptionStatus = me.subscriptionStatus ?? 'active'
      this.plan = me.plan ?? 'starter'
      this.expiresAt = me.expiresAt ?? null
    },
    /** Called once at app boot — restores the session from a stored token
     * (survives a page reload) instead of forcing a fresh login every time. */
    async restoreSession() {
      if (!getAccessToken()) return
      try {
        await this.loadMe()
      } catch (err) {
        if (err instanceof ApiError) clearTokens()
      }
    },
    leaveDemoOnPagehide() {
      if (this.isDemo) notifyDemoLeave(false)
    },
    logout(options?: { notifyServer?: boolean }) {
      if (this.isDemo && options?.notifyServer !== false) {
        notifyDemoLeave(true)
      }
      clearTokens()
      // The next account to log in here may belong to another company.
      useBranchStore().$reset()
      this.isLoggedIn = false
      this.account = ''
      this.displayName = ''
      this.role = 'branch'
      this.organizationNameZh = ''
      this.organizationNameJa = ''
      this.branchId = null
      this.branchNameZh = null
      this.branchNameJa = null
      this.staffMemberId = null
      this.isSuperuser = false
      this.isDemo = false
      this.enabledFeatures = []
      this.entitledFeatures = []
      this.hiddenFeatures = []
      this.subscriptionStatus = 'active'
      this.plan = 'starter'
      this.expiresAt = null
    },
  },
})
