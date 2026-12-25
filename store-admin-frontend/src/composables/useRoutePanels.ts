import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

/**
 * Full-screen panels / sheets kept in the URL (`?panel=person.form`), so the
 * phone's own back button or back gesture closes the top one instead of
 * leaving the page. Panels stack: opening pushes one history entry each.
 */
export function useRoutePanels() {
  const route = useRoute()
  const router = useRouter()
  const stack = computed(() => (typeof route.query.panel === 'string' && route.query.panel ? route.query.panel.split('.') : []))
  const locationFor = (names: string[]) => ({ query: { ...route.query, panel: names.length ? names.join('.') : undefined } })

  const isOpen = (name: string) => stack.value.includes(name)

  async function open(name: string) {
    if (!isOpen(name)) await router.push(locationFor([...stack.value, name]))
  }

  let closing: Promise<void> | null = null
  /** Closes `name` and whatever is stacked on it; resolves once the URL has
   * changed. A double tap must not go back twice and leave the page. */
  function close(name: string): Promise<void> {
    if (closing) return closing
    const index = stack.value.indexOf(name)
    if (index < 0) return Promise.resolve()
    const steps = stack.value.length - index
    closing = new Promise<void>((resolve) => {
      const stop = router.afterEach(() => { stop(); closing = null; resolve() })
      router.go(-steps)
    })
    return closing
  }

  /** A reloaded page has lost what the panels were showing: start clean. */
  async function reset() {
    if (stack.value.length) await router.replace(locationFor([]))
  }

  return { isOpen, open, close, reset }
}
