import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const { academics, exams, offerings } = vi.hoisted(() => ({
  academics: {
    listTerms: vi.fn(),
    createTerm: vi.fn(),
    updateTerm: vi.fn(),
    closeTerm: vi.fn(),
    reopenTerm: vi.fn(),
  },
  exams: { list: vi.fn() },
  offerings: { options: vi.fn() },
}))

vi.mock('../../../api/academics.js', () => ({ academicsAPI: academics }))
vi.mock('../../../api/exams.js', () => ({ examsAPI: exams }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: offerings }))

import AcademicTermsPanel from '../AcademicTermsPanel.vue'

const wrappers = []
const terms = [
  { id: 3, code: '2027-SPRING', name: '2027 年春季学期', start_date: '2027-02-22', end_date: '2027-07-09', status: 'planned' },
  { id: 2, code: '2026-FALL', name: '2026 年秋季学期', start_date: '2026-09-01', end_date: '2027-01-30', status: 'active' },
  { id: 1, code: '2026-SPRING', name: '2026 年春季学期', start_date: '2026-02-23', end_date: '2026-07-10', status: 'closed' },
]

const RouterLinkStub = {
  props: ['to'],
  template: '<a :data-to="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>',
}

async function mountPanel() {
  const wrapper = mount(AcademicTermsPanel, {
    attachTo: document.body,
    global: {
      stubs: {
        AppIcon: true,
        RouterLink: RouterLinkStub,
      },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.resetAllMocks()
  academics.listTerms.mockResolvedValue({ data: { items: terms, total: terms.length } })
  exams.list.mockResolvedValue({ data: { items: [], total: 0 } })
  offerings.options.mockResolvedValue({ data: { items: [] } })
})

afterEach(() => {
  wrappers.splice(0).forEach(w => w.unmount())
})

describe('学期管理面板（AD17–AD18）', () => {
  it('新建学期校验结束日期不得早于开始日期；重新开启需填写原因', async () => {
    const wrapper = await mountPanel()
    expect(wrapper.text()).toContain('计划中')
    expect(wrapper.text()).toContain('进行中')
    expect(wrapper.text()).toContain('已关闭')

    await wrapper.findAll('button').find(b => b.text().includes('新建学期')).trigger('click')
    await flushPromises()
    const body = () => document.body.querySelector('[role="dialog"]')
    const dialog = () => body()
    const setVal = (sel, val) => {
      const el = dialog().querySelector(sel)
      el.value = val
      el.dispatchEvent(new Event('input', { bubbles: true }))
      el.dispatchEvent(new Event('change', { bubbles: true }))
    }
    setVal('input[id$="-code"]', '2027-FALL')
    setVal('input[id$="-name"]', '2027 秋')
    setVal('input[id$="-start"]', '2027-09-10')
    setVal('input[id$="-end"]', '2027-09-01')
    await flushPromises()
    expect(dialog().querySelector('[role="alert"]')?.textContent).toContain('结束日期不能早于开始日期')
    const createBtn = [...dialog().querySelectorAll('button')].find(b => b.textContent.trim() === '确认创建')
    expect(createBtn.disabled).toBe(true)
    dialog().querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(academics.createTerm).not.toHaveBeenCalled()
    ;[...dialog().querySelectorAll('button')].find(b => b.textContent.trim() === '取消').click()
    await flushPromises()

    // 重新开启已关闭学期
    academics.reopenTerm.mockResolvedValueOnce({ data: { ...terms[2], status: 'active' } })
    await wrapper.findAll('tbody tr')[2].findAll('button').find(b => b.text() === '重新开启').trigger('click')
    await flushPromises()
    const confirmBtn = () => [...dialog().querySelectorAll('button')].find(b => b.textContent.trim() === '确认重新开启')
    expect(confirmBtn().disabled).toBe(true)
    setVal('input[id$="-reason"]', '  补录成绩  ')
    await flushPromises()
    expect(confirmBtn().disabled).toBe(false)
    dialog().querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(academics.reopenTerm).toHaveBeenCalledWith(1, { reason: '补录成绩' })
  })

  it('关闭学期被未收卷考试拦截时保留上下文并提供 /admin 可达链接', async () => {
    academics.closeTerm.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { code: 'EXAMS_IN_PROGRESS', message: '仍有考试未收卷，请先完成收卷后再关闭或归档' } } },
    })
    offerings.options.mockResolvedValueOnce({
      data: { items: [{ id: 10, academic_term_id: 2, class_name: '大数据合班' }] },
    })
    exams.list.mockResolvedValueOnce({
      data: { items: [{ id: 42, title: '随堂测验 · 函数与列表', offering_id: 10, end_at: '2026-12-18T14:09:00Z' }], total: 1 },
    })

    const wrapper = await mountPanel()
    await wrapper.findAll('tbody tr')[1].findAll('button').find(b => b.text() === '关闭学期').trigger('click')
    await flushPromises()
    const getDialog = () => document.body.querySelector('[role="dialog"]')
    getDialog().querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()

    const dialog = getDialog()
    expect(dialog.textContent).toContain('当前学期还不能关闭')
    expect(dialog.textContent).toContain('2026 年秋季学期')
    expect(dialog.textContent).toContain('随堂测验 · 函数与列表')
    expect(dialog.textContent).toContain('大数据合班')
    const closeSubmit = [...dialog.querySelectorAll('button')].find(b => b.textContent.trim() === '关闭学期')
    expect(closeSubmit.disabled).toBe(true)

    const links = [...dialog.querySelectorAll('a')].map(a => a.getAttribute('data-to'))
    expect(links).toContain('/admin/exams/42/grades')
    expect(links.some(href => href.includes('/admin/exams'))).toBe(true)
    expect(links.some(href => href.includes('/teacher') || href.includes('proctor'))).toBe(false)
  })
})
