<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { CircleCheck, Shop } from '@element-plus/icons-vue'
import { ApiError } from '@/api/http'
import {
  submitStoreRegistration,
  type BusinessType,
  type StoreRegistrationResult,
} from '@/api/registration'
import LangSwitch from '@/components/LangSwitch.vue'

const { t, locale } = useI18n()
const router = useRouter()

const formRef = ref<FormInstance>()
const submitting = ref(false)
const submitted = ref<StoreRegistrationResult | null>(null)

const ALL_MODULES = ['purchasing', 'suppliers', 'billing', 'products', 'inventory', 'scheduling', 'wages', 'promotions'] as const

const MODULE_PRESETS: Record<'bookkeeping' | 'restaurant' | 'retail', Record<string, boolean>> = {
  bookkeeping: { purchasing: true, suppliers: true, billing: true, products: false, inventory: false, scheduling: false, wages: false, promotions: false },
  restaurant: { purchasing: true, suppliers: true, billing: true, products: false, inventory: false, scheduling: true, wages: true, promotions: true },
  retail: { purchasing: true, suppliers: true, billing: true, products: true, inventory: true, scheduling: true, wages: false, promotions: true },
}

const form = reactive({
  storeName: '',
  storeNameAlt: '',
  branchName: '',
  businessType: 'restaurant' as BusinessType,
  contactName: '',
  contactPhone: '',
  contactEmail: '',
  requestedAccount: '',
  password: '',
  confirmPassword: '',
  note: '',
  requestedFeatures: { ...MODULE_PRESETS.restaurant } as Record<string, boolean>,
})

function applyModulePreset(key: 'bookkeeping' | 'restaurant' | 'retail') {
  Object.assign(form.requestedFeatures, MODULE_PRESETS[key])
}

const businessTypeOptions = computed(() => [
  { value: 'restaurant' as BusinessType, label: t('register.businessTypes.restaurant') },
  { value: 'retail' as BusinessType, label: t('register.businessTypes.retail') },
  { value: 'service' as BusinessType, label: t('register.businessTypes.service') },
  { value: 'other' as BusinessType, label: t('register.businessTypes.other') },
])

const rules = computed<FormRules>(() => ({
  storeName: [{ required: true, message: t('register.validateStoreName'), trigger: 'blur' }],
  contactName: [{ required: true, message: t('register.validateContactName'), trigger: 'blur' }],
  requestedAccount: [
    { required: true, message: t('register.validateAccount'), trigger: 'blur' },
    {
      pattern: /^[A-Za-z0-9_.@+-]{3,150}$/,
      message: t('register.validateAccountFormat'),
      trigger: 'blur',
    },
  ],
  password: [
    { required: true, message: t('register.validatePassword'), trigger: 'blur' },
    { min: 10, message: t('register.validatePasswordMin'), trigger: 'blur' },
  ],
  confirmPassword: [
    { required: true, message: t('register.validateConfirmPassword'), trigger: 'blur' },
    {
      validator: (_rule, value, callback) => {
        if (value !== form.password) callback(new Error(t('register.passwordMismatch')))
        else callback()
      },
      trigger: 'blur',
    },
  ],
}))

async function handleSubmit() {
  if (!formRef.value) return
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    if (!form.contactPhone.trim() && !form.contactEmail.trim()) {
      ElMessage.warning(t('register.validateContactRequired'))
      return
    }
    submitting.value = true
    try {
      const isJa = locale.value === 'ja'
      const primary = form.storeName.trim()
      const secondary = form.storeNameAlt.trim()
      const branch = form.branchName.trim()
      submitted.value = await submitStoreRegistration({
        storeNameJa: isJa ? primary : secondary || primary,
        storeNameZh: isJa ? secondary || primary : primary,
        branchNameJa: branch,
        branchNameZh: branch,
        businessType: form.businessType,
        contactName: form.contactName.trim(),
        contactPhone: form.contactPhone.trim(),
        contactEmail: form.contactEmail.trim(),
        requestedAccount: form.requestedAccount.trim(),
        password: form.password,
        requestedFeatures: { ...form.requestedFeatures },
        locale: isJa ? 'ja' : 'zh',
        note: form.note.trim(),
      })
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        ElMessage.error(t('register.tooManyRequests'))
      } else if (err instanceof ApiError) {
        ElMessage.error(err.displayMessages().join(' / ') || t('register.submitFailed'))
      } else {
        ElMessage.error(t('login.networkError'))
      }
    } finally {
      submitting.value = false
    }
  })
}
</script>

