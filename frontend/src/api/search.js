import client from './client.js'

export const searchAPI = {
  global(q, config = {}) {
    return client.get('/search', { params: { q }, ...config })
  },
}
