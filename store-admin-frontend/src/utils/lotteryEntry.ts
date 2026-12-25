/** Pure helpers behind the /lottery page (no Vue, no app imports, so the node
 * tests can load this file directly). */

export interface PersonLike {
  id: string
  name: string
  phone: string
  phoneLastFour: string
  lastUsed: string | null
  birthday?: string | null
  contact?: string
  mobileModel?: string
}

export interface PersonGroup<T extends PersonLike = PersonLike> {
  key: string
  name: string
  birthday: string
  entries: T[]
}

/** YYYY-MM-DD arithmetic on the calendar date itself, no timezone involved. */
export function addDays(iso: string, delta: number): string {
  const d = new Date(`${iso}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + delta)
  return d.toISOString().slice(0, 10)
}

/** 0 = Sunday. */
export function weekdayOf(iso: string): number {
  return new Date(`${iso}T00:00:00Z`).getUTCDay()
}

/** The Monday-to-Sunday week `iso` falls in. */
export function weekOf(iso: string): string[] {
  const monday = addDays(iso, -((weekdayOf(iso) + 6) % 7))
  return Array.from({ length: 7 }, (_, i) => addDays(monday, i))
}

export function monthRange(iso: string): [string, string] {
  const first = `${iso.slice(0, 7)}-01`
  const nextFirst = `${addDays(first, 31).slice(0, 7)}-01`
  return [first, addDays(nextFirst, -1)]
}

/** The imported sheet wrote the birthday into the name cell
 * ("見本太郎 MIHON TARO 1970/01/02"); split it off for display and grouping. */
export function splitPersonName(raw: string): { name: string; birthday: string } {
  const text = raw.replace(/[\s\u3000]+/g, ' ').trim()
  const match = /^(.+?) ?(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?$/.exec(text)
  if (!match) return { name: text, birthday: '' }
  return { name: match[1]!, birthday: `${match[2]}-${match[3]!.padStart(2, '0')}-${match[4]!.padStart(2, '0')}` }
}

/** Free-text times ("3点", "11点半～11点59") → minutes for sorting. Shops open
 * around 10, so 1–8 means the afternoon. Unreadable text sorts last. */
export function drawTimeMinutes(text: string): number {
  const match = /(\d{1,2})\s*[点點時时:：]\s*(半|\d{1,2})?/.exec(text.normalize('NFKC'))
  if (!match) return 24 * 60
  const hour = Number(match[1])
  const minute = match[2] === '半' ? 30 : Number(match[2] ?? 0)
  return (hour < 9 ? hour + 12 : hour) * 60 + minute
}

/** Half-hour choices, spelled the way the existing records are. */
export const TIME_SLOTS: string[] = [10, 11, 12, 1, 2, 3, 4, 5, 6, 7].flatMap((h) => [`${h}点`, `${h}点半`])

function byLastUsed(a: { lastUsed: string | null }, b: { lastUsed: string | null }) {
  return (b.lastUsed ?? '').localeCompare(a.lastUsed ?? '')
}

/** One person holds many phones, each stored as its own row. Gather them
 * under the name, most recently used first. */
export function groupPeople<T extends PersonLike>(people: T[]): PersonGroup<T>[] {
  const groups = new Map<string, PersonGroup<T>>()
  for (const person of [...people].sort(byLastUsed)) {
    const split = splitPersonName(person.name)
    const birthday = split.birthday || person.birthday || ''
    const key = `${split.name.toLowerCase()}|${birthday}`
    const group = groups.get(key)
    if (group) group.entries.push(person)
    else groups.set(key, { key, name: split.name, birthday, entries: [person] })
  }
  return [...groups.values()]
}

function fold(text: string | undefined) {
  return (text ?? '').normalize('NFKC').toLowerCase()
}

/** A name match keeps every phone of that person; a phone / device / contact
 * match narrows the group to the phones that matched. */
export function searchGroups<T extends PersonLike>(groups: PersonGroup<T>[], keyword: string): PersonGroup<T>[] {
  const needle = fold(keyword).trim()
  if (!needle) return groups
  const digits = needle.replace(/[\s-]/g, '')
  return groups.flatMap((group) => {
    if (fold(group.name).includes(needle)) return [group]
    const entries = group.entries.filter((p) =>
      fold(p.name).includes(needle)
      || fold(p.phone).replace(/[\s-]/g, '').includes(digits)
      || fold(p.mobileModel).includes(needle)
      || fold(p.contact).includes(needle))
    return entries.length ? [{ ...group, entries }] : []
  })
}
