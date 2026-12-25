<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { Download } from '@element-plus/icons-vue'
import type { DownloadFormat } from '@/utils/lotteryDownload'

/** One tap downloads what the screen shows; there is nothing more to choose. */
defineProps<{ busy: DownloadFormat | '' }>()
const emit = defineEmits<{ download: [format: DownloadFormat] }>()
const { t } = useI18n()
</script>

<template>
  <div class="lt-options">
    <button type="button" class="lt-btn" :disabled="!!busy" @click="emit('download', 'excel')"><el-icon :size="22"><Download /></el-icon>{{ t(busy === 'excel' ? 'lottery.downloading' : 'lottery.downloadExcel') }}</button>
    <button type="button" class="lt-btn" :disabled="!!busy" @click="emit('download', 'pdf')"><el-icon :size="22"><Download /></el-icon>{{ t(busy === 'pdf' ? 'lottery.downloading' : 'lottery.downloadPdf') }}</button>
  </div>
</template>
