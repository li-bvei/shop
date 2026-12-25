import { useI18n } from 'vue-i18n'
import { weekdayOf } from '@/utils/lotteryEntry'

/** YYYY-MM-DD → the wording used on /lottery. */
export function useLotteryDates() {
  const { t } = useI18n()
  const weekday = (iso: string) => t('common.weekdayShort').split(',')[weekdayOf(iso)] ?? ''
  const parts = (iso: string) => ({ y: Number(iso.slice(0, 4)), m: Number(iso.slice(5, 7)), d: Number(iso.slice(8, 10)), w: weekday(iso) })
  /** 12月25日（周五） */
  const shortDay = (iso: string) => t('lottery.dayLabel', parts(iso))
  /** 2026年12月 */
  const monthLabel = (iso: string) => t('lottery.monthLabel', parts(iso))
  /** With the year, for days outside `today`'s year. */
  const longDay = (iso: string, today: string) => (iso.slice(0, 4) === today.slice(0, 4) ? shortDay(iso) : t('lottery.dayLabelYear', parts(iso)))
  const monthDay = (iso: string) => t('lottery.monthDay', parts(iso))
  /** A batch by its own name; one without a name by its days, in words
   * instead of the server's 2026-12-20〜2026-12-22. */
  function batchName(name: string, start: string, end: string): string {
    if (name !== `${start}〜${end}`) return name
    return daySpan(start, end, start)
  }
  /** 9月1日〜9月30日, with years when either day is outside `today`'s. */
  function daySpan(from: string, to: string, today: string): string {
    const name = [from, to].every((iso) => iso.slice(0, 4) === today.slice(0, 4)) ? monthDay : (iso: string) => t('lottery.fullDate', parts(iso))
    return from === to ? name(from) : `${name(from)}〜${name(to)}`
  }
  return { weekday, shortDay, monthLabel, longDay, daySpan, batchName }
}
