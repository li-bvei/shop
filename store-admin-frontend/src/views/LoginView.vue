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

type DemoRole = 'admin' | 'branch' | 'staff' | 'accountant'
const formRef = ref<FormInstance>()
const submitting = ref(false)
const demoSubmitting = ref(false)
const demoRole = ref<DemoRole>('admin')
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
        'registration-pending': 'login.registrationPending',
        'registration-rejected': 'login.registrationRejected',
        'server-error': 'login.serverError',
        'network-error': 'login.networkError',
      }[reason] ?? 'login.invalidCredentials'
      ElMessage.error(t(messageKey))
    } finally {
      submitting.value = false
    }
  })
}

async function handleDemoLogin() {
  demoSubmitting.value = true
  try {
    await auth.loginDemo(demoRole.value)
    router.push(demoRole.value === 'staff' ? '/my-shifts' : '/dashboard')
  } catch (err) {
    const reason = err instanceof Error ? err.message : ''
    ElMessage.error(t(reason === 'demo-not-available' ? 'login.demoUnavailable' : 'login.serverError'))
  } finally {
    demoSubmitting.value = false
  }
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

      <div class="demo-box">
        <div class="demo-box-title">{{ t('login.demoRoleTitle') }}</div>
        <div class="demo-role-grid" role="radiogroup" :aria-label="t('login.demoRoleTitle')">
          <button
            v-for="opt in ([
              { key: 'admin', label: t('login.demoRoleAdmin'), sub: t('login.demoRoleAdminSub') },
              { key: 'branch', label: t('login.demoRoleBranch'), sub: t('login.demoRoleBranchSub') },
              { key: 'staff', label: t('login.demoRoleStaff'), sub: t('login.demoRoleStaffSub') },
              { key: 'accountant', label: t('login.demoRoleAccountant'), sub: t('login.demoRoleAccountantSub') },
            ] as const)"
            :key="opt.key"
            type="button"
            class="demo-role-pill"
            :class="{ active: demoRole === opt.key }"
            role="radio"
            :aria-checked="demoRole === opt.key"
            @click="demoRole = opt.key"
          >
            <span class="dr-label">{{ opt.label }}</span>
            <span class="dr-sub">{{ opt.sub }}</span>
          </button>
        </div>
        <el-button
          plain
          class="btn-demo"
          :loading="demoSubmitting"
          @click="handleDemoLogin"
        >
          {{ t('login.tryDemo') }}
        </el-button>
      </div>

      <div class="register-footer">
        <span>{{ t('login.noAccount') }}</span>
        <el-button link type="primary" @click="router.push({ name: 'register' })">
          {{ t('login.applyStore') }}
        </el-button>
      </div>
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

.demo-box {
  margin-top: 16px;
  padding: 12px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  text-align: left;
}

.demo-box-title {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-secondary);
  margin-bottom: 8px;
  text-align: center;
}

.demo-role-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.demo-role-pill {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  padding: 7px 9px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-primary);
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s, box-shadow 0.15s;
}

.demo-role-pill:hover {
  border-color: #0d9488;
}

.demo-role-pill.active {
  border-color: #0d9488;
  background: rgba(13, 148, 136, 0.08);
  box-shadow: 0 0 0 1px #0d9488;
}

.dr-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--text-primary);
  line-height: 1.25;
}

.demo-role-pill.active .dr-label {
  color: #0d9488;
}

.dr-sub {
  font-size: 10.5px;
  color: var(--text-tertiary);
  margin-top: 1px;
  line-height: 1.2;
}

.btn-demo {
  width: 100%;
  height: 36px;
  margin-top: 10px;
  font-size: 13px;
  font-weight: 600;
}

.multi-hint {
  font-size: 11.5px;
  color: var(--text-tertiary);
  line-height: 1.5;
  margin: 16px 0 0;
}

.register-footer {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-secondary);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}
</style>
