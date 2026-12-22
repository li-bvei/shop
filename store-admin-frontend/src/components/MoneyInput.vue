<script setup lang="ts">
import NumberInput from '@/components/NumberInput.vue'

/**
 * A yen amount field: binds a `number | null`, but shows the value
 * thousand-separated (¥1,234,567) so long amounts stay readable while
 * typing. The grouped form is shown when the field is not focused; while
 * focused it shows the plain digits so caret/selection behave normally.
 * Full-width digits and pasted "12,000.00" are read correctly (NumberInput).
 */
// `undefined` is accepted (a Record<string, number | null> index can be
// undefined under noUncheckedIndexedAccess) and treated the same as null.
const model = defineModel<number | null | undefined>({ required: true })
// `disabled` must default to `undefined`, not Vue's automatic false-casting
// for absent Boolean props (see el-input's own `disabled: { default: void 0
// }`) — otherwise el-input always sees a concrete `false` and never falls
// back to an ancestor <el-form :disabled="...">.
withDefaults(defineProps<{ disabled?: boolean; placeholder?: string }>(), { disabled: undefined })
</script>

<template>
  <NumberInput v-model="model" prefix="¥" :disabled="disabled" :placeholder="placeholder" />
</template>
