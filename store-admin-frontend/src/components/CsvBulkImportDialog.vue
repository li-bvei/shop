<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { Download, Upload } from '@element-plus/icons-vue'
import { apiErrorText } from '@/api/http'
import {
  bulkImportProducts,
  bulkImportSuppliers,
  type BulkImportPreview,
} from '@/api/v2'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  modelValue: boolean
  kind: 'suppliers' | 'products'
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  imported: []
}>()

const { t } = useI18n()
const auth = useAuthStore()
const showTax = computed(() => auth.hasFeature('tax'))

const SUPPLIER_COLUMNS = [
  'name', 'category', 'invoice_number', 'default_tax_rate', 'contact', 'phone',
  'bank_name', 'branch_name', 'account_type', 'account_number', 'account_holder_furigana', 'note',
]
const SUPPLIER_COLUMNS_NO_TAX = [
  'name', 'category', 'contact', 'phone',
  'bank_name', 'branch_name', 'account_type', 'account_number', 'account_holder_furigana', 'note',
]
const PRODUCT_COLUMNS = ['name', 'jan_code', 'category', 'unit', 'selling_price', 'cost_price', 'low_stock_threshold', 'note']

const csvText = ref('')
const parsedRows = ref<Record<string, string>[]>([])
const preview = ref<BulkImportPreview | null>(null)
const busy = ref(false)

function parseCsvText(raw: string): Record<string, string>[] {
  const lines = raw.replace(/^\uFEFF/, '').split(/\r?\n/).filter((l) => l.trim().length > 0)
  if (lines.length < 2) return []
  const splitLine = (line: string) => {
    const out: string[] = []
    let cur = ''
    let inQuotes = false
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i]!
      if (inQuotes) {
        if (ch === '"' && line[i + 1] === '"') { cur += '"'; i += 1 }
        else if (ch === '"') inQuotes = false
        else cur += ch
      } else if (ch === '"') {
        inQuotes = true
      } else if (ch === ',') {
        out.push(cur.trim())
        cur = ''
      } else {
        cur += ch
      }
    }
    out.push(cur.trim())
    return out
  }
  const headers = splitLine(lines[0]!)
  return lines.slice(1).map((line) => {
    const vals = splitLine(line)
    const obj: Record<string, string> = {}
    headers.forEach((h, i) => { obj[h] = vals[i] ?? '' })
    return obj
  })
}

function downloadTemplate() {
  const cols = props.kind === 'suppliers'
    ? (showTax.value ? SUPPLIER_COLUMNS : SUPPLIER_COLUMNS_NO_TAX)
    : PRODUCT_COLUMNS
  const sample = props.kind === 'suppliers'
    ? (showTax.value
      ? ['築地青果', '青果', 'T1234567890123', '', '田中', '03-1234-5678', 'みずほ銀行', '渋谷支店', '普通', '1234567', 'ツキジセイカ', '']
      : ['築地青果', '青果', '田中', '03-1234-5678', 'みずほ銀行', '渋谷支店', '普通', '1234567', 'ツキジセイカ', ''])
    : ['生ビール', '4901234567890', 'ドリンク', '杯', '650', '190', '20', '']
  const content = `\uFEFF${cols.join(',')}\r\n${sample.join(',')}\r\n`
  const blob = new Blob([content], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${props.kind}_template.csv`
  a.click()
  URL.revokeObjectURL(url)
}

function onFileChange(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    csvText.value = String(reader.result || '')
    preview.value = null
  }
  reader.readAsText(file, 'utf-8')
}

async function handlePreview() {
  const rows = parseCsvText(csvText.value)
  if (!rows.length) {
    ElMessage.warning(t('bulkImport.emptyCsv'))
    return
  }
  parsedRows.value = rows
  busy.value = true
  try {
    const res = props.kind === 'suppliers'
      ? await bulkImportSuppliers(rows, false)
      : await bulkImportProducts(rows, false)
    if ('readyCount' in res) preview.value = res
  } catch (err) {
    ElMessage.error(apiErrorText(err))
  } finally {
    busy.value = false
  }
}

async function handleCommit() {
  if (!parsedRows.value.length) return
  busy.value = true
  try {
    const res = props.kind === 'suppliers'
      ? await bulkImportSuppliers(parsedRows.value, true)
      : await bulkImportProducts(parsedRows.value, true)
    if ('importedCount' in res) {
      ElMessage.success(t('bulkImport.importedSuccess', { n: res.importedCount }))
      csvText.value = ''
      preview.value = null
      emit('imported')
      emit('update:modelValue', false)
    }
  } catch (err) {
    ElMessage.error(apiErrorText(err))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="t(kind === 'suppliers' ? 'bulkImport.titleSuppliers' : 'bulkImport.titleProducts')"
    width="560px"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="import-top">
      <el-button size="small" :icon="Download" @click="downloadTemplate">
        {{ t('bulkImport.downloadTemplate') }}
      </el-button>
      <label class="file-btn">
        <el-icon><Upload /></el-icon>
        <span>{{ t('bulkImport.pickFile') }}</span>
        <input type="file" accept=".csv,text/csv" style="display: none" @change="onFileChange">
      </label>
    </div>

    <el-input
      v-model="csvText"
      type="textarea"
      :rows="6"
      :placeholder="t('bulkImport.pastePlaceholder')"
      @input="preview = null"
    />

    <div v-if="preview" class="preview-box">
      <div>{{ t('bulkImport.previewSummary', { ready: preview.readyCount, skipped: preview.skippedDuplicates, errors: preview.errors.length }) }}</div>
      <ul v-if="preview.errors.length" class="err-list">
        <li v-for="e in preview.errors.slice(0, 8)" :key="`${e.row}-${e.error}`">
          Row {{ e.row }}: {{ e.error }}
        </li>
      </ul>
    </div>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">{{ t('common.cancel') }}</el-button>
      <el-button :loading="busy" @click="handlePreview">{{ t('bulkImport.previewBtn') }}</el-button>
      <el-button
        type="primary"
        :loading="busy"
        :disabled="!preview || preview.readyCount === 0 || preview.errors.length > 0"
        @click="handleCommit"
      >
        {{ t('bulkImport.importBtn') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.import-top {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.file-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  cursor: pointer;
}

.preview-box {
  margin-top: 12px;
  padding: 10px 12px;
  background: var(--bg);
  border-radius: var(--radius-sm);
  font-size: 13px;
}

.err-list {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--el-color-danger);
  font-size: 12px;
}
</style>
