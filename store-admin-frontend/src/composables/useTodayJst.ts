import { onBeforeUnmount, onMounted, ref } from 'vue'
import { todayJst } from '@/utils/format'

/**
 * Today's date (JST) as a ref that moves on when the day does. todayJst()
 * on its own is read once, so a page left open past midnight kept treating
 * yesterday as today. Re-read every minute and whenever the tab becomes
 * visible again; `onChange(previous, next)` runs when the date changes.
 */
export function useTodayJst(onChange?: (previous: string, next: string) => void) {
  const today = ref(todayJst())

  function refresh() {
    const next = todayJst()
    if (next === today.value) return
    const previous = today.value
    today.value = next
    onChange?.(previous, next)
  }

  let timer: number | undefined
  onMounted(() => {
    timer = window.setInterval(refresh, 60_000)
    document.addEventListener('visibilitychange', refresh)
  })
  onBeforeUnmount(() => {
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', refresh)
  })

  return { today, refresh }
}
