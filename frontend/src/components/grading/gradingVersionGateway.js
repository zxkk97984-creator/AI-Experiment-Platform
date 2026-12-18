// 评分版本激活的新契约适配（be-assignment 专题 07）：
// 旧 api/gradingVersions.activate 只发送 query acknowledge_in_flight，无法携带
// expected_version_id / expected_spec_digest / expected_active_version_id 的锁内复核字段。
// 在不改动共享 api/gradingVersions.js 的前提下，由本文件直接调用同一路径并附带 JSON body；
// 旧后端不读取 body，仍按原语义工作。
import client from '../../api/client.js'

function base(kind) {
  return kind === 'exam' ? '/exams' : '/judge'
}

export function activateGradingVersion(versionId, body = {}, { kind = 'assignment', acknowledgeInFlight = false } = {}) {
  const query = acknowledgeInFlight ? '?acknowledge_in_flight=true' : ''
  return client.post(`${base(kind)}/grading-versions/${versionId}/activate${query}`, body)
}

export default { activateGradingVersion }
