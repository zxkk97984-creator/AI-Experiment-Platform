import client from './client.js'

/**
 * 分关学习（staged learning）客户端。
 *
 * 教师端配置走现有评测草稿 PUT（`config.progression`），本模块只负责：
 * - 参考 Notebook 导入与检查规则草稿生成；
 * - 学生进度 / 尝试 / 重试检查 / 教师决定 / 恢复批次；
 * - Notebook 原始教学数据集（task_type=notebook）的上传、列表、清单、预览与下载。
 *
 * 路径契约见 docs/notebook-staged-learning-spec.md §6.3。错误包络沿用
 * `{ detail: { code, message } }`（§6.4）。
 */
const entry = (kind, id, offeringId) => offeringId
  ? `/offerings/${offeringId}/experiments/${kind}/${id}/assessment`
  : `/labs/entries/${kind}/${id}/assessment`
// Axios supplies the multipart boundary; never serialize an uploaded File as JSON.
const multipart = { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 600000 }
const recordPath = (recordId) => `/labs/records/${recordId}`
const stagePath = (recordId, stageId) => `${recordPath(recordId)}/stages/${encodeURIComponent(stageId)}`

export const labProgressionAPI = {
  getClassProgressionSummary(offeringId, kind, entryId) {
    return client.get(`/labs/offerings/${offeringId}/entries/${kind}/${entryId}/progression-summary`)
  },
  // ── 教师备课 ────────────────────────────────────────────────
  /** 导入整份参考 Notebook，返回按关卡的配对候选（§4.2）。 */
  importReferenceNotebook(kind, id, file, offeringId) {
    const form = new FormData()
    form.append('file', file)
    return client.post(`${entry(kind, id, offeringId)}/reference-notebook`, form, multipart)
  },
  /** 根据当前关卡与 Notebook 生成待教师确认的检查规则草稿。 */
  generateStageChecks(kind, id, payload = {}, offeringId) {
    return client.post(`${entry(kind, id, offeringId)}/generate-stage-checks`, payload, { timeout: 200000 })
  },

  // ── 学生进度 ────────────────────────────────────────────────
  /** 公开关卡、学生进度、操作权限、活动任务与公开数据。 */
  getProgression(recordId) {
    return client.get(`${recordPath(recordId)}/progression`)
  },
  /** 分页读取本关尝试历史。 */
  listAttempts(recordId, stageId, params = {}) {
    return client.get(`${stagePath(recordId, stageId)}/attempts`, { params })
  },
  /** 使用当前有效证据重试检查（幂等）。 */
  retryStageCheck(recordId, stageId, payload) {
    return client.post(`${stagePath(recordId, stageId)}/checks`, payload)
  },
  /** 教师确认 / 撤销确认某关（带原因与审计）。 */
  decideStage(recordId, stageId, payload) {
    return client.post(`${stagePath(recordId, stageId)}/decisions`, payload)
  },
  /** 创建前置状态恢复批次。 */
  createRecovery(recordId, payload) {
    return client.post(`${recordPath(recordId)}/recoveries`, payload)
  },
  /** 取消恢复批次。 */
  cancelRecovery(recordId, recoveryId) {
    return client.post(`${recordPath(recordId)}/recoveries/${encodeURIComponent(recoveryId)}/cancel`)
  },

  // ── Notebook 原始教学数据集（§4.5）──────────────────────────
  listNotebookDatasets(params = {}) {
    return client.get('/labs/notebook-datasets', { params })
  },
  uploadNotebookDataset(file, name) {
    const form = new FormData()
    form.append('file', file)
    form.append('name', name)
    form.append('task_type', 'notebook')
    return client.post('/labs/notebook-datasets', form, multipart)
  },
  getNotebookDataset(id) {
    return client.get(`/labs/notebook-datasets/${id}`)
  },
  previewNotebookDataset(id, payload = {}) {
    return client.post(`/labs/notebook-datasets/${id}/preview`, payload)
  },
  getNotebookDatasetFile(id, fileId) {
    return client.get(`/labs/notebook-datasets/${id}/files/${fileId}`, { responseType: 'blob' })
  },
}
