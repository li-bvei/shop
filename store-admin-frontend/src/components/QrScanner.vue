<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useTemplateRef } from 'vue'
import { useI18n } from 'vue-i18n'

/**
 * Lightweight in-page QR reader for the counter tablet. Uses the device
 * camera via getUserMedia + a per-frame jsQR decode on an offscreen
 * canvas — no navigation, no native camera app, no barcode-scanner
 * hardware. jsQR is loaded lazily so it never enters the first-paint
 * bundle. Needs a secure context (HTTPS or localhost); iOS Safari/Chrome
 * have no BarcodeDetector, which is why we ship our own decoder.
 *
 * A decoded code is not accepted on sight. It is handed to the screen that
 * opened the camera (`handle`), which says whether it can use it — a member
 * card, a voucher, the store's check-in QR. Only a usable code closes the
 * camera; any other QR (a menu, a poster, someone else's card) gets a message
 * and the camera keeps scanning.
 */
const props = defineProps<{
  /** Resolve null once the screen has used the code (the camera then closes),
   *  or the reason it can't use it (the camera stays on and shows that). */
  handle: (payload: string) => Promise<string | null>
}>()
const emit = defineEmits<{ close: [] }>()
const { t } = useI18n()

const video = useTemplateRef<HTMLVideoElement>('video')
const errorKey = ref('')
const checking = ref(false)
const notice = ref('')
let stream: MediaStream | null = null
let raf = 0
let canvas: HTMLCanvasElement | null = null
let disposed = false
// The refused code stays in view while the user reads the message; skip it
// instead of re-asking every frame, until it has been out of view for a while.
const REARM_MS = 1500
let refused = ''
let refusedSeenAt = 0

function tick(jsQR: typeof import('jsqr').default) {
  if (disposed) return
  raf = requestAnimationFrame(() => tick(jsQR))
  const v = video.value
  if (checking.value || !v || v.readyState !== v.HAVE_ENOUGH_DATA) return
  if (!canvas) canvas = document.createElement('canvas')
  canvas.width = v.videoWidth
  canvas.height = v.videoHeight
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  if (!ctx) return
  ctx.drawImage(v, 0, 0, canvas.width, canvas.height)
  const image = ctx.getImageData(0, 0, canvas.width, canvas.height)
  const payload = jsQR(image.data, image.width, image.height, { inversionAttempts: 'dontInvert' })?.data.trim()
  const now = performance.now()
  if (!payload) {
    if (refused && now - refusedSeenAt > REARM_MS) refused = ''
    return
  }
  if (payload === refused) {
    refusedSeenAt = now
    return
  }
  void check(payload)
}

async function check(payload: string) {
  checking.value = true
  notice.value = ''
  let verdict: string | null
  try {
    verdict = await props.handle(payload)
  } catch {
    verdict = t('qrScanner.failed')
  }
  checking.value = false
  if (disposed) return
  if (verdict === null) {
    stop()
    emit('close')
    return
  }
  refused = payload
  refusedSeenAt = performance.now()
  notice.value = verdict
}

async function start() {
  if (!navigator.mediaDevices?.getUserMedia) {
    errorKey.value = 'qrScanner.unsupported'
    return
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'environment' },
      audio: false,
    })
  } catch (err) {
    errorKey.value =
      err instanceof DOMException && (err.name === 'NotAllowedError' || err.name === 'SecurityError')
        ? 'qrScanner.denied'
        : 'qrScanner.unavailable'
    return
  }
  // Closed while the permission prompt was open: don't leave the camera running.
  if (disposed || !video.value) {
    stop()
    return
  }
  video.value.srcObject = stream
  await video.value.play().catch(() => {})
  const jsQR = (await import('jsqr')).default
  if (disposed) return
  raf = requestAnimationFrame(() => tick(jsQR))
}

function stop() {
  disposed = true
  cancelAnimationFrame(raf)
  stream?.getTracks().forEach((track) => track.stop())
  stream = null
}

onMounted(start)
onBeforeUnmount(stop)
</script>

<template>
  <div class="qr-scanner" role="dialog" aria-modal="true">
    <div v-if="errorKey" class="qr-error">
      <p>{{ t(errorKey) }}</p>
      <button type="button" class="qr-btn" @click="$emit('close')">{{ t('qrScanner.back') }}</button>
    </div>
    <template v-else>
      <video ref="video" class="qr-video" playsinline muted />
      <div class="qr-frame" />
      <p class="qr-hint">{{ checking ? t('qrScanner.checking') : t('qrScanner.hint') }}</p>
      <button type="button" class="qr-btn" @click="$emit('close')">{{ t('qrScanner.cancel') }}</button>
      <div v-if="notice" class="qr-notice" role="alert">
        <p>{{ notice }}</p>
        <button type="button" @click="notice = ''">{{ t('qrScanner.dismiss') }}</button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.qr-scanner {
  position: fixed;
  inset: 0;
  z-index: 200;
  background: #000;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 18px;
}

.qr-video {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.qr-frame {
  position: relative;
  width: min(66vw, 320px);
  aspect-ratio: 1;
  border: 3px solid rgba(255, 255, 255, 0.9);
  border-radius: 18px;
  box-shadow: 0 0 0 100vmax rgba(0, 0, 0, 0.5);
}

.qr-hint {
  position: relative;
  color: #fff;
  font-size: 15px;
  margin: 0;
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.6);
}

.qr-btn {
  position: relative;
  border: 1px solid rgba(255, 255, 255, 0.7);
  background: rgba(0, 0, 0, 0.35);
  color: #fff;
  border-radius: 10px;
  padding: 12px 28px;
  font-size: 16px;
  cursor: pointer;
}

/* Pinned to the top so the camera view and the frame stay clear. */
.qr-notice {
  position: absolute;
  top: max(16px, env(safe-area-inset-top));
  left: 50%;
  transform: translateX(-50%);
  width: min(92vw, 420px);
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  background: #fff;
  color: #1d1d1f;
  border-radius: 14px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.35);
}

.qr-notice p {
  flex: 1;
  margin: 0;
  font-size: 15px;
  line-height: 1.5;
}

.qr-notice button {
  flex: none;
  border: 0;
  background: #1d1d1f;
  color: #fff;
  border-radius: 10px;
  padding: 9px 16px;
  font-size: 14px;
  cursor: pointer;
}

.qr-error {
  position: relative;
  max-width: 320px;
  text-align: center;
  color: #fff;
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 0 24px;
}

.qr-error p {
  margin: 0;
  font-size: 15px;
  line-height: 1.6;
}
</style>
