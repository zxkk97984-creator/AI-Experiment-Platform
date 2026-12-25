/**
 * E02 / E10 创建考试弹窗契约：
 * TeacherDialog 单层 + TeacherSelect 两行识别（无嵌套课程弹窗/手输 ID）+ TeacherDateTimeField；
 * 动态字段名/示例、短窗口解释与三种纠正方式、失败保留、提交防重入、键盘/直接输入/月切换/时区。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import ExamCreateDialog from '../ExamCreateDialog.vue'
import TeacherDateTimeField from '../../ui/TeacherDateTimeField.vue'
import { fromTeachingLocal } from '../../../../utils/teacherTime.js'

const courses = [
  { id: 2, title: 'Python 程序设计' },
  { id: 9, title: '深度学习' },
]
const offerings = [
  { id: 7, course_id: 2, status: 'active', term_name: '2026 秋季', class_name: '大数据合班', code: 'DEMO-1' },
  { id: 8, course_id: 9, status: 'active', term_name: '2026 秋季', class_name: '平行班 B', code: 'DEMO-2' },
]
let wrapper = null
function mountDialog(props = {}) {
  wrapper = mount(ExamCreateDialog, {
    attachTo: document.body,
    props: { open: true, courses, offerings, ...props },
    global: { stubs: { Teleport: true } },
  })
  return wrapper
}
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
  document.body.style.overflow = ''
})

async function openCourseMenu() {
  await nextTick()
  await flushPromises()
  await nextTick()
  wrapper.get('[data-testid="exam-course"] button.ta-input').element.click()
  await nextTick()
  await flushPromises()
}
async function pickCourse(text) {
  await openCourseMenu()
  const option = wrapper.findAll('.ta-select-option').find(node => node.text().includes(text))
  expect(option, `课程选项应包含 ${text}`).toBeTruthy()
  await option.trigger('click')
}
async function typeDate(id, text) {
  const input = wrapper.get(`#${id}`)
  await input.setValue(text)
  await input.trigger('keydown', { key: 'Enter' })
  await nextTick()
}
async function fillValidBase({ start = '2026-12-18 09:00', end = '2026-12-18 10:00', duration = '60' } = {}) {
  await wrapper.get('#exam-create-title').setValue('单元随测 · 函数边界')
  await pickCourse('大数据合班')
  await typeDate('exam-create-start', start)
  await typeDate('exam-create-end', end)
  await wrapper.get('#exam-create-duration').setValue(duration)
  await nextTick()
}

describe('ExamCreateDialog 创建考试（E02/E10）', () => {
  it('open 为 false 时不渲染；重新打开会重置表单', async () => {
    wrapper = mount(ExamCreateDialog, { props: { open: false, courses, offerings }, global: { stubs: { Teleport: true } } })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await wrapper.setProps({ open: true })
    await wrapper.get('#exam-create-title').setValue('草稿标题')
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    expect(wrapper.get('#exam-create-title').element.value).toBe('')
  })

  it('用 TeacherSelect 两行识别课程与教学班，不出现嵌套课程弹窗或手输 ID 输入框', async () => {
    mountDialog()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.find('.course-picker-panel').exists()).toBe(false)
    expect(wrapper.find('.course-id-input').exists()).toBe(false)
    expect(wrapper.find('.course-item').exists()).toBe(false)
    await wrapper.get('#exam-create-title').setValue('课程识别测试')
    await flushPromises()
    await openCourseMenu()
    const options = wrapper.findAll('.ta-select-option').map(node => node.text())
    expect(options[0]).toContain('Python 程序设计 / 大数据合班 · DEMO-1')
    expect(options[0]).toContain('2026 秋季 · 教学班')
    expect(options[1]).toContain('深度学习 / 平行班 B · DEMO-2')
    // 共享课程模板兜底仍保留，带课程编号说明
    expect(options.some(text => text.includes('课程 2 · 共享课程模板'))).toBe(true)
    expect(wrapper.find('input[placeholder="输入课程 ID"]').exists()).toBe(false)
  })

  it('标题为空时失焦不插入错误、不引起布局位移；首次点击课程与教学班直接打开选项', async () => {
    mountDialog()
    const title = wrapper.get('#exam-create-title')
    await title.trigger('focus')
    await title.trigger('blur')
    await nextTick()
    expect(wrapper.find('.ta-error').exists()).toBe(false)
    expect(title.attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.text()).not.toContain('请输入考试名称')
    // 输入后又删空（?create=1 的常见首屏操作）再失焦，同样不能在下方插入错误文本
    await title.setValue('')
    await title.trigger('blur')
    await flushPromises()
    expect(wrapper.find('.ta-error').exists()).toBe(false)
    await openCourseMenu()
    expect(wrapper.findAll('.ta-select-option').length).toBeGreaterThan(0)
    expect(wrapper.get('.ta-dialog').text()).toContain('Python 程序设计 / 大数据合班 · DEMO-1')
    expect(wrapper.find('.ta-error').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('请输入考试名称')
  })

  it('选择教学班后提交完整规范化载荷（含 offering_id 与带偏移量的 ISO 时间）', async () => {
    mountDialog()
    await fillValidBase()
    await wrapper.get('[data-testid="shuffle-questions"]').setValue(true)
    await wrapper.get('[data-testid="exam-kind"]').setValue('midterm')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')).toHaveLength(1)
    expect(wrapper.emitted('save')[0][0]).toEqual({
      title: '单元随测 · 函数边界',
      course_id: 2,
      offering_id: 7,
      duration_minutes: 60,
      start_at: fromTeachingLocal('2026-12-18 09:00', 'Asia/Shanghai'),
      end_at: fromTeachingLocal('2026-12-18 10:00', 'Asia/Shanghai'),
      exam_kind: 'midterm',
      timing_mode: 'unified',
      shuffle_questions: true,
      shuffle_options: false,
    })
  })

  it('选择共享课程模板时不带 offering_id；未填必填项时按钮禁用并显示字段错误', async () => {
    mountDialog()
    expect(wrapper.get('[data-action="save-exam"]').attributes('disabled')).toBeDefined()
    await wrapper.get('#exam-create-title').setValue('课程共享考试')
    await pickCourse('共享课程模板')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')[0][0]).toMatchObject({ course_id: 2, title: '课程共享考试' })
    expect(wrapper.emitted('save')[0][0]).not.toHaveProperty('offering_id')
    expect(wrapper.emitted('save')[0][0]).toMatchObject({
      start_at: null, end_at: null, duration_minutes: 60, exam_kind: 'quiz', timing_mode: 'unified',
      shuffle_questions: false, shuffle_options: false,
    })
  })

  it('短窗口：09:00–09:15 + 60 分钟显示最早入场可用 15 分钟与 09:10 入场仅剩 5 分钟', async () => {
    mountDialog()
    await fillValidBase({ start: '2026-12-18 09:00', end: '2026-12-18 09:15', duration: '60' })
    const warning = wrapper.get('[data-testid="short-window-warning"]')
    expect(warning.text()).toContain('考试窗口只有 15 分钟')
    expect(warning.text()).toContain('09:10 入场的学生仅剩 5 分钟')
    expect(warning.text()).toContain('准时入场最多可用 15 分钟')
    expect(warning.text()).toContain('设定时长 60 分钟')
    expect(wrapper.text()).toContain('个人交卷时间 = min（入场时间 + 60 分钟，统一收卷时间）')
  })

  it('短窗口纠正一：改为窗口分钟数，字段与警告同步更新', async () => {
    mountDialog()
    await fillValidBase({ end: '2026-12-18 09:15', duration: '60' })
    await wrapper.get('[data-testid="shorten-duration"]').trigger('click')
    expect(wrapper.get('#exam-create-duration').element.value).toBe('15')
    expect(wrapper.find('[data-testid="short-window-warning"]').exists()).toBe(false)
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')[0][0]).toMatchObject({ duration_minutes: 15 })
  })

  it('短窗口纠正二：延后收卷到开始+时长，示例与提交时间同步', async () => {
    mountDialog()
    await fillValidBase({ end: '2026-12-18 09:15', duration: '60' })
    expect(wrapper.get('[data-testid="extend-window"]').text()).toContain('10:00')
    await wrapper.get('[data-testid="extend-window"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="short-window-warning"]').exists()).toBe(false)
    expect(wrapper.get('#exam-create-end').element.value).toBe('2026-12-18 10:00')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')[0][0]).toMatchObject({
      duration_minutes: 60, end_at: fromTeachingLocal('2026-12-18 10:00', 'Asia/Shanghai'),
    })
  })

  it('短窗口纠正三：明确保留短窗口后可提交；再改时间需重新确认', async () => {
    mountDialog()
    await fillValidBase({ end: '2026-12-18 09:15', duration: '60' })
    await wrapper.get('[data-testid="keep-short"]').trigger('click')
    expect(wrapper.find('[data-testid="short-window-warning"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="short-window-kept"]').text()).toContain('已确认保留短窗口')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')[0][0]).toMatchObject({
      duration_minutes: 60, end_at: fromTeachingLocal('2026-12-18 09:15', 'Asia/Shanghai'),
    })
    await typeDate('exam-create-end', '2026-12-18 09:20')
    expect(wrapper.find('[data-testid="short-window-warning"]').exists()).toBe(true)
  })

  it('时间模式切换：字段名改为最晚入场时间、示例与帮助动态变化，入场计时不报短窗口', async () => {
    mountDialog()
    await fillValidBase({ end: '2026-12-18 09:15', duration: '60' })
    expect(wrapper.get('label[for="exam-create-end"]').text()).toBe('统一收卷时间')
    await wrapper.get('#exam-create-timing').setValue('per_student')
    await nextTick()
    expect(wrapper.get('label[for="exam-create-end"]').text()).toBe('最晚入场时间')
    expect(wrapper.get('#exam-create-end').attributes('aria-label')).toBe('最晚入场时间')
    expect(wrapper.find('[data-testid="short-window-warning"]').exists()).toBe(false)
    const text = wrapper.text()
    expect(text).toContain('均可获得完整 60 分钟')
    expect(text).toContain('交卷时间不会被最晚入场时间提前')
    expect(text).toContain('仍可完整作答 60 分钟')
    await wrapper.get('#exam-create-timing').setValue('unified')
    await nextTick()
    expect(wrapper.get('label[for="exam-create-end"]').text()).toBe('统一收卷时间')
    expect(wrapper.find('[data-testid="short-window-warning"]').exists()).toBe(true)
  })

  it('结束时间早于开始时间时字段旁报错并禁止提交', async () => {
    const scrollSpy = vi.fn()
    Element.prototype.scrollIntoView = scrollSpy
    mountDialog()
    await wrapper.get('#exam-create-title').setValue('倒序时间')
    await pickCourse('大数据合班')
    await typeDate('exam-create-start', '2026-12-18 10:00')
    await typeDate('exam-create-end', '2026-12-18 09:00')
    await nextTick()
    const inlineError = wrapper.get('[data-testid="exam-time-error"]')
    expect(inlineError.text()).toContain('统一收卷时间必须晚于开始时间')
    expect(wrapper.get('[data-field="end"]').element.contains(inlineError.element)).toBe(true)
    expect(scrollSpy).toHaveBeenCalled()
    const footerCue = wrapper.get('[data-testid="create-footer-error"]')
    expect(footerCue.text()).toContain('统一收卷时间必须晚于开始时间')
    await footerCue.trigger('click')
    expect(document.activeElement).toBe(wrapper.get('#exam-create-end').element)
    expect(wrapper.get('[data-action="save-exam"]').attributes('disabled')).toBeDefined()
    await wrapper.get('#exam-create-form').trigger('submit')
    await nextTick()
    expect(document.activeElement).toBe(wrapper.get('#exam-create-end').element)
    expect(wrapper.emitted('save')).toBeUndefined()
  })

  it('提交中不可重入、不可关闭；服务端失败信息保留在表单顶部', async () => {
    mountDialog({ saving: true, error: '服务端校验失败：请稍后重试' })
    expect(wrapper.get('[data-action="save-exam"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-action="save-exam"]').text()).toContain('正在创建')
    expect(wrapper.get('.ta-dialog-close').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[role="alert"]').text()).toContain('服务端校验失败')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')).toBeUndefined()
    await wrapper.get('.ta-dialog-close').trigger('click')
    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('取消按钮上抛 close；空可选课程时提示且禁用提交', async () => {
    mountDialog({ courses: [], offerings: [] })
    expect(wrapper.text()).toContain('暂无可用的课程或教学班')
    expect(wrapper.get('[data-testid="exam-course"] button').attributes('disabled')).toBeDefined()
    await wrapper.findAll('.ta-dialog-foot button').find(node => node.text() === '取消').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('E10：日期弹层附着输入框，周一为首列，2026-12-18 是星期五，日期与时分同显并标注教学时区', async () => {
    mountDialog()
    await typeDate('exam-create-start', '2026-12-18 09:00')
    expect(wrapper.get('#exam-create-start').element.value).toBe('2026-12-18 09:00')
    expect(wrapper.text()).toContain('教学时区：Asia/Shanghai')
    await wrapper.get('[data-testid="exam-create-start-field"] .ta-date-control button[aria-label="打开日期选择器"]').trigger('click')
    await flushPromises()
    const popover = wrapper.get('.ta-date-popover')
    expect(popover.text()).toContain('2026 年 12 月')
    expect(popover.findAll('.ta-date-week span').map(node => node.text())).toEqual(['一', '二', '三', '四', '五', '六', '日'])
    expect(popover.get('[data-day="2026-12-18"]').attributes('aria-label')).toContain('星期五')
    expect(popover.get('[data-day="2026-12-14"]').attributes('aria-label')).toContain('星期一')
    expect(popover.get('[data-day="2026-12-18"]').classes()).toContain('is-selected')
    const timeInput = popover.get('input[type="time"]')
    expect(timeInput.element.value).toBe('09:00')
    expect(wrapper.get('#exam-create-start').element.value).toBe('2026-12-18 09:00')
  })

  it('E10 初始焦点（真实浮层）：优先选中日期 2026-12-18，不停留在上月的 11-30 外月日期', async () => {
    // 用真实 Teleport 目标复测共用基础件，避免 Teleport stub 的首个 tick ref 时序差异
    document.body.innerHTML = '<div id="teacher-overlay-root"></div>'
    const field = mount(TeacherDateTimeField, {
      attachTo: document.body,
      props: { id: 'focus-date', modelValue: fromTeachingLocal('2026-12-18 09:00', 'Asia/Shanghai') },
      global: { stubs: { Teleport: false } },
    })
    await nextTick()
    field.get('button[aria-label="打开日期选择器"]').element.click()
    await flushPromises()
    await nextTick()
    await flushPromises()
    const popover = document.querySelector('.ta-date-popover')
    expect(popover).toBeTruthy()
    expect(popover.textContent).toContain('2026 年 12 月')
    const selected = popover.querySelector('[data-day="2026-12-18"]')
    const outside = popover.querySelector('[data-day="2026-11-30"]')
    expect(selected.classList.contains('is-selected')).toBe(true)
    expect(outside.classList.contains('is-outside')).toBe(true)
    // 初始焦点必须在选中的 12-18；即使本月没有选中日期也应落在今天/本月，而不是外月
    expect(document.activeElement).toBe(selected)
    expect(document.activeElement).not.toBe(outside)
    field.unmount()
  })

  it('E10：月份前后切换、键盘方向键移动日期焦点、选择后确定写回带偏移量 ISO 时间', async () => {
    mountDialog()
    await typeDate('exam-create-start', '2026-12-18 09:00')
    await wrapper.get('[data-testid="exam-create-start-field"] .ta-date-control button[aria-label="打开日期选择器"]').trigger('click')
    await nextTick()
    const pop = () => wrapper.get('.ta-date-popover')
    expect(pop().text()).toContain('2026 年 12 月')
    await pop().get('button[aria-label="下个月"]').trigger('click')
    await flushPromises()
    expect(pop().text()).toContain('2027 年 1 月')
    await pop().get('button[aria-label="上个月"]').trigger('click')
    await flushPromises()
    await pop().get('button[aria-label="上个月"]').trigger('click')
    await flushPromises()
    expect(pop().text()).toContain('2026 年 11 月')
    await pop().get('button[aria-label="下个月"]').trigger('click')
    await flushPromises()
    expect(pop().text()).toContain('2026 年 12 月')
    await pop().get('[data-day="2026-12-18"]').trigger('keydown', { key: 'ArrowRight' })
    await flushPromises()
    const moved = pop().get('[data-day="2026-12-19"]')
    expect(moved.classes()).toContain('is-selected')
    expect(document.activeElement).toBe(moved.element)
    await pop().get('[data-day="2026-12-20"]').trigger('click')
    await pop().get('input[type="time"]').setValue('14:05')
    const confirm = pop().findAll('button').find(node => node.text() === '确定')
    await confirm.trigger('click')
    await nextTick()
    expect(wrapper.emitted('save')).toBeUndefined()
    // 模型通过 v-model 写回：再次提交即可看到该时间
    await wrapper.get('#exam-create-title').setValue('日期键盘测试')
    await pickCourse('大数据合班')
    await wrapper.get('#exam-create-duration').setValue('60')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')[0][0].start_at).toBe(fromTeachingLocal('2026-12-20 14:05', 'Asia/Shanghai'))
    expect(wrapper.get('#exam-create-start').element.value).toBe('2026-12-20 14:05')
    expect(wrapper.find('.ta-date-popover').exists()).toBe(false)
  })

  it('E10：可直接键入并 Enter 提交，非法日期保留文字并给出字段错误，清空后可提交 null', async () => {
    mountDialog()
    const input = wrapper.get('#exam-create-start')
    await input.setValue('2026-02-31 18:00')
    await input.trigger('keydown', { key: 'Enter' })
    expect(input.element.value).toBe('2026-02-31 18:00')
    expect(wrapper.text()).toContain('有效日期和时间')
    await input.setValue('2026-12-18 09:00')
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.find('#exam-create-start').element.value).toBe('2026-12-18 09:00')
    expect(wrapper.text()).not.toContain('有效日期和时间')
    await wrapper.get('[data-testid="exam-create-start-field"] .ta-date-control button[aria-label="清空时间"]').trigger('click')
    expect(wrapper.get('#exam-create-start').element.value).toBe('')
    await wrapper.get('#exam-create-title').setValue('可清空时间')
    await pickCourse('大数据合班')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(wrapper.emitted('save')[0][0].start_at).toBeNull()
  })
})


it('同名课程和平行班可区分，关闭学期和失去写权限的教学班不允许选择', async () => {
  mountDialog({
    courses: [
      { id: 2, code: 'CS-A', title: '同名 Python', teacher_name: '赵老师' },
      { id: 9, code: 'CS-B', title: '同名 Python', can_write_template: false },
    ],
    offerings: [
      { id: 71, course_id: 2, course_code: 'CS-A', code: 'A1', class_name: '平行班', term_name: '秋季', student_count: 12, status: 'active', can_write: true },
      { id: 72, course_id: 2, course_code: 'CS-A', code: 'A2', class_name: '平行班', term_name: '秋季', student_count: 9, status: 'active', can_write: true },
      { id: 91, course_id: 9, course_code: 'CS-B', code: 'B1', class_name: '平行班', term_name: '旧春季', status: 'active', term_status: 'closed', read_only: true, can_write: false },
      { id: 92, course_id: 9, course_code: 'CS-B', code: 'B2', class_name: '平行班', term_name: '秋季', status: 'active', can_write: false },
    ],
  })
  await openCourseMenu()
  const option = code => wrapper.findAll('.ta-select-option').find(row => row.text().includes(code))
  expect(option('A1').text()).toContain('CS-A')
  expect(option('A1').text()).toContain('12 人')
  expect(option('A2').text()).toContain('9 人')
  expect(option('B1').text()).toContain('学期已关闭')
  expect(option('B1').element.disabled).toBe(true)
  expect(option('B2').element.disabled).toBe(true)
  const readOnlyTemplate = option('课程编号 CS-B')
  expect(readOnlyTemplate.element.disabled).toBe(true)
  expect(readOnlyTemplate.text()).toContain('仅课程负责人可编辑')
  await option('A2').trigger('click')
  expect(wrapper.get('[data-testid="exam-course"] button.ta-input').text()).toContain('A2')
})
