// 作业发布预检 / 未交名单 / 名单导出：新后端契约的前端适配层（模块 C）。
//
// 说明（task-11）：api/assignments.js 不在作业前端写入范围内，因此新端点集中在本文件，
// 视图仍通过既有 assignmentsAPI 调用所有旧接口（列表、创建、更新、发布、删除等）。
// be-assignment（task-7）落地接口后若路径 / 字段有差异，仅需调整本文件的候选路径与归一化字段。
// 候选路径只在 404/405 时回退，业务错误（403/409/422）原样抛出给视图处理。
import client from '../../api/client.js'

const NOT_FOUND_STATUSES = new Set([404, 405, 501])

function statusOf(error) {
  return error?.response?.status ?? null
}

export function isNotFound(error) {
  return NOT_FOUND_STATUSES.has(statusOf(error))
}

// ── 发布预检（专题 02 / 07）──────────────────────────────────────────────
// 实际契约（be-assignment 已落地）：
//   GET /assignments/{id}/publish/preflight?gradebook_enabled=&gradebook_category_key=
//   → { ready, revision, digest, target_count, excluded_count, question_count,
//       audience, environment, grading_rules, gradebook, schedule,
//       blockers:[{ code, message, step, field, question_id, question_index(1-based), question_title, ... }],
//       warnings:[...], steps:[...] }
// 候选路径仅在 404/405/501 时回退（兼容旧后端 / 未部署 confirm 路由的环境）。
const PREFLIGHT_CANDIDATES = [
  { method: 'get', url: (id) => `/assignments/${id}/publish/preflight` },
  { method: 'get', url: (id) => `/assignments/${id}/publish-preflight` },
  { method: 'post', url: (id) => `/assignments/${id}/publish-preflight` },
  { method: 'get', url: (id) => `/assignments/${id}/preflight` },
]

let resolvedPreflight = null

export const assignmentWorkflowApi = {
  /**
   * 获取发布前权威预检。后端尚未提供该能力时返回 null（调用方退回本地检查，
   * 仍然只允许“预检通过才进入确认”，发布时服务端继续兜底校验）。
   */
  async publishPreflight(assignmentId, params = {}) {
    const query = {}
    if (params.gradebook_enabled != null) query.gradebook_enabled = params.gradebook_enabled
    if (params.gradebook_category_key) query.gradebook_category_key = params.gradebook_category_key
    const list = resolvedPreflight
      ? [resolvedPreflight, ...PREFLIGHT_CANDIDATES.filter((c) => c !== resolvedPreflight)]
      : PREFLIGHT_CANDIDATES
    for (const candidate of list) {
      try {
        const response = candidate.method === 'post'
          ? await client.post(candidate.url(assignmentId), query)
          : await client.get(candidate.url(assignmentId), { params: query })
        resolvedPreflight = candidate
        return { data: response?.data ?? null, endpoint: candidate }
      } catch (error) {
        if (isNotFound(error)) continue
        throw error
      }
    }
    return null
  },

  // ── 确认式发布（专题 02 / C07）──────────────────────────────────────
  // 期望：POST /assignments/{id}/publish/confirm
  //   { gradebook_binding, expected_revision, expected_digest? } → AssignmentPublishRead
  // 过期修订 409 ASSIGNMENT_PUBLISH_STALE；阻塞项 409 ASSIGNMENT_PUBLISH_BLOCKED。
  // 仅当 confirm 路由不存在（404/405）时兼容回退旧 POST /publish（携带同样的修订字段）。
  async confirmPublish(assignmentId, payload) {
    try {
      return await client.post(`/assignments/${assignmentId}/publish/confirm`, payload)
    } catch (error) {
      if (!isNotFound(error)) throw error
      return client.post(`/assignments/${assignmentId}/publish`, payload)
    }
  },

  // ── C06 整班名单下钻 ─────────────────────────────────────────────────
  // 期望：GET /assignments/{id}/progress/students
  //   params: { group: all|not_started|partial|completed|anomaly, q, page, page_size }
  //   response: { items: [{ student_id, student_name, student_no, group, completed_count,
  //                         total_questions, missing_questions[], last_submission_at, anomaly_reason }],
  //               total, page, page_size, summary: { eligible, completed, partial, not_started, anomaly }, as_of }
  async roster(assignmentId, params = {}) {
    // 后端分组枚举为 abnormal；前端内部使用 anomaly 作为键名。
    const normalizedParams = { ...params }
    if (normalizedParams.group === 'anomaly') normalizedParams.group = 'abnormal'
    const candidates = [
      `/assignments/${assignmentId}/progress/students`,
      `/assignments/${assignmentId}/progress/roster`,
      `/assignments/${assignmentId}/submission-roster`,
      `/assignments/${assignmentId}/roster`,
    ]
    let lastNotFound = null
    for (const url of candidates) {
      try {
        const response = await client.get(url, { params: normalizedParams })
        return { data: response?.data ?? {}, endpoint: url }
      } catch (error) {
        if (isNotFound(error)) { lastNotFound = error; continue }
        throw error
      }
    }
    throw lastNotFound || new Error('名单接口不可用')
  },

  // ── 导出当前名单（服务端 CSV）─────────────────────────────────────────
  // 期望：GET /assignments/{id}/progress/students/export?group=&q=&format=csv → Blob
  async exportRoster(assignmentId, params = {}) {
    const candidates = [
      `/assignments/${assignmentId}/progress/students/export`,
      `/assignments/${assignmentId}/progress/export`,
      `/assignments/${assignmentId}/progress/roster/export`,
      `/assignments/${assignmentId}/roster/export`,
    ]
    let lastNotFound = null
    for (const url of candidates) {
      try {
        const response = await client.get(url, { params: { ...params, format: 'csv' }, responseType: 'blob' })
        return { data: response?.data, headers: response?.headers || {}, endpoint: url }
      } catch (error) {
        if (isNotFound(error)) { lastNotFound = error; continue }
        throw error
      }
    }
    throw lastNotFound || new Error('导出接口不可用')
  },
}

// 仅测试使用：重置候选接口记忆。
export function resetWorkflowApiCache() {
  resolvedPreflight = null
}

export default assignmentWorkflowApi
