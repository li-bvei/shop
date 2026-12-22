<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { House } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/auth'
import { getAccessToken } from '@/api/http'
import LangSwitch from '@/components/LangSwitch.vue'

const { t } = useI18n()
const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

// Reached /login while another account is already signed in somewhere — a
// fresh login here becomes this tab's own session and leaves the other
// tabs alone (see api/http.ts). Surface that so it's not a surprise.
const anotherSessionExists = !!getAccessToken()

const formRef = ref<FormInstance>()
const submitting = ref(false)
const form = reactive({ account: '', password: '' })

// computed so the messages follow the language switch on this page
const rules = computed<FormRules>(() => ({
  account: [{ required: true, message: t('login.validateAccount'), trigger: 'blur' }],
  password: [{ required: true, message: t('login.validatePassword'), trigger: 'blur' }],
}))

async function handleSubmit() {
  if (!formRef.value) return
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    submitting.value = true
    try {
      await auth.login(form.account, form.password)
      const redirect = (route.query.redirect as string) || '/dashboard'
      router.push(redirect)
    } catch (err) {
      const reason = err instanceof Error ? err.message : ''
      const messageKey = {
        'too-many-attempts': 'login.tooManyAttempts',
        'organization-suspended': 'login.organizationSuspended',
        'server-error': 'login.serverError',
        'network-error': 'login.networkError',
      }[reason] ?? 'login.invalidCredentials'
      ElMessage.error(t(messageKey))
    } finally {
      submitting.value = false
    }
  })
}
</script>

<template>
  <div class="login-page">
    <LangSwitch class="login-lang" :persist="false" />
    <div class="login-card">
      <div class="login-mark">
        <el-icon :size="28" color="#fff"><House /></el-icon>
      </div>
      <h1>{{ t('login.title') }}</h1>
      <p>{{ t('login.subtitle') }}</p>

      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent="handleSubmit">
        <el-form-item :label="t('login.account')" prop="account">
          <el-input v-model="form.account" :placeholder="t('login.accountPlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('login.password')" prop="password">
          <el-input v-model="form.password" type="password" show-password :placeholder="t('login.passwordPlaceholder')" />
        </el-form-item>
        <el-button type="primary" class="btn-primary" :loading="submitting" native-type="submit">
          {{ t('login.submit') }}
        </el-button>
      </el-form>

      <p v-if="anotherSessionExists" class="multi-hint">{{ t('login.multiAccountHint') }}</p>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  position: relative;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--bg);
}

.login-lang {
  position: absolute;
  top: 16px;
  right: 16px;
}

.login-card {
  width: 360px;
  background: var(--surface);
  border-radius: var(--radius-lg);
  padding: 40px 36px 32px;
  box-shadow: var(--shadow-card);
  text-align: center;
}

.login-mark {
  width: 56px;
  height: 56px;
  border-radius: 16px;
  background: var(--accent);
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0 auto 20px;
}

.login-card h1 {
  font-size: 20px;
  font-weight: 600;
  margin: 0 0 4px;
  color: var(--text-primary);
}

.login-card p {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 0 0 28px;
}

.login-card :deep(.el-form-item) {
  text-align: left;
  /* Room for the one-line error under a field: at 14px the red text ran
     into the next field's label. */
  margin-bottom: 22px;
}

.login-card :deep(.el-form-item__label) {
  font-size: 12px;
  color: var(--text-secondary);
  padding-bottom: 6px;
}

.login-card :deep(.el-input__inner) {
  height: 42px;
}

.btn-primary {
  width: 100%;
  height: 42px;
  font-size: 14px;
  margin-top: 8px;
}

.multi-hint {
  font-size: 11.5px;
  color: var(--text-tertiary);
  line-height: 1.5;
  margin: 16px 0 0;
}
</style>
