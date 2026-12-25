<script setup lang="ts">
/** A big button that opens the phone's own date picker. */
defineProps<{ modelValue: string; label: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

function onInput(event: Event) {
  const value = (event.target as HTMLInputElement).value
  if (value) emit('update:modelValue', value)
}
// Phones open the picker on tap; desktop browsers only from the small icon.
function openPicker(event: MouseEvent) {
  try { (event.currentTarget as HTMLInputElement).showPicker?.() } catch { /* already open, or not supported */ }
}
</script>

<template>
  <span class="lt-date">
    <slot />
    <input type="date" :value="modelValue" :aria-label="label" @input="onInput" @click="openPicker">
  </span>
</template>
