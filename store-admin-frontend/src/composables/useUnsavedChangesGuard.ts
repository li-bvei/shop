import { onBeforeUnmount, onMounted } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import i18n from '@/i18n'

/** Asks before throwing away typed-in work. Resolves true when the user
 * chose to discard (or there was nothing to ask about), false to stay. */
export async function confirmDiscardChanges(): Promise<boolean> {
  const t = i18n.global.t
  try {
    await ElMessageBox.confirm(t('common.unsavedLeaveConfirm'), t('common.unsavedTitle'), {
      type: 'warning',
      confirmButtonText: t('common.discardChanges'),
      cancelButtonText: t('common.keepEditing'),
    })
    return true
  } catch {
    return false
  }
}

/**
 * For a page with a form that is only saved by an explicit button: while
 * `isDirty()` is true, leaving through the app's menu asks first, and closing
 * / reloading the tab gets the browser's own "leave this page?" prompt.
 * Must be called from a route component's setup.
 */
export function useUnsavedChangesGuard(isDirty: () => boolean) {
  function onBeforeUnload(event: BeforeUnloadEvent) {
    if (!isDirty()) return
    event.preventDefault()
    // Older browsers only show the prompt when returnValue is set.
    event.returnValue = ''
  }
  onMounted(() => window.addEventListener('beforeunload', onBeforeUnload))
  onBeforeUnmount(() => window.removeEventListener('beforeunload', onBeforeUnload))
  onBeforeRouteLeave(async () => (isDirty() ? confirmDiscardChanges() : true))
}