<template>
  <div class="register-page">
    <LangSwitch class="register-lang" :persist="false" />
    <div class="register-card">
      <template v-if="submitted">
        <div class="success-icon">
          <el-icon :size="40" color="var(--el-color-success)"><CircleCheck /></el-icon>
        </div>
        <h1>{{ t('register.successTitle') }}</h1>
        <p class="subtitle">{{ t('register.successDesc') }}</p>
        <div class="summary-box">
          <div class="summary-row">
            <span>{{ t('register.storeName') }}</span>
            <strong>{{ locale === 'ja' ? submitted.storeNameJa : submitted.storeNameZh }}</strong>
          </div>
          <div class="summary-row">
            <span>{{ t('register.requestedAccount') }}</span>
            <strong>{{ submitted.requestedAccount }}</strong>
          </div>
        </div>
        <p class="hint-text">{{ t('register.successLoginHint') }}</p>
        <el-button type="primary" class="btn-primary" @click="router.push({ name: 'login' })">
          {{ t('register.backToLogin') }}
        </el-button>
      </template>

      <template v-else>
        <div class="register-mark">
          <el-icon :size="26" color="#fff"><Shop /></el-icon>
        </div>
        <h1>{{ t('register.title') }}</h1>
        <p class="subtitle">{{ t('register.subtitle') }}</p>

        <el-form
          ref="formRef"
          :model="form"
          :rules="rules"
          label-position="top"
          @submit.prevent="handleSubmit"
        >
          <el-form-item :label="t('register.storeName')" prop="storeName">
            <el-input v-model="form.storeName" :placeholder="t('register.storeNamePlaceholder')" />
          </el-form-item>

          <el-form-item :label="t('register.storeNameAlt')">
            <el-input v-model="form.storeNameAlt" :placeholder="t('register.storeNameAltPlaceholder')" />
          </el-form-item>

          <div class="form-row-2">
            <el-form-item :label="t('register.businessType')">
              <el-select v-model="form.businessType" style="width: 100%">
                <el-option
                  v-for="opt in businessTypeOptions"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                />
              </el-select>
            </el-form-item>
            <el-form-item :label="t('register.firstBranch')">
              <el-input v-model="form.branchName" :placeholder="t('register.firstBranchPlaceholder')" />
            </el-form-item>
          </div>

          <el-form-item :label="t('register.contactName')" prop="contactName">
            <el-input v-model="form.contactName" :placeholder="t('register.contactNamePlaceholder')" />
          </el-form-item>

          <div class="form-row-2">
            <el-form-item :label="t('register.contactPhone')">
              <el-input v-model="form.contactPhone" :placeholder="t('register.contactPhonePlaceholder')" />
            </el-form-item>
            <el-form-item :label="t('register.contactEmail')">
              <el-input v-model="form.contactEmail" type="email" :placeholder="t('register.contactEmailPlaceholder')" />
            </el-form-item>
          </div>
          <p class="field-hint">{{ t('register.contactHint') }}</p>

          <el-divider />

          <el-form-item :label="t('register.requestedAccount')" prop="requestedAccount">
            <el-input
              v-model="form.requestedAccount"
              autocomplete="username"
              :placeholder="t('register.requestedAccountPlaceholder')"
            />
          </el-form-item>

          <div class="form-row-2">
            <el-form-item :label="t('register.password')" prop="password">
              <el-input
                v-model="form.password"
                type="password"
                show-password
                autocomplete="new-password"
                :placeholder="t('register.passwordPlaceholder')"
              />
            </el-form-item>
            <el-form-item :label="t('register.confirmPassword')" prop="confirmPassword">
              <el-input
                v-model="form.confirmPassword"
                type="password"
                show-password
                autocomplete="new-password"
                :placeholder="t('register.confirmPasswordPlaceholder')"
              />
            </el-form-item>
          </div>

          <el-form-item :label="t('register.modulesLabel')">
            <div class="preset-bar">
              <el-button size="small" plain @click="applyModulePreset('bookkeeping')">
                {{ t('register.presets.bookkeeping') }}
              </el-button>
              <el-button size="small" plain @click="applyModulePreset('restaurant')">
                {{ t('register.presets.restaurant') }}
              </el-button>
              <el-button size="small" plain @click="applyModulePreset('retail')">
                {{ t('register.presets.retail') }}
              </el-button>
            </div>
            <div class="module-check-grid">
              <el-checkbox
                v-for="mod in ALL_MODULES"
                :key="mod"
                v-model="form.requestedFeatures[mod]"
              >
                {{ t(`featureUnavailable.modules.${mod}`) }}
              </el-checkbox>
            </div>
          </el-form-item>

          <el-form-item :label="t('register.note')">
            <el-input
              v-model="form.note"
              type="textarea"
              :rows="2"
              maxlength="1000"
              :placeholder="t('register.notePlaceholder')"
            />
          </el-form-item>

          <el-button type="primary" class="btn-primary" :loading="submitting" native-type="submit">
            {{ t('register.submit') }}
          </el-button>
        </el-form>

        <div class="login-footer">
          <span>{{ t('register.hasAccount') }}</span>
          <el-button link type="primary" @click="router.push({ name: 'login' })">
            {{ t('register.goLogin') }}
          </el-button>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.register-page {
  position: relative;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 56px 16px 32px;
  background: var(--bg);
}

