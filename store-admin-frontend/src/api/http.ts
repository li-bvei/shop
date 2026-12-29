import i18n from '@/i18n'

const configuredApiBase = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '')
// Localhost fallback exists only in Vite development mode. Production uses
// the deployment-provided value, or a same-origin /api path as the safe
// default; a production bundle can therefore never silently call a laptop.
export const API_BASE = configuredApiBase || (import.meta.env.DEV ? 'http://localhost:8000/api' : '/api')

const ACCESS_KEY = 'sa_access_token'
const REFRESH_KEY = 'sa_refresh_token'

// Session tokens are read sessionStorage-first, localStorage-second, so two
// tabs can hold two different accounts at once (e.g. admin + a branch login).
// A plain new tab has no sessionStorage, so it inherits the localStorage
// session — the normal single-account flow ("log in once, works everywhere")
// is unchanged. A tab only gets its own isolated session by logging in there
// (setTokens) or by being duplicated from one that had one.
function tabHasOwnSession() {
  return !!sessionStorage.getItem(ACCESS_KEY)
}

export function getAccessToken() {
  return sessionStorage.getItem(ACCESS_KEY) ?? localStorage.getItem(ACCESS_KEY)
}

export function getRefreshToken() {
  return sessionStorage.getItem(REFRESH_KEY) ?? localStorage.getItem(REFRESH_KEY)
}

export function setTokens(access: string, refresh: string) {
  // this tab: its own session; also become the default for future new tabs
  sessionStorage.setItem(ACCESS_KEY, access)
  sessionStorage.setItem(REFRESH_KEY, refresh)
  localStorage.setItem(ACCESS_KEY, access)
  localStorage.setItem(REFRESH_KEY, refresh)
}

function storeRefreshedTokens(access: string, refresh?: string) {
  const store = tabHasOwnSession() ? sessionStorage : localStorage
  store.setItem(ACCESS_KEY, access)
  // ROTATE_REFRESH_TOKENS is on server-side: keep the new refresh token, or
  // every session hard-expires 7 days after the original login.
  if (refresh) store.setItem(REFRESH_KEY, refresh)
}

/** Fired on window when a stored session can no longer be refreshed
 * (expired / account disabled / tenant suspended). router/index.ts handles
 * it by resetting the auth store and going to /login. */
export const SESSION_EXPIRED_EVENT = 'sa:session-expired'
/** Fired when the backend answers 403 `feature-disabled` — the platform
 * switched a module off mid-session. detail = the feature key. */
export const FEATURE_DISABLED_EVENT = 'sa:feature-disabled'

export function clearTokens() {
  sessionStorage.removeItem(ACCESS_KEY)
  sessionStorage.removeItem(REFRESH_KEY)
  localStorage.removeItem(ACCESS_KEY)
  localStorage.removeItem(REFRESH_KEY)
}

export class ApiError extends Error {
  status: number
  // DRF error bodies vary by shape: a plain array for view-level
  // ValidationError('msg'), or {field: [msg, ...]} for serializer field
  // errors — never assume one or the other, use messages() below.
  body: unknown

  constructor(status: number, body: unknown) {
    super(`API error ${status}`)
    this.status = status
    this.body = body
  }

  /** Flattens either DRF error shape into a plain list of message strings.
   * These are the raw server strings (error codes stay codes) — for
   * matching. To show them to a person, use displayMessages(). */
  messages(): string[] {
    if (Array.isArray(this.body)) return this.body.map(String)
    if (this.body && typeof this.body === 'object') {
      return Object.values(this.body as Record<string, unknown>).flatMap((v) =>
        Array.isArray(v) ? v.map(String) : [String(v)],
      )
    }
    return []
  }

  /** messages() made readable: our backend's error codes
   * ('ends-before-starts', 'face_yen-must-be-int', ...) become the screen
   * language's text; anything else (Django/DRF messages, already in the
   * screen language via Accept-Language) is passed through. */
  displayMessages(): string[] {
    return [...new Set(this.messages().map(translateErrorCode))]
  }
}

