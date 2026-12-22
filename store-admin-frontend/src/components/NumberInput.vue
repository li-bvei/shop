<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { parseNumericText, sanitizeNumericText } from '@/utils/numericInput'

/**
 * The one number field for desktop forms (counts, days, points, yen). Binds
 * `number | null` — an emptied field is null, never '' or 0 — and accepts
 * what a Japanese keyboard actually produces: full-width digits, grouping
 * commas, a pasted "12,000.00". By default only non-negative whole numbers
 * can be entered; `decimal` / `negative` widen that.
 *
 * While focused it shows exactly what is being typed (cleaned); otherwise the
 * value with thousands grouping. Text is right-aligned like every amount.
 */
// `undefined` is accepted (a Record<string, number | null> index can be
// undefined under noUncheckedIndexedAccess) and treated the same as null.
const model = defineModel<number | null | undefined>({ required: true })
// `disabled` must default to `undefined` so el-input falls back to an
// ancestor <el-form :disabled>, see MoneyInput's note.
const props = withDefaults(defineProps<{
  decimal?: boolean
  negative?: boolean
  prefix?: string
  suffix?: string
  disabled?: boolean
  placeholder?: string
}>(), { disabled: undefined })

/** Text being typed while focused; null when not editing. */
const editing = ref<string | null>(null)

function plain(value: number | null | undefined): string {
  return value == null || Number.isNaN(value) ? '' : String(value)
}

const display = computed<string>({
  get() {
    if (editing.value !== null) return editing.value
    if (model.value == null || Number.isNaN(model.value)) return ''
    return model.value.toLocaleString('ja-JP', { maximumFractionDigits: 20 })
  },
  set(raw: string) {
    const cleaned = sanitizeNumericText(raw, { decimal: props.decimal, negative: props.negative })
    editing.value = cleaned
    model.value = parseNumericText(cleaned)
  },
})

// A value replaced from outside while the field has focus (form reset, a
// computed default) must show up instead of the stale typed text.
watch(model, (value) => {
  if (editing.value !== null && parseNumericText(editing.value) !== (value ?? null)) editing.value = plain(value)
})

function onFocus() { editing.value = plain(model.value) }
function onBlur() { editing.value = null }
</script>

<template>
  <el-input
    v-model="display"
    class="number-input"
    :inputmode="decimal ? 'decimal' : 'numeric'"
    autocomplete="off"
    :disabled="disabled"
    :placeholder="placeholder"
    @focus="onFocus"
    @blur="onBlur"
  >
    <template v-if="prefix" #prefix>{{ prefix }}</template>
    <template v-if="suffix" #suffix>{{ suffix }}</template>
  </el-input>
</template>

<style scoped>
.number-input :deep(.el-input__inner) { text-align: right; font-variant-numeric: tabular-nums; }
</style>
