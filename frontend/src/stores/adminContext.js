import { computed, reactive, readonly } from 'vue'
import { academicsAPI } from '../api/academics.js'
import { fetchAllPages } from '../utils/pagination.js'
import { registerSessionResetter } from './authSessionBoundary.js'

const state = reactive({
  ownerUserId: null,
  ready: false,
  loading: false,
  failed: false,
  error: '',
  terms: [],
  pendingCounts: {
    reviews: null,
    appeals: null,
    drafts: null,
  },
  lastSyncedAt: null,
})

let generation = 0
let loadPromise = null

function todayIsoDate() {
  const now = new Date()
  return [
    now.getFullYear(),
    String(now.getMonth() + 1).padStart(2, '0'),
    String(now.getDate()).padStart(2, '0'),
  ].join('-')
}

function resolveCurrentTerm(terms) {
  if (!terms.length) return null
  const today = todayIsoDate()
  const includesToday = term => (
    typeof term?.start_date === 'string'
    && typeof term?.end_date === 'string'
    && term.start_date <= today
    && today <= term.end_date
  )
  return terms.find(t => t.status === 'active' && includesToday(t))
    || terms.find(t => t.status === 'active')
    || terms.find(includesToday)
    || terms[0]
}

export function resetAdminContext() {
  generation += 1
  loadPromise = null
  state.ownerUserId = null
  state.ready = false
  state.loading = false
  state.failed = false
  state.error = ''
  state.terms = []
  state.pendingCounts = { reviews: null, appeals: null, drafts: null }
  state.lastSyncedAt = null
}

export function useAdminContext() {
  const currentTerm = computed(() => resolveCurrentTerm(state.terms))
  const currentTermName = computed(() => currentTerm.value?.name || '')

  function setOwner(userId) {
    const normalized = userId == null || userId === '' ? null : String(userId)
    if (state.ownerUserId === normalized) return
    if (state.ownerUserId !== null) resetAdminContext()
    state.ownerUserId = normalized
  }

  async function load({ force = false, userId = undefined } = {}) {
    if (userId !== undefined) setOwner(userId)
    if (state.ready && !force) return state.terms
    if (loadPromise && !force) return loadPromise
    const ticket = ++generation
    const owner = state.ownerUserId
    state.loading = true
    state.failed = false
    state.error = ''
    const request = fetchAllPages(academicsAPI.listTerms).then(terms => {
      if (ticket !== generation || state.ownerUserId !== owner) return []
      state.terms = Array.isArray(terms) ? terms : []
      state.ready = true
      state.lastSyncedAt = new Date().toISOString()
      return state.terms
    }).catch(error => {
      if (ticket === generation && state.ownerUserId === owner) {
        state.failed = true
        state.error = error?.response?.data?.detail?.message || '学期信息加载失败'
      }
      return []
    }).finally(() => {
      if (ticket === generation && state.ownerUserId === owner) {
        state.loading = false
        loadPromise = null
      }
    })
    loadPromise = request
    return request
  }

  function setPendingCounts(counts = {}) {
    state.pendingCounts = {
      reviews: counts.reviews ?? state.pendingCounts.reviews,
      appeals: counts.appeals ?? state.pendingCounts.appeals,
      drafts: counts.drafts ?? state.pendingCounts.drafts,
    }
    state.lastSyncedAt = new Date().toISOString()
  }

  return {
    state: readonly(state),
    currentTerm,
    currentTermName,
    setOwner,
    load,
    setPendingCounts,
    reset: resetAdminContext,
  }
}

registerSessionResetter(() => resetAdminContext())
