import client from './client.js'

export const administrativeAPI = {
  listMajors: params => client.get('/majors', { params }),
  createMajor: data => client.post('/majors', data),
  updateMajor: (id, data) => client.patch(`/majors/${id}`, data),
  listClasses: params => client.get('/administrative-classes', { params }),
  createClass: data => client.post('/administrative-classes', data),
  updateClass: (id, data) => client.patch(`/administrative-classes/${id}`, data),
  listStudents: (id, params) => client.get(`/administrative-classes/${id}/students`, { params }),
  addStudents: (id, data) => client.post(`/administrative-classes/${id}/students`, data),
  removeStudent: (id, studentId, reason) => client.delete(`/administrative-classes/${id}/students/${studentId}`, { params: { reason } }),
  transferStudents: (id, data) => client.post(`/administrative-classes/${id}/transfer`, data),
  migrationInventory: params => client.get('/administrative-class-migrations', { params }),
  previewMigration: data => client.post('/administrative-class-migrations/preview', data),
  confirmMigration: data => client.post('/administrative-class-migrations/confirm', data),
}

export async function allAdministrativeClasses(params = {}) {
  const items = []
  for (let page = 1; ; page++) {
    const { data } = await administrativeAPI.listClasses({ ...params, page, page_size: 100 })
    items.push(...data.items)
    if (items.length >= data.total || !data.items.length) return items
  }
}
