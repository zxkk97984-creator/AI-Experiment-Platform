import { onBeforeUnmount, ref } from 'vue'

/**
 * Debounced search input state that waits for IME composition to finish.
 * `applied` is the last value actually sent to the server/URL.
 */
export function useExamSearch({ initial = '', delay = 250, onSearch } = {}) {
  const text = ref(initial || '')
  const applied = ref(String(initial || '').trim())
  const composing = ref(false)
  let timer = null

  function cancel() {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }
  function apply() {
    cancel()
    if (composing.value) return
    const next = String(text.value || '').trim()
    if (next === applied.value) return
    applied.value = next
    onSearch?.(next)
  }
  function schedule() {
    cancel()
    timer = setTimeout(() => {
      timer = null
      if (!composing.value) apply()
    }, Math.max(0, Number(delay) || 0))
  }
  function onInput(event) {
    text.value = event?.target?.value ?? ''
    if (event?.isComposing || composing.value) return
    schedule()
  }
  function onCompositionStart() {
    composing.value = true
    cancel()
  }
  function onCompositionEnd(event) {
    composing.value = false
    if (event?.target?.value !== undefined) text.value = event.target.value
    schedule()
  }
  function onKeydown(event) {
    if (event?.key === 'Enter' && !event.isComposing && !composing.value) {
      event.preventDefault?.()
      apply()
    } else if (event?.key === 'Escape' && text.value) {
      event.preventDefault?.()
      text.value = ''
      apply()
    }
  }
  function clear() {
    text.value = ''
    if (composing.value) return
    apply()
  }
  function reset(value = '') {
    cancel()
    composing.value = false
    text.value = value || ''
    applied.value = String(value || '').trim()
  }

  onBeforeUnmount(cancel)
  return {
    text, applied, composing, onInput, onCompositionStart, onCompositionEnd, onKeydown, apply, clear, reset, cancel, schedule,
  }
}
