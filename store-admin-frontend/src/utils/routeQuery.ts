import type { RouteLocationNormalizedLoaded } from 'vue-router'

export const MONTH_PATTERN = /^\d{4}-(0[1-9]|1[0-2])$/

/** A value from the page's address, or '' when it is missing or isn't what
 * the page expects — an address can be typed by hand. */
export function queryText(route: Pick<RouteLocationNormalizedLoaded, 'query'>, name: string, pattern = /./) {
  const value = route.query[name]
  return typeof value === 'string' && pattern.test(value) ? value : ''
}
