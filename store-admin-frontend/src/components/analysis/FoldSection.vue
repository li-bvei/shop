<script setup lang="ts">
import { ArrowDown } from '@element-plus/icons-vue'

/** A detail block that stays closed until someone wants it. The content is
 * only created once opened — a 90-row table costs nothing while folded. */
defineProps<{ title: string; hint?: string }>()
const open = defineModel<boolean>({ default: false })
</script>

<template>
  <section class="fold">
    <button type="button" class="fold-head" :aria-expanded="open" @click="open = !open">
      <span class="fold-title">{{ title }}</span>
      <span v-if="hint" class="fold-hint">{{ hint }}</span>
      <el-icon class="fold-arrow" :class="{ open }"><ArrowDown /></el-icon>
    </button>
    <div v-if="open" class="fold-body"><slot /></div>
  </section>
</template>

<style scoped>
.fold + .fold {
  border-top: 1px solid var(--border);
}

.fold-head {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 52px;
  padding: 0 22px;
  border: none;
  background: transparent;
  color: var(--text-primary);
  text-align: left;
  cursor: pointer;
}

.fold-head:hover {
  background: var(--surface-alt);
}

.fold-title {
  font-size: 14px;
  font-weight: 700;
}

.fold-hint {
  margin-left: auto;
  font-size: 12.5px;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.fold-hint + .fold-arrow {
  margin-left: 0;
}

.fold-arrow {
  margin-left: auto;
  color: var(--text-tertiary);
  transition: transform 0.16s ease;
}

.fold-arrow.open {
  transform: rotate(180deg);
}

.fold-body {
  padding: 2px 22px 18px;
}

@media (max-width: 640px) {
  .fold-head {
    padding: 0 16px;
  }

  .fold-body {
    padding: 2px 16px 16px;
  }
}
</style>
