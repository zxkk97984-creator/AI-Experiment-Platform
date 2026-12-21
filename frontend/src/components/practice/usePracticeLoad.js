import { onBeforeUnmount, ref } from 'vue'
import { useAppStore } from '../../stores/app.js'
import { isPermissionError, isQuotaError, practiceErrorMessage } from './practiceHelpers.js'

/**
 * 练习页统一异步装载：加载 / 失败 / 权限不足 / 额度耗尽 四态 + toast。
 * 空态与排队态由调用方数据驱动（列表为空、存在 queued 提交），不在这里猜测。
 */
export function usePracticeLoad(loader, { fallbackMessage = '数据加载失败，请稍后重试' } = {}) {
  const app = useAppStore()
  const loading = ref(true)
  const error = ref('')
  const silentError = ref('')
  const notFound = ref(false)
  const forbidden = ref(false)
  const quotaExhausted = ref(false)

  let generation = 0, active = true
  const invalidate = () => { ++generation }
  onBeforeUnmount(() => { active = false; invalidate() })

  async function load({ silent = false, preserveOnError = false, onError } = {}) {
    if (!active) return null
    const request = ++generation
    const isCurrent = () => active && request === generation
    if (!silent) {
      loading.value = true
      error.value = ''
      notFound.value = false
      quotaExhausted.value = false
      forbidden.value = false
    }
    silentError.value = ''
    try {
      const res = await loader({ isCurrent })
      if (!isCurrent()) return null
      const payload = res?.data ?? res ?? null
      error.value = ''
      notFound.value = false
      forbidden.value = false
      quotaExhausted.value = payload?.meta?.quota_exhausted === true
      return payload
    } catch (e) {
      if (!isCurrent()) return null
      const status = e.response?.status
      const is404 = status === 404
      const isPerm = isPermissionError(e)
      const isQuota = isQuotaError(e)
      if (silent && preserveOnError && !is404 && !isPerm && !isQuota) {
        const msg = practiceErrorMessage(e, fallbackMessage)
        silentError.value = msg
        onError?.(e, msg)
        return null
      }
      notFound.value = is404
      if (isPerm) {
        forbidden.value = true
        error.value = '当前账号没有自主练习的访问权限'
      } else if (isQuota) {
        quotaExhausted.value = true
        error.value = '今日额度已用完'
      } else {
        error.value = practiceErrorMessage(e, fallbackMessage)
      }
      app.showToast(error.value, 'error')
      onError?.(e, error.value)
      return null
    } finally {
      if (isCurrent()) loading.value = false
    }
  }

  return { loading, error, silentError, notFound, forbidden, quotaExhausted, load, invalidate }
}

/** 权限不足时列表页应展示权限提示而不是「加载失败」重试块 */
export function listErrorVisible(error, forbidden) {
  return Boolean(error) && !forbidden
}
