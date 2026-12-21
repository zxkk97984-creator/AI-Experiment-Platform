import { computed, reactive, readonly } from 'vue'
import { getActivePinia } from 'pinia'
import { academicsAPI } from '../api/academics.js'
import { offeringsAPI } from '../api/offerings.js'
import { useAuthStore } from './auth.js'
import { registerSessionResetter } from './authSessionBoundary.js'

// Teacher-only context. Only non-sensitive identifiers are retained for a tab.
const LEGACY_STORAGE_KEY = 'dai.teacher.context.v1'
const STORAGE_PREFIX = 'dai.teacher.context.'
const STORAGE_VERSION = 'v2'
const state = reactive({
  ownerUserId: null,
  ownerRole: '',
  ownerKey: '',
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

function storageKey(userId, role) {
  if (userId == null || !role) return ''
  return `${STORAGE_PREFIX}${STORAGE_VERSION}:${userId}:${role}`
}

function readSelection(userId, role) {
  const key = storageKey(userId, role)
  if (!key) return { termId: null, offeringId: null }
  try {
    // The unowned v1 blob has no verifiable owner and is never restored.
    sessionStorage.removeItem(LEGACY_STORAGE_KEY)
    const raw = JSON.parse(sessionStorage.getItem(key) || '{}')
    if (raw.ownerUserId !== userId || raw.ownerRole !== role) {
      return { termId: null, offeringId: null }
    }
    return {
      termId: Number.isInteger(raw.termId) ? raw.termId : null,
      offeringId: Number.isInteger(raw.offeringId) ? raw.offeringId : null,
    }
  } catch {
    return { termId: null, offeringId: null }
  }
}

function persistSelection() {
  const key = storageKey(state.ownerUserId, state.ownerRole)
  if (!key) return
  try {
    sessionStorage.setItem(key, JSON.stringify({
      ownerUserId: state.ownerUserId,
      ownerRole: state.ownerRole,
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
  state.ownerUserId = null
  state.ownerRole = ''
  state.ownerKey = ''
  state.ready = false
  state.loading = false
  state.failed = false
  state.terms = []
  state.offerings = []
  state.termId = null
  state.offeringId = null
  try {
    sessionStorage.removeItem(LEGACY_STORAGE_KEY)
    for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
      const key = sessionStorage.key(index)
      if (key?.startsWith(STORAGE_PREFIX)) sessionStorage.removeItem(key)
    }
  } catch { /* optional */ }
}

function resolveOwner() {
  if (typeof getActivePinia === 'function' && !getActivePinia()) {
    // Pure store unit tests may run without an app/Pinia instance.
    return { supported: false, userId: null, role: '', key: '' }
  }
  const auth = useAuthStore()
  const id = Number(auth.user?.id)
  if (!auth.isAuthenticated || !Number.isSafeInteger(id) || id <= 0 || auth.role !== 'teacher') {
    return { supported: true, userId: null, role: '', key: '' }
  }
  return { supported: true, userId: id, role: 'teacher', key: `${id}:teacher` }
}

function syncOwner() {
  const owner = resolveOwner()
  if (state.ownerKey !== owner.key) {
    const hadOtherOwner = Boolean(state.ownerKey) && state.ownerKey !== owner.key
    const hadData = state.ready || state.loading || state.terms.length > 0
      || state.offerings.length > 0 || state.termId != null || state.offeringId != null
    if (hadOtherOwner || hadData) resetTeacherContext()
    state.ownerUserId = owner.userId
    state.ownerRole = owner.role
    state.ownerKey = owner.key
    if (owner.key) {
      const saved = readSelection(owner.userId, owner.role)
      state.termId = saved.termId
      state.offeringId = saved.offeringId
    }
  }
  return owner
}

registerSessionResetter(() => resetTeacherContext())

export function useTeacherContext() {
  syncOwner()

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
    const owner = syncOwner()
    if (owner.supported && !owner.key) return null
    if (state.ready && !force) return
    if (loadPromise && !force) return loadPromise
    const ticket = ++generation
    const ownerKey = state.ownerKey
    const isCurrent = () => (
      ticket === generation && state.ownerKey === ownerKey
      && resolveOwner().key === ownerKey
    )
    state.loading = true
    state.failed = false
    loadPromise = Promise.all([
      fetchAllPages(academicsAPI.listTerms),
      fetchAllPages(offeringsAPI.list),
    ]).then(([terms, offerings]) => {
      if (!isCurrent()) return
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
      if (isCurrent()) state.failed = true
    }).finally(() => {
      if (isCurrent()) {
        state.loading = false
        loadPromise = null
      }
    })
    return loadPromise
  }

  function setTerm(id) {
    const numeric = id == null || id === '' ? null : Number(id)
    if (!Number.isFinite(numeric) && numeric !== null) return
    if (numeric !== null && state.ready && !state.terms.some(t => t.id === numeric)) return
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
    // 深链接可能在 TeacherSidebar 完成 load 之前设置 offering_id。
    // 加载完成前先作为候选，load 会与当前教师真实可见教学班取交集，
    // 不存在的候选随即丢弃；就绪后则只接受当前账号已有的教学班。
    if (numeric !== null && !selected && state.ready) return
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
