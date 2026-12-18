import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ReviewConflictDialog from '../ReviewConflictDialog.vue'

const BASELINE = { score: null, feedback: '', revision: 3, reviewerName: '', reviewedAt: '', studentName: '赵晨曦', entryName: '列表与字典', attemptNumber: 1 }
const CURRENT = { score: 88.3, feedback: '请补上空输入判断，运行后再看结果。', review_revision: 4, reviewed_by_name: '李老师', reviewed_at: '2026-12-17T10:00:00Z' }
const DRAFT = { scoreText: '70', feedback: '请补全函数，并补充空列表的处理。', scoreChanged: true }

function mountDialog(props = {}) {
  return mount(ReviewConflictDialog, {
    props: {
      modelValue: true, baseline: BASELINE, current: CURRENT, currentRevision: 4,
      draft: DRAFT, submitting: false, ...props,
    },
    global: { stubs: { Teleport: true } },
  })
}

describe('ReviewConflictDialog（F04 409 冲突）', () => {
  it('三栏展示打开时/当前已生效/本页草稿，旧分 88.3 原样不取整，只有一个弹窗层', () => {
    const wrapper = mountDialog()
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('这份提交已有新评分')
    const rows = wrapper.findAll('tbody tr').map((row) => row.text())
    expect(rows).toHaveLength(3)
    expect(rows[0]).toContain('打开页面时')
    expect(rows[1]).toContain('当前已生效')
    expect(rows[1]).toContain('88.3')
    expect(rows[1]).toContain('李老师')
    expect(rows[1]).toContain('修订号 4')
    expect(rows[2]).toContain('本页草稿')
    expect(rows[2]).toContain('70')
    expect(rows[2]).toContain('请补全函数')
    expect(wrapper.text()).toContain('本页草稿已保留')
    expect(wrapper.text()).not.toContain('88.30')
  })

  it('复制本页评语只复制本地草稿反馈，不复制当前生效版本', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const wrapper = mountDialog()
    await wrapper.get('.sm-copy-feedback').trigger('click')
    await Promise.resolve()
    expect(writeText).toHaveBeenCalledWith('请补全函数，并补充空列表的处理。')
    expect(wrapper.text()).toContain('已复制本页评语')
  })

  it('采用当前版本与再次提交分开：再次提交必须在弹窗内二次明确确认', async () => {
    const wrapper = mountDialog()
    await wrapper.get('.sm-reconfirm-open').trigger('click')
    expect(wrapper.text()).toContain('确认基于最新版本重新评分？')
    expect(wrapper.text()).toContain('修订号 4')
    expect(wrapper.text()).toContain('李老师')
    expect(wrapper.emitted('reconfirm')).toBeUndefined()
    await wrapper.get('.sm-reconfirm-submit').trigger('click')
    expect(wrapper.emitted('reconfirm')).toHaveLength(1)

    await wrapper.findAll('button').find((b) => b.text().includes('返回核对')).trigger('click')
    await wrapper.findAll('button').find((b) => b.text().includes('采用当前版本')).trigger('click')
    expect(wrapper.emitted('adopt-current')).toHaveLength(1)
  })

  it('当前版本不可查看（失权）时明确提示，禁用采用当前与重新提交，仅允许保留/复制草稿', () => {
    const wrapper = mountDialog({ current: null, currentRevision: null, permissionLost: true })
    expect(wrapper.text()).toContain('不可查看')
    expect(wrapper.text()).toContain('你已无权查看这份提交的最新评分')
    expect(wrapper.findAll('tbody tr')[1].text()).toContain('不可查看')
    expect(wrapper.get('.sm-reconfirm-open').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('button').find((b) => b.text().includes('采用当前版本')).attributes('disabled')).toBeDefined()
    expect(wrapper.get('.sm-copy-feedback').attributes('disabled')).toBeUndefined()
  })

  it('读取当前版本中/读取失败时不放行重新提交', async () => {
    const loading = mountDialog({ current: null, currentRevision: null, loadingCurrent: true })
    expect(loading.text()).toContain('读取中…')
    expect(loading.get('.sm-reconfirm-open').attributes('disabled')).toBeDefined()
    const failed = mountDialog({ current: null, currentRevision: null, loadError: '无法读取当前生效版本，请检查网络后重试。' })
    expect(failed.text()).toContain('无法读取当前生效版本')
    expect(failed.get('.sm-reconfirm-open').attributes('disabled')).toBeDefined()
  })
})