/** One error code → its translation, or the text unchanged. */
export function translateErrorCode(message: string): string {
  const { t, te } = i18n.global
  for (const key of [`apiErrors.${message}`, `scheduling.conflicts.${message}`]) {
    if (te(key)) return t(key)
  }
  // Generated per field: '<field>-must-be-int' / '<field>-must-be-non-negative'.
  if (/^[a-z_]+-must-be-int$/.test(message)) return t('apiErrors.must-be-int')
  if (/^[a-z_]+-must-be-non-negative$/.test(message)) return t('apiErrors.must-be-non-negative')
  return message
}

/** What to show for a failed request: the server's reasons (translated),
 * or the given fallback text when there are none (network failure, 500). */
export function apiErrorText(err: unknown, fallbackKey = 'common.unexpectedError'): string {
  const reasons = err instanceof ApiError ? err.displayMessages() : []
  return reasons.length ? reasons.join(' / ') : i18n.global.t(fallbackKey)
}

/** The language validation messages should come back in (see the backend's
 * LocaleMiddleware): the screen's, not the browser's. */
export function acceptLanguageHeader(): string {
  return i18n.global.locale.value === 'ja' ? 'ja' : 'zh-hans'
}

// Concurrent 401s during a burst of requests should trigger exactly one
// refresh call, not one per request — everyone awaits the same promise.
let refreshPromise: Promise<{ ok: boolean; demoReset: boolean }> | null = null

async function tryRefresh(): Promise<{ ok: boolean; demoReset: boolean }> {
  const refresh = getRefreshToken()
  if (!refresh) return { ok: false, demoReset: false }
  if (!refreshPromise) {
    refreshPromise = fetch(`${API_BASE}/token/refresh/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh }),
    })
      .then(async (res) => {
        if (!res.ok) {
          const body = await res.json().catch(() => ({}))
          const demoReset = body?.detail === 'demo-session-expired' || body?.code === 'demo_session_expired'
          return { ok: false, demoReset }
        }
        const data = await res.json()
        storeRefreshedTokens(data.access, data.refresh)
        return { ok: true, demoReset: false }
      })
      .catch(() => ({ ok: false, demoReset: false }))
      .finally(() => {
        refreshPromise = null
      })
  }
  return refreshPromise
}

async function request<T>(path: string, options: RequestInit = {}, allowRetry = true): Promise<T> {
  const token = getAccessToken()
  const headers: Record<string, string> = {
    ...(options.body ? { 'Content-Type': 'application/json' } : {}),
    'Accept-Language': acceptLanguageHeader(),
    ...(options.headers as Record<string, string>),
  }
  if (token) headers.Authorization = `Bearer ${token}`

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers })

  if (res.status === 401 && allowRetry) {
    const errBody = await res.clone().json().catch(() => ({})) as { detail?: unknown; code?: unknown }
    const initialDemoReset = errBody?.detail === 'demo-session-expired' || errBody?.code === 'demo_session_expired'
    const hadSession = !!getRefreshToken()
    const refreshed = await tryRefresh()
    if (refreshed.ok) return request<T>(path, options, false)
    clearTokens()
    if (hadSession) {
      window.dispatchEvent(new CustomEvent(SESSION_EXPIRED_EVENT, {
        detail: { demoReset: initialDemoReset || refreshed.demoReset },
      }))
    }
  }

  if (!res.ok) {
    const body: unknown = await res.json().catch(() => ({}))
    if (res.status === 403 && (body as { detail?: unknown })?.detail === 'feature-disabled') {
      window.dispatchEvent(
        new CustomEvent(FEATURE_DISABLED_EVENT, { detail: (body as { feature?: string }).feature ?? '' }),
      )
    }
    throw new ApiError(res.status, body)
  }
  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

export const http = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
    request<T>(path, { method: 'POST', body: body !== undefined ? JSON.stringify(body) : undefined, headers }),
  patch: <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
    request<T>(path, { method: 'PATCH', body: body !== undefined ? JSON.stringify(body) : undefined, headers }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
}
