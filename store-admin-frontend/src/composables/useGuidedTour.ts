import { ref } from 'vue'

// One tour for the whole app: started from the banner, the guide pages or
// the first visit, shown by components/GuidedTour.vue in the shell.
const isOpen = ref(false)
const seenKey = (role: string) => `sa_tour_seen:${role}`

export function useGuidedTour() {
  function start() { isOpen.value = true }

  function hasSeen(role: string) {
    try {
      return localStorage.getItem(seenKey(role)) === '1'
    } catch {
      return true // storage disabled: better never by itself than every time
    }
  }

  function markSeen(role: string) {
    try {
      localStorage.setItem(seenKey(role), '1')
    } catch {
      /* private mode / storage disabled */
    }
  }

  return { isOpen, start, hasSeen, markSeen }
}
