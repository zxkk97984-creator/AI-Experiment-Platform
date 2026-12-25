// Normalize deterministic test group payloads across legacy pytest (`counts` + `score`)
// and isolated-case `data_v1` (`passed`/`failed`/`platform_errors`/`case_total` + `earned`).
// Missing count structures yield `hasCounts: false` and `null` counts so callers render
// "未知" / "暂无明细" instead of fabricating 0/0.

function count(value) {
  if (typeof value === 'string' && /^\d{1,10}$/.test(value)) value = Number(value)
  return Number.isInteger(value) && value >= 0 && value <= 2147483647 ? value : null
}

export function validTestCounts(passed, total) {
  const p = count(passed)
  const t = count(total)
  return p !== null && t > 0 && p <= t ? { passed: p, total: t } : null
}

function score(value) {
  if (typeof value === 'string' && value.trim()) value = Number(value)
  return Number.isFinite(value) ? value : null
}

export function normalizeTestGroup(group) {
  const g = group ?? {}
  const nested = g.counts && typeof g.counts === 'object' && !Array.isArray(g.counts) && Object.keys(g.counts).length
  const raw = nested ? g.counts : g
  const passed = count(raw.passed)
  const failed = count(Object.hasOwn(raw, 'failed') ? raw.failed : 0)
  const errors = Array.isArray(raw.platform_errors)
    ? raw.platform_errors.length : count(Object.hasOwn(raw, 'errors') ? raw.errors : 0)
  const skipped = count(Object.hasOwn(raw, 'skipped') ? raw.skipped : 0)
  const total = passed + failed + errors + skipped
  const hasCounts = g.has_counts !== false && [passed, failed, errors, skipped].every(Number.isInteger)
    && total > 0 && (g.case_total == null || count(g.case_total) === total)
  return {
    id: g.id || '',
    name: g.name || g.id || '',
    dimension: String(g.dimension || '').toUpperCase(),
    passed: hasCounts ? passed : null,
    failed: hasCounts ? failed : null,
    errors: hasCounts ? errors : null,
    skipped: hasCounts ? skipped : null,
    total: hasCounts ? total : null,
    score: score(g.score ?? g.earned),
    maxScore: score(g.max_score),
    hasCounts,
  }
}

export function aggregateNormalizedGroups(groups) {
  const unknown = { passed: null, failed: null, errors: null, total: null, hasCounts: false }
  if (!Array.isArray(groups) || !groups.length) return unknown
  let passed = 0
  let failed = 0
  let errors = 0
  let total = 0
  for (const raw of groups) {
    const g = normalizeTestGroup(raw)
    if (!g.hasCounts) return unknown
    passed += g.passed
    failed += g.failed
    errors += g.errors
    total += g.total
  }
  return { passed, failed, errors, total, hasCounts: true }
}
