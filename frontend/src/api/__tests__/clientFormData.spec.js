import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError } from 'axios'
import client from '../client.js'
import { assignmentsAPI } from '../assignments.js'
import { examsAPI } from '../exams.js'
import { coursesAPI } from '../courses.js'
import { accountAPI } from '../accountManagement.js'

const auth = vi.hoisted(() => ({ isAuthenticated: true, accessToken: 'first' }))
vi.mock('../../stores/auth.js', () => ({ useAuthStore: () => auth }))

// 只替换网络适配器，实际运行 Axios 请求拦截器和 transformRequest，避免仅 mock post 掩盖文件丢失。
const original = client.defaults.adapter
const accepted = async config => ({ config, data: {}, status: 200, headers: {} })
const csv = () => new File(['学号\nA003'], 'students.csv', { type: 'text/csv' })

beforeEach(() => {
  auth.accessToken = 'first'
  client.defaults.adapter = vi.fn(accepted)
})
afterEach(() => { client.defaults.adapter = original })

describe('上传请求编码', () => {
  it.each([
    ['作业', file => assignmentsAPI.importAudienceStudents(7, 'exclude', file), '/assignments/7/audience/import', 'exclude'],
    ['考试', file => examsAPI.importAudienceStudents(8, 'include', file), '/exams/8/audience/import', 'include'],
    ['课程', file => coursesAPI.importStudents(9, file), '/courses/9/students/import', undefined],
  ])('%s名单文件经过请求转换后仍是 FormData', async (_, send, url, kind) => {
    const file = csv()
    const { config } = await send(file)
    expect(config.url).toBe(url)
    expect(config.params?.kind).toBe(kind)
    expect(config.data).toBeInstanceOf(FormData)
    expect(config.data.get('file')).toBe(file)
    expect(config.headers.Authorization).toBe('Bearer first')
    expect(config.withCredentials).toBe(true)
  })

  it('保留显式 multipart 的其他表单字段和视频上传的选项', async () => {
    const form = new FormData()
    const file = csv()
    form.append('kind', 'students')
    form.append('file', file)
    const preview = await accountAPI.preview(form)
    expect(preview.config.data).toBe(form)
    expect(preview.config.data.get('kind')).toBe('students')
    const signal = new AbortController().signal
    const video = await coursesAPI.uploadLessonVideo(1, file, { signal })
    expect(video.config.data.get('file')).toBe(file)
    expect(video.config.signal).toBe(signal)
    expect(video.config.timeout).toBe(600000)
  })

  it('上传后普通 JSON 请求保持原有编码和认证设置', async () => {
    await coursesAPI.importStudents(3, csv())
    const payload = { title: '新标题', course_id: 7 }
    const { config } = await assignmentsAPI.create(payload)
    expect(config.data).toBe(JSON.stringify(payload))
    expect(config.headers.getContentType()).toBe('application/json')
    expect(config.headers.Authorization).toBe('Bearer first')
    expect(config.timeout).toBe(30000)
  })

  it('令牌已轮换时重试上传仍携带同一份文件', async () => {
    client.defaults.adapter.mockImplementationOnce(async config => {
      auth.accessToken = 'rotated'
      throw new AxiosError('expired', 'ERR_BAD_REQUEST', config, null, { status: 401, data: {} })
    })
    const file = csv()
    const { config } = await examsAPI.importAudienceStudents(7, 'include', file)
    expect(client.defaults.adapter).toHaveBeenCalledTimes(2)
    expect(config.headers.Authorization).toBe('Bearer rotated')
    expect(config.data).toBeInstanceOf(FormData)
    expect(config.data.get('file')).toBe(file)
  })

  it('保留名单校验错误且不自动重传', async () => {
    const detail = { code: 'CSV_INVALID', message: 'CSV 表头包含重复列名' }
    client.defaults.adapter.mockImplementationOnce(async config => {
      throw new AxiosError('invalid', 'ERR_BAD_REQUEST', config, null, { status: 422, data: { detail } })
    })
    await expect(assignmentsAPI.importAudienceStudents(7, 'include', csv()))
      .rejects.toMatchObject({ response: { status: 422, data: { detail } } })
    expect(client.defaults.adapter).toHaveBeenCalledTimes(1)
  })
})
