/** Days a birthday can fall on in a month (1–12). February allows the 29th:
 * a birthday has no year, so 2/29 is a real one. */
export function birthdayDaysInMonth(month: number | string | ''): number {
  const m = Number(month)
  if (!m) return 31
  if (m === 2) return 29
  return [4, 6, 9, 11].includes(m) ? 30 : 31
}
