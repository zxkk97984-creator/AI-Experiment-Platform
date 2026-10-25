import client from './client.js'

export const submissionsAPI = {
  unified(params) {
    return client.get('/submissions/unified', { params })
  },
  options() {
    return client.get('/submissions/unified/options')
  },
  getTeacherJudgeDetail(id) {
    return client.get(`/judge/submissions/${id}/teacher`)
  },
}
