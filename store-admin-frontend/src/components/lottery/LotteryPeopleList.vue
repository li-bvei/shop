<script setup lang="ts" generic="T extends PersonLike">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowDown, ArrowRight, ArrowUp, Check, Plus, Search } from '@element-plus/icons-vue'
import { useLotteryPhones } from '@/composables/useLotteryPhones'
import { groupPeople, searchGroups, splitPersonName, type PersonGroup, type PersonLike } from '@/utils/lotteryEntry'

/**
 * The name list. With `selected` it is a multi-select (tap a phone to tick
 * it); without, tapping a name opens that person.
 */
const props = defineProps<{
  people: T[]
  selected?: string[]
  /** Shown next to a phone that already has a record. */
  notes?: Record<string, string>
  /** Phones that cannot be ticked again. */
  locked?: string[]
  /** Only these people: no button to add one. */
  fixed?: boolean
}>()
const emit = defineEmits<{ toggle: [id: string]; open: [group: PersonGroup<T>]; add: [name: string] }>()

const { t } = useI18n()
const { describePhone } = useLotteryPhones()

const RECENT_COUNT = 6
const PAGE = 30
const keyword = ref('')
const limit = ref(PAGE)
const expanded = ref<string | null>(null)
watch(keyword, () => { limit.value = PAGE; expanded.value = null })

const picking = computed(() => props.selected !== undefined)
const groups = computed(() => groupPeople(props.people))
const found = computed(() => searchGroups(groups.value, keyword.value))
const visible = computed(() => found.value.slice(0, limit.value))
const recent = computed(() => {
  if (!picking.value || keyword.value.trim()) return []
  return props.people
    .filter((person) => person.lastUsed)
    .sort((a, b) => b.lastUsed!.localeCompare(a.lastUsed!))
    .slice(0, RECENT_COUNT)
})

const isSelected = (id: string) => props.selected?.includes(id) ?? false
const isLocked = (id: string) => props.locked?.includes(id) ?? false
// A search that leaves one name needs no extra tap to see its phones.
const isExpanded = (group: PersonGroup<T>) => expanded.value === group.key || (!!keyword.value.trim() && found.value.length === 1)
const selectedIn = (group: PersonGroup<T>) => group.entries.filter((person) => isSelected(person.id)).length

function tapGroup(group: PersonGroup<T>) {
  if (picking.value) expanded.value = expanded.value === group.key ? null : group.key
  else emit('open', group)
}
</script>

<template>
  <div class="lt-people">
    <label class="lt-search">
      <el-icon :size="24"><Search /></el-icon>
      <input v-model="keyword" type="search" enterkeyhint="search" autocomplete="off" :placeholder="t('lottery.findPerson')" :aria-label="t('lottery.findPerson')">
    </label>

    <template v-if="recent.length">
      <h3 class="lt-label">{{ t('lottery.recentPeople') }}</h3>
      <div class="lt-rows">
        <button
          v-for="person in recent" :key="person.id" type="button" class="lt-row" role="checkbox"
          :aria-checked="isSelected(person.id)" :disabled="isLocked(person.id)" @click="emit('toggle', person.id)"
        >
          <span class="lt-tick"><el-icon v-if="isSelected(person.id)" :size="22"><Check /></el-icon></span>
          <span class="lt-row-main"><strong>{{ splitPersonName(person.name).name }}</strong><span>{{ describePhone(person) }}</span><em v-if="notes?.[person.id]">{{ notes[person.id] }}</em></span>
        </button>
      </div>
    </template>

    <template v-if="visible.length">
      <h3 class="lt-label">{{ keyword.trim() ? t('lottery.found', { count: found.length }) : t('lottery.everyone') }}</h3>
      <div class="lt-rows">
        <template v-for="group in visible" :key="group.key">
          <template v-if="picking && group.entries.length === 1">
            <button
              v-for="person in group.entries" :key="person.id" type="button" class="lt-row" role="checkbox"
              :aria-checked="isSelected(person.id)" :disabled="isLocked(person.id)" @click="emit('toggle', person.id)"
            >
              <span class="lt-tick"><el-icon v-if="isSelected(person.id)" :size="22"><Check /></el-icon></span>
              <span class="lt-row-main"><strong>{{ group.name }}</strong><span>{{ describePhone(person) }}</span><em v-if="notes?.[person.id]">{{ notes[person.id] }}</em></span>
            </button>
          </template>
          <template v-else>
            <button type="button" class="lt-row" :aria-expanded="picking ? isExpanded(group) : undefined" @click="tapGroup(group)">
              <span class="lt-row-main">
                <strong>{{ group.name }}</strong>
                <span>{{ group.entries.length > 1 ? t('lottery.phoneTotal', { count: group.entries.length }) : describePhone(group.entries[0]!) }}</span>
                <em v-if="selectedIn(group)">{{ t('lottery.pickedCount', { count: selectedIn(group) }) }}</em>
              </span>
              <el-icon :size="22"><component :is="!picking ? ArrowRight : isExpanded(group) ? ArrowUp : ArrowDown" /></el-icon>
            </button>
            <template v-if="picking && isExpanded(group)">
              <button
                v-for="person in group.entries" :key="person.id" type="button" class="lt-row is-sub" role="checkbox"
                :aria-checked="isSelected(person.id)" :disabled="isLocked(person.id)" @click="emit('toggle', person.id)"
              >
                <span class="lt-tick"><el-icon v-if="isSelected(person.id)" :size="22"><Check /></el-icon></span>
                <span class="lt-row-main"><strong>{{ describePhone(person) }}</strong><em v-if="notes?.[person.id]">{{ notes[person.id] }}</em></span>
              </button>
            </template>
          </template>
        </template>
      </div>
    </template>
    <p v-else class="lt-empty">{{ t(keyword.trim() ? 'lottery.notFound' : 'lottery.noPeople') }}</p>

    <button v-if="found.length > limit" type="button" class="lt-btn is-wide" @click="limit += PAGE">{{ t('lottery.showMore') }}</button>
    <button v-if="!fixed" type="button" class="lt-btn is-wide" @click="emit('add', found.length ? '' : keyword.trim())">
      <el-icon :size="22"><Plus /></el-icon>{{ found.length || !keyword.trim() ? t('lottery.addPerson') : t('lottery.addNamed', { name: keyword.trim() }) }}
    </button>
  </div>
</template>
