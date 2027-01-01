import { defineStore } from 'pinia'
import { fetchUserPreference, saveUserPreference, type AppTheme } from '@/api/userSettings'
import { getAccessToken } from '@/api/http'
import i18n, { rememberLocale, type AppLocale } from '@/i18n'

function applyTheme(theme: AppTheme) {
  document.documentElement.setAttribute('data-theme', theme)
}

function applyLocale(locale: AppLocale) {
  i18n.global.locale.value = locale
  rememberLocale(locale)
}

export const usePreferenceStore = defineStore('preference', {
  state: () => ({
    // Until an account's preference is loaded: this device's last language
    // (or the browser's), see i18n/index.ts.
    locale: i18n.global.locale.value as AppLocale,
    theme: 'light' as AppTheme,
    ready: false,
  }),
  actions: {
    /** Called at app boot (only meaningful with a stored token — an
     * anonymous visitor on the login page has no account to fetch a
     * preference for) and again right after a fresh login succeeds.
     *
     * The demo's accounts are shared by all its visitors, so there the
     * language stays the one this person reads on this device instead of
     * whatever the account was left in (Chinese, after every restore). */
    async init(isDemo: boolean | Promise<boolean> = false) {
      if (getAccessToken()) {
        try {
          const [preference, keepLocale] = await Promise.all([fetchUserPreference(), isDemo])
          if (!keepLocale) this.locale = preference.locale
          this.theme = preference.theme
        } catch {
          // Stale/invalid token — auth.restoreSession() handles clearing it;
          // fall through to defaults so the UI still renders something.
        }
      }
      applyLocale(this.locale)
      applyTheme(this.theme)
      this.ready = true
    },
    /** `persist: false` is for the login page: nobody is signed in there
     * yet (or the token belongs to another tab's account), so the choice
     * only sticks on this device until the account's own preference loads. */
    async setLocale(locale: AppLocale, persist = true) {
      this.locale = locale
      applyLocale(locale)
      if (persist) await saveUserPreference({ locale: this.locale, theme: this.theme })
    },
    async setTheme(theme: AppTheme) {
      this.theme = theme
      applyTheme(theme)
      await saveUserPreference({ locale: this.locale, theme: this.theme })
    },
    async toggleTheme() {
      await this.setTheme(this.theme === 'light' ? 'dark' : 'light')
    },
  },
})
