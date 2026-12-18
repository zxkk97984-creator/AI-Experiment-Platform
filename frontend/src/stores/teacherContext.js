import { computed, reactive, readonly } from 'vue'
import { academicsAPI } from '../api/academics.js'
import { offeringsAPI } from '../api/offerings.js'

// Teacher-only context. Only non-sensitive identifiers are retained for a tab.
const STORAGE_KEY = 'dai.teacher.context.v1'
const state = reactive({
  ready: false,
  loading: false,
  failed: false,
  terms: [],
  offerings: [],
  termId: null,
  offeringId: null,
})
let loadPromise = null
let generation = 0

function readSelection() {
  try {
    const raw = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || '{}')
    return {
      termId: Number.isInteger(raw.termId) ? raw.termId : null,
      offeringId: Number.isInteger(raw.offeringId) ? raw.offeringId : null,
    }
  } catch {
    return { termId: null, offeringId: null }
  }
}

function persistSelection() {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
      termId: state.termId,
      offeringId: state.offeringId,
    }))
  } catch { /* context still lives in memory */ }
}

function asItems(payload) {
  return Array.isArray(payload) ? payload : (Array.isArray(payload?.items) ? payload.items : [])
}
// Backend pagination caps page_size at 100. Load every page rather than
// sending an invalid oversized request (or silently dropping offerings).
async function fetchAllPages(fetcher, pageSize = 100) {
  const items = []
  for (let page = 1; page <= 1000; page += 1) {
    const response = await fetcher({ page, page_size: pageSize })
    const payload = response?.data
    const batch = asItems(payload)
    items.push(...batch)
    const total = Number(payload?.total)
    if (!batch.length) break
    if (Number.isFinite(total) && items.length >= total) break
    if (!Number.isFinite(total) && batch.length < pageSize) break
    if (batch.length < pageSize) break
  }
  return items
}
function offeringTermId(offering) {
  return offering?.academic_term_id ?? offering?.term_id ?? null
}

export function resetTeacherContext() {
  generation += 1
  loadPromise = null
  state.ready = false
  state.loading = false
  state.failed = false
  state.terms = []
  state.offerings = []
  state.termId = null
  state.offeringId = null
  try { sessionStorage.removeItem(STORAGE_KEY) } catch { /* optional */ }
}

export function useTeacherContext() {
  const saved = readSelection()
  if (state.termId == null && saved.termId != null) state.termId = saved.termId
  if (state.offeringId == null && saved.offeringId != null) state.offeringId = saved.offeringId

  const currentTerm = computed(() => state.terms.find(t => t.id === state.termId) || null)
  const currentOffering = computed(() => state.offerings.find(o => o.id === state.offeringId) || null)
  const isReadonly = computed(() => {
    const status = String(currentTerm.value?.status || '').toLowerCase()
    if (['closed', 'archived', 'ended'].includes(status)) return true
    const offering = currentOffering.value
    return Boolean(offering?.read_only || offering?.readonly || offering?.is_readonly || offering?.can_write === false)
  })
  const visibleOfferings = computed(() => {
    if (!state.termId) return state.offerings
    return state.offerings.filter(o => {
      const termId = offeringTermId(o)
      return termId == null || termId === state.termId
    })
  })

  async function load(force = false) {
    if (state.ready && !force) return
    if (loadPromise) return loadPromise
    const ticket = ++generation
    state.loading = true
    state.failed = false
    loadPromise = Promise.all([
      fetchAllPages(academicsAPI.listTerms),
      fetchAllPages(offeringsAPI.list),
    ]).then(([terms, offerings]) => {
      if (ticket !== generation) return
      state.terms = terms
      state.offerings = offerings
      if (!state.terms.some(t => t.id === state.termId)) {
        const active = state.terms.find(t => t.status === 'active') || state.terms[0]
        state.termId = active?.id ?? null
      }
      const inTerm = state.offerings.filter(o => {
        const termId = offeringTermId(o)
        return termId == null || termId === state.termId
      })
      if (!inTerm.some(o => o.id === state.offeringId)) {
        state.offeringId = inTerm[0]?.id ?? null
      }
      state.ready = true
      persistSelection()
    }).catch(() => {
      if (ticket === generation) state.failed = true
    }).finally(() => {
      if (ticket === generation) {
        state.loading = false
        loadPromise = null
      }
    })
    return loadPromise
  }

  function setTerm(id) {
    const numeric = id == null || id === '' ? null : Number(id)
    if (!Number.isFinite(numeric) && numeric !== null) return
    if (state.termId === numeric) return
    state.termId = numeric
    const available = state.offerings.filter(o => {
      const termId = offeringTermId(o)
      return termId == null || termId === numeric
    })
    if (!available.some(o => o.id === state.offeringId)) state.offeringId = available[0]?.id ?? null
    persistSelection()
  }

  function setOffering(id) {
    const numeric = id == null || id === '' ? null : Number(id)
    if (!Number.isFinite(numeric) && numeric !== null) return
    const selected = state.offerings.find(o => o.id === numeric)
    const termId = offeringTermId(selected)
    if (termId != null) state.termId = termId
    state.offeringId = numeric
    persistSelection()
  }

  function offeringRoute(offering, suffix = '') {
    if (!offering?.course_id) return '/teacher/offerings'
    return `/teacher/courses/${offering.course_id}/manage?offering_id=${offering.id}${suffix}`
  }

  return {
    state: readonly(state),
    currentTerm,
    currentOffering,
    isReadonly,
    visibleOfferings,
    load,
    setTerm,
    setOffering,
    offeringRoute,
  }
}
