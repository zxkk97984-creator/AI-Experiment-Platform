import client from './client.js'

// 运行监控中心（01）统一接口封装：时间范围、筛选条件由页面维护并透传。
export const adminMonitoringAPI = {
  overview() { return client.get('/admin/monitoring/overview') },
  services() { return client.get('/admin/monitoring/services') },
  apiTrends(params) { return client.get('/admin/monitoring/api-trends', { params }) },
  infra(params) { return client.get('/admin/monitoring/infra', { params }) },
  queues() { return client.get('/admin/monitoring/queues') },
  labResources() { return client.get('/admin/monitoring/lab-resources') },
  trace(requestId) { return client.get('/admin/monitoring/trace', { params: { request_id: requestId } }) },
  exams(params) { return client.get('/admin/monitoring/exams', { params }) },
  examDetail(examId, params) { return client.get(`/admin/monitoring/exams/${examId}`, { params }) },
  aiOverview(params) { return client.get('/admin/monitoring/ai-overview', { params }) },
  backupHeartbeats() { return client.get('/admin/monitoring/backup-heartbeats') },
  permissions() { return client.get('/admin/monitoring/permissions') },
  updatePermissions(userId, permissions) {
    return client.put(`/admin/monitoring/permissions/${userId}`, { permissions })
  },
}

// 告警、静默、渠道与投递（02.1 / 02.2）
export const adminAlertsAPI = {
  list(params) { return client.get('/admin/alerts', { params }) },
  rules() { return client.get('/admin/alerts/rules') },
  updateRule(name, payload) { return client.put(`/admin/alerts/rules/${name}`, payload) },
  acknowledge(eventId, reason) { return client.post(`/admin/alerts/${eventId}/acknowledge`, { reason }) },
  resolve(eventId, reason) { return client.post(`/admin/alerts/${eventId}/resolve`, { reason }) },
  silences(params) { return client.get('/admin/alerts/silences', { params }) },
  createSilence(payload) { return client.post('/admin/alerts/silences', payload) },
  cancelSilence(id) { return client.delete(`/admin/alerts/silences/${id}`) },
  channels() { return client.get('/admin/alerts/channels') },
  createChannel(payload) { return client.post('/admin/alerts/channels', payload) },
  updateChannel(id, payload) { return client.put(`/admin/alerts/channels/${id}`, payload) },
  disableChannel(id) { return client.delete(`/admin/alerts/channels/${id}`) },
  deliveries(params) { return client.get('/admin/alerts/deliveries', { params }) },
  processDeliveries() { return client.post('/admin/alerts/deliveries/process') },
  evaluate(ruleNames) { return client.post('/admin/alerts/evaluate', { rule_names: ruleNames || null }) },
}

// 分类任务恢复（02.4）
export const adminTaskRecoveryAPI = {
  tasks(params) { return client.get('/admin/task-recovery/tasks', { params }) },
  preview(payload) { return client.post('/admin/task-recovery/preview', payload) },
  execute(payload) { return client.post('/admin/task-recovery/execute', payload) },
  audits(params) { return client.get('/admin/task-recovery/audits', { params }) },
}

// 维护停写控制（08.2）
export const adminMaintenanceAPI = {
  status() { return client.get('/admin/maintenance/status') },
  transition(payload) { return client.post('/admin/maintenance/transition', payload) },
  confirm(payload) { return client.post('/admin/maintenance/confirm', payload) },
}

export function opsErrorMessage(error, fallback = '操作失败') {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (detail && typeof detail === 'object') {
    if (detail.message) return detail.message
    if (detail.code) return `${detail.code}：${detail.message || fallback}`
  }
  return error?.message || fallback
}

export function requestIdOf(error) {
  return error?.response?.headers?.['x-request-id']
    || error?.response?.data?.detail?.fields?.request_id
    || ''
}
