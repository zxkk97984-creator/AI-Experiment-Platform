import { ref } from 'vue'

// The form and the "save before leaving" dialog must observe the same write.
export function useProfileSave(persist) {
  const saving = ref(false)
  let pending = null
  function save() {
    if (!pending) {
      saving.value = true
      pending = Promise.resolve().then(persist).finally(() => {
        saving.value = false
        pending = null
      })
    }
    return pending
  }
  return { saving, save }
}
