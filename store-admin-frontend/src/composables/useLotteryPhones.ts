import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

const STORAGE_KEY = 'lottery_show_phones'
const showPhones = ref(localStorage.getItem(STORAGE_KEY) === 'true')

/** The "show full numbers" switch, shared by every /lottery component, and
 * the one-line description that tells one person's many phones apart. */
export function useLotteryPhones() {
  const { t } = useI18n()

  function togglePhones() {
    showPhones.value = !showPhones.value
    localStorage.setItem(STORAGE_KEY, String(showPhones.value))
  }

  function describePhone(row: { phone: string; phoneLastFour: string; mobileModel?: string; contact?: string }): string {
    const number = showPhones.value && row.phone ? row.phone : row.phoneLastFour ? t('lottery.tail', { digits: row.phoneLastFour }) : ''
    const parts = [number, row.mobileModel].filter(Boolean)
    if (!parts.length && row.contact) parts.push(row.contact)
    return parts.join(' · ') || t('lottery.noPhone')
  }

  return { showPhones, togglePhones, describePhone }
}
