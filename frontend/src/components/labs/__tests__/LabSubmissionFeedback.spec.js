import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { labsAPI } from '../../../api/labs.js'
import LabSubmissionFeedback from '../LabSubmissionFeedback.vue'

vi.mock('../../../api/labs.js', () => ({ labsAPI: { getSubmission: vi.fn(), appeal: vi.fn() } }))
let wrapper

async function load(readOnly, detail = {}) {
  labsAPI.getSubmission.mockResolvedValue({ data: {
    enabled: true, grade: { total: 0, feedback: '已核对' }, ...detail,
  } })
  wrapper = mount(LabSubmissionFeedback, { props: { submissionId: 7, readOnly } })
  await flushPromises()
}

describe('学生的历史实验评测', () => {
  beforeEach(() => { vi.resetAllMocks(); setActivePinia(createPinia()) })
  afterEach(() => wrapper?.unmount())

  it('keeps the published result but hides new requests in a read-only class', async () => {
    await load(true)
    expect(wrapper.text()).toContain('0 / 100')
    expect(wrapper.text()).toContain('已核对')
    expect(wrapper.text()).toContain('只读')
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it('retains the existing request after archiving', async () => {
    await load(true, { review_requested: true, review_reason: '需要复核' })
    expect(wrapper.text()).toContain('需要复核')
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it('submits the reason if the class is open', async () => {
    await load(false)
    await wrapper.get('textarea').setValue('请核对评分依据')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(labsAPI.appeal).toHaveBeenCalledWith(7, '请核对评分依据')
  })
})
