import type { StaffMember } from '@/api/staff'

/**
 * Staff who have left (status 'inactive') are still named on the records
 * they made. Lists used to load active staff only, so those records showed a
 * bare numeric id instead of the person's name.
 */
export function staffDisplayName(
  staff: StaffMember[], id: string, retiredLabel: string,
): string {
  const person = staff.find((s) => s.id === id)
  if (!person) return id
  return person.status === 'inactive' ? `${person.name}（${retiredLabel}）` : person.name
}

/**
 * 担当者 choices: active hall staff, plus whoever is already on this report
 * if they have since left — otherwise the select showed their raw id.
 */
export function personInChargeChoices(staff: StaffMember[], selectedId: string): StaffMember[] {
  const choices = staff.filter((s) => s.workArea === 'hall' && s.status !== 'inactive')
  const selected = selectedId ? staff.find((s) => s.id === selectedId) : undefined
  if (selected && !choices.includes(selected)) choices.push(selected)
  return choices
}
