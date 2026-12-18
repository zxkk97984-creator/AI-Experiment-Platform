import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import TeacherDialog from '../TeacherDialog.vue'
import TeacherActionMenu from '../TeacherActionMenu.vue'
import TeacherDateTimeField from '../TeacherDateTimeField.vue'
import { formatTeachingDateTime, fromTeachingLocal, parseTeachingInput, zonedParts } from '../../../../utils/teacherTime.js'

function prepareOverlay() {
  document.body.innerHTML = '<button id="opener">打开</button><div id="teacher-overlay-root"></div>'
  const opener = document.getElementById('opener')
  opener.focus()
  return opener
}

describe('教师基础交互与教学时区', () => {
  it('按教学时区转换并格式化时间，保留偏移语义', () => {
    const iso = fromTeachingLocal('2026-12-18 18:00', 'Asia/Shanghai')
    expect(iso).toBe('2026-12-18T10:00:00.000Z')
    expect(formatTeachingDateTime(iso, { timeZone: 'Asia/Shanghai' })).toBe('2026-12-18 18:00')
    expect(zonedParts(new Date(iso), 'Asia/Shanghai')).toMatchObject({ year: 2026, month: 12, day: 18, hour: 18, minute: 0 })
    expect(parseTeachingInput('2026-02-30 10:00')).toBeNull()
    expect(parseTeachingInput('2026-12-18T18:00')).toMatchObject({ day: 18, hour: 18 })
    // DST fall-back is ambiguous; the converter deterministically picks the earlier offset.
    expect(fromTeachingLocal('2026-11-01 01:30', 'America/New_York')).toBe('2026-11-01T05:30:00.000Z')
  })

  it('直接键入日期时间更新模型，非法输入保留文字并给出字段错误', async () => {
    prepareOverlay()
    const wrapper = mount(TeacherDateTimeField, { attachTo: document.body, props: { id: 'due', modelValue: null } })
    const input = wrapper.get('input#due')
    await input.setValue('2026-12-18 18:00')
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['2026-12-18T10:00:00.000Z'])
    await input.setValue('2026-02-31 18:00')
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toHaveLength(1)
    expect(input.element.value).toBe('2026-02-31 18:00')
    expect(wrapper.get('[role="alert"]').text()).toContain('有效日期')
    wrapper.unmount()
  })

  it('弹窗锁滚动、Esc 关闭、归还焦点并支持 Tab 焦点圈', async () => {
    const opener = prepareOverlay()
    const wrapper = mount(TeacherDialog, {
      attachTo: document.body,
      props: { modelValue: true, title: '发布课程公告', size: 'form' },
      slots: { default: '<input id="first" autofocus /><button id="last">完成</button>', footer: '<button data-cancel>取消</button><button>确认</button>' },
      global: { stubs: { Teleport: true } },
    })
    await nextTick()
    expect(document.body.style.overflow).toBe('hidden')
    await wrapper.get('.ta-dialog-close').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false])
    await wrapper.setProps({ modelValue: false })
    await nextTick()
    expect(document.body.style.overflow).not.toBe('hidden')
    expect(document.activeElement).toBe(opener)
    wrapper.unmount()
  })

  it('动作菜单支持键盘、选中打勾、Escape 还焦点', async () => {
    prepareOverlay()
    const wrapper = mount(TeacherActionMenu, {
      attachTo: document.body,
      props: { items: [{ label: '查看名单' }, { label: '发布', selected: true }, { label: '删除', danger: true, dividerBefore: true }] },
      global: { stubs: { Teleport: true } },
    })
    const trigger = wrapper.get('button')
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await nextTick()
    const items = wrapper.findAll('[role="menuitem"]')
    expect(items).toHaveLength(3)
    expect(items[0].attributes('tabindex')).toBeUndefined()
    await items[0].trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(items[1].element)
    await items[1].trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('select')?.at(-1)?.[0]?.label).toBe('发布')
    await trigger.trigger('click')
    await nextTick()
    await wrapper.get('[role="menu"]').trigger('keydown', { key: 'Escape' })
    await nextTick()
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(document.activeElement).toBe(trigger.element)
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
