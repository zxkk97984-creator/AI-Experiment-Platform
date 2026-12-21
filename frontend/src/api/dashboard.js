import client from './client.js'

export const dashboardAPI = {
  student(params) {
    return client.get('/dashboard/student', { params })
  },
  teacher(params) {
    return client.get('/dashboard/teacher', { params })
  },
  teacherCounts(params) {
    return client.get('/dashboard/teacher/counts', { params })
  },
}
