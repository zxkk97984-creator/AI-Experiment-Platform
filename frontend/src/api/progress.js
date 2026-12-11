import client from './client.js'

function offeringConfig(offeringId) {
  return offeringId == null ? undefined : { params: { offering_id: offeringId } }
}

/** 学习进度 API（TASK-018）：服务端事实——打开记 in_progress，完成显式操作，可撤回 */
export const progressAPI = {
  /** 打开课时：记录 in_progress 与最后访问时间（幂等，不降级已完成） */
  start(lessonId, offeringId) { return client.post(`/lessons/${lessonId}/progress/start`, undefined, offeringConfig(offeringId)) },
  /** 显式完成课时（幂等） */
  complete(lessonId, offeringId) { return client.post(`/lessons/${lessonId}/progress/complete`, undefined, offeringConfig(offeringId)) },
  /** 撤回完成：completed → in_progress（幂等） */
  revert(lessonId, offeringId) { return client.post(`/lessons/${lessonId}/progress/revert`, undefined, offeringConfig(offeringId)) },
  /** 课程进度聚合：total/completed/percent/next_lesson_id/items */
  getCourse(courseId, offeringId) { return client.get(`/courses/${courseId}/progress`, offeringConfig(offeringId)) },
}
