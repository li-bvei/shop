<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Close } from '@element-plus/icons-vue'

/** Full-screen form page. Its height follows the visual viewport, so the
 * save button stays above the on-screen keyboard (iOS does not shrink fixed
 * elements for it). */
const props = defineProps<{ modelValue: boolean; title: string; closeLabel: string }>()
const emit = defineEmits<{ close: [] }>()

const panel = ref<HTMLElement>()
const frame = ref<Record<string, string>>({})

function followViewport() {
  const viewport = window.visualViewport
  if (viewport) frame.value = { height: `${viewport.height}px`, transform: `translateY(${viewport.offsetTop}px)` }
}
onMounted(() => {
  followViewport()
  window.visualViewport?.addEventListener('resize', followViewport)
  window.visualViewport?.addEventListener('scroll', followViewport)
})

let previousOverflow: string | null = null
function unlock() {
  if (previousOverflow === null) return
  document.body.style.overflow = previousOverflow
  previousOverflow = null
}
watch(() => props.modelValue, async (open) => {
  if (!open) return unlock()
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  await nextTick()
  panel.value?.focus()
}, { immediate: true })

onBeforeUnmount(() => {
  unlock()
  window.visualViewport?.removeEventListener('resize', followViewport)
  window.visualViewport?.removeEventListener('scroll', followViewport)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="lt-full">
      <div v-if="modelValue" class="lt lt-full" :style="frame" @keydown.esc="emit('close')">
        <section ref="panel" class="lt-full-panel" role="dialog" aria-modal="true" :aria-label="title" tabindex="-1">
          <header class="lt-full-head">
            <h2>{{ title }}</h2>
            <button type="button" class="lt-text-btn" @click="emit('close')"><el-icon :size="24"><Close /></el-icon>{{ closeLabel }}</button>
          </header>
          <div class="lt-full-body"><slot /></div>
          <footer class="lt-full-foot"><slot name="footer" /></footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>
