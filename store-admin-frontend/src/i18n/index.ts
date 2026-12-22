import { createI18n } from 'vue-i18n'
import zh from './locales/zh'
import ja from './locales/ja'

export type AppLocale = 'zh' | 'ja'

// The admin UI's last language on this device, so the login page (first
// visit, logout, an expired session) is already in the language the person
// reads — it used to always open in Chinese. An account's saved preference
// still wins once logged in (stores/preference.ts).
const LOCALE_KEY = 'sa_locale'

export function rememberLocale(locale: AppLocale) {
  try {
    localStorage.setItem(LOCALE_KEY, locale)
  } catch {
    /* private mode / storage disabled */
  }
}

function initialLocale(): AppLocale {
  try {
    const stored = localStorage.getItem(LOCALE_KEY)
    if (stored === 'ja' || stored === 'zh') return stored
  } catch {
    /* fall through to the browser's language */
  }
  const languages = typeof navigator === 'undefined' ? [] : navigator.languages ?? [navigator.language]
  return languages.some((l) => l?.toLowerCase().startsWith('ja')) ? 'ja' : 'zh'
}

const i18n = createI18n({
  legacy: false,
  locale: initialLocale(),
  fallbackLocale: 'zh',
  messages: { zh, ja },
})

export default i18n
