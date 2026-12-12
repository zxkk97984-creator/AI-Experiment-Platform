import client from './client.js'

export const dashboardAPI = {
  student(params) {
    return client.get('/dashboard/student', { params })
  },
  teacher() {
    return client.get('/dashboard/teacher')
  },
  teacherCounts() {
    return client.get('/dashboard/teacher/counts')
  },
}
