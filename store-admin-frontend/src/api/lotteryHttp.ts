import { ref } from 'vue'
import { ApiError, API_BASE, acceptLanguageHeader } from './http'

/**
 * Requests of the /lottery page. The page has its own passcode, unrelated to
 * shop accounts, so nothing here reads or changes the shop's login: the
 * device is known by an HttpOnly cookie that only goes to /api/lottery/.
 */

/** True once the server has said this device is not signed in (never entered
 * the passcode, signed out, or the passcode was changed). */
export const lotteryLocked = ref(false)

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    credentials: 'include',
    headers: { 'Accept-Language': acceptLanguageHeader(), ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401) lotteryLocked.value = true
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => ({})))
  const text = res.status === 204 ? '' : await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

export const http = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body),
  patch: <T>(path: string, body?: unknown) => request<T>('PATCH', path, body),
  delete: <T>(path: string) => request<T>('DELETE', path),
}

const SESSION = '/lottery/session/'

/** Also renews the device's cookie. Rejects with a 401 when signed out. */
export async function checkLotterySession(): Promise<void> {
  await http.get(SESSION)
  lotteryLocked.value = false
}
export async function openLottery(passcode: string): Promise<void> {
  await http.post(SESSION, { passcode })
  lotteryLocked.value = false
}
export async function closeLottery(): Promise<void> {
  await http.delete(SESSION)
  lotteryLocked.value = true
}