.register-lang {
  position: absolute;
  top: 16px;
  right: 16px;
}

.register-card {
  width: 100%;
  max-width: 500px;
  background: var(--surface);
  border-radius: var(--radius-lg);
  padding: 36px 32px 28px;
  box-shadow: var(--shadow-card);
  text-align: center;
}

.register-mark {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  background: var(--accent);
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0 auto 16px;
}

.success-icon {
  margin: 4px auto 12px;
}

.register-card h1 {
  font-size: 20px;
  font-weight: 600;
  margin: 0 0 6px;
  color: var(--text-primary);
}

.subtitle {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 0 0 24px;
  line-height: 1.5;
}

.register-card :deep(.el-form-item) {
  text-align: left;
  margin-bottom: 18px;
}

.register-card :deep(.el-form-item__label) {
  font-size: 12px;
  color: var(--text-secondary);
  padding-bottom: 4px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 14px;
}

.field-hint {
  text-align: left;
  font-size: 11.5px;
  color: var(--text-tertiary);
  margin: -10px 0 12px;
}

.preset-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.module-check-grid {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 10px;
}

.summary-box {
  background: var(--bg);
  border-radius: var(--radius-md);
  padding: 14px 16px;
  margin-bottom: 16px;
  text-align: left;
}

.summary-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  color: var(--text-secondary);
  padding: 4px 0;
}

.summary-row strong {
  color: var(--text-primary);
}

.hint-text {
  font-size: 12.5px;
  color: var(--text-secondary);
  line-height: 1.6;
  margin: 0 0 20px;
}

.btn-primary {
  width: 100%;
  height: 42px;
  font-size: 14px;
  margin-top: 4px;
}

.login-footer {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-secondary);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}

@media (max-width: 560px) {
  .register-card {
    padding: 28px 20px 24px;
  }
  .form-row-2 {
    grid-template-columns: 1fr;
  }
}
</style>
