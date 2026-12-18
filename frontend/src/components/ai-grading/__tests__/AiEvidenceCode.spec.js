import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import AiEvidenceCode from '../AiEvidenceCode.vue'

const CODE = 'def fill_scores(values):\n    valid = [x for x in values if x is not None]\n    mean = sum(valid) / len(valid)\n    return [mean if x is None else x for x in values]'
const LONG_CODE = Array.from({ length: 28 }, (_, index) => `line_${index + 1} = ${'value + '.repeat(index % 4)}${index + 1}`).join('\n')

describe('AiEvidenceCode 证据定位代码区', () => {
  it('渲染语言/身份/行号，高亮证据行并标出当前定位行', async () => {
    const wrapper = mount(AiEvidenceCode, {
      props: { code: CODE, languageLabel: 'Python', role: '第 1 次提交', highlightLines: [1, 3], activeLine: 2 },
    })
    expect(wrapper.get('.ec-lang').text()).toBe('Python')
    expect(wrapper.get('.ec-role').text()).toBe('第 1 次提交')
    expect(wrapper.findAll('.ec-line')).toHaveLength(4)
    expect(wrapper.findAll('.ec-line.is-evidence')).toHaveLength(2)
    expect(wrapper.get('.ec-line.is-active').text()).toContain('valid = [x for x in values')
    expect(wrapper.get('.ec-line.is-active').attributes('data-code-line')).toBe('2')

    await wrapper.setProps({ activeLine: 4 })
    await nextTick()
    expect(wrapper.get('.ec-line.is-active').attributes('data-code-line')).toBe('4')
    expect(wrapper.get('.ec-line.is-active').text()).toContain('return [mean')
    wrapper.vm.focusLine(99)
    expect(wrapper.get('.ec-line.is-active').attributes('data-code-line')).toBe('4')
  })

  it('每行是独立的块级行（28 行形成 28 个块级目标），行号一一对齐，不再横向排成一行', () => {
    const wrapper = mount(AiEvidenceCode, { props: { code: LONG_CODE, highlightLines: [13], activeLine: 13 } })
    const rows = wrapper.findAll('.ec-code > .ec-line')
    expect(rows).toHaveLength(28)
    expect(rows.every((row) => row.element.tagName === 'DIV')).toBe(true)
    expect(rows[12].text()).toContain('line_13')
    expect(rows[12].classes()).toContain('is-active')
    expect(rows[12].attributes('data-code-line')).toBe('13')
    const gutters = wrapper.findAll('.ec-gutter span')
    expect(gutters).toHaveLength(28)
    expect(gutters[12].text()).toBe('13')
    expect(wrapper.find('.ec-code pre').exists()).toBe(false)
    // 每行文本唯一对应自己的 source line，而不是整段代码挤在单个行盒里。
    expect(rows.every((row) => row.findAll('.ec-line-text').length === 1)).toBe(true)
    expect(new Set(rows.map((row) => row.attributes('data-code-line'))).size).toBe(28)
  })

  it('样式表回归：行元素必须是块级、行高与行号共用同一变量，且禁止 inline-block', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/ai-grading/AiEvidenceCode.vue'), 'utf8')
    expect(source).not.toMatch(/\.ec-line\s*\{[^}]*display:\s*inline-block/s)
    expect(source).toMatch(/\.ec-line\s*\{[^}]*display:\s*block/s)
    expect(source).toMatch(/--ec-line-h:\s*24\.7px/)
    expect(source).toMatch(/\.ec-gutter span\s*\{[^}]*height:\s*var\(--ec-line-h\)[^}]*line-height:\s*var\(--ec-line-h\)/s)
    expect(source).toMatch(/\.ec-line\s*\{[^}]*height:\s*var\(--ec-line-h\)[^}]*line-height:\s*var\(--ec-line-h\)/s)
    expect(source).toMatch(/\.ec-body\s*\{[^}]*overflow:\s*auto/s)
    expect(source).toMatch(/\.ec-canvas\s*\{[^}]*width:\s*max-content[^}]*min-width:\s*100%/s)
  })

  it('证据定位只纵向滚动代码视口到唯一目标行，不改变横向 scrollLeft、不跳 13 万像素', async () => {
    const wrapper = mount(AiEvidenceCode, { props: { code: LONG_CODE } })
    const scroller = wrapper.get('.ec-body').element
    const target = wrapper.get('[data-code-line="13"]').element
    const scrollTo = vi.fn()
    scroller.scrollTo = scrollTo
    scroller.scrollLeft = 0
    scroller.scrollTop = 100
    Object.defineProperty(scroller, 'clientHeight', { value: 200, configurable: true })
    scroller.getBoundingClientRect = () => ({ top: 0, height: 200, bottom: 200, left: 0, right: 500, width: 500 })
    target.getBoundingClientRect = () => ({ top: 340, height: 24.7, bottom: 364.7, left: 0, right: 300, width: 300 })

    wrapper.vm.focusLine(13)
    await nextTick()
    expect(scrollTo).toHaveBeenCalledTimes(1)
    expect(scrollTo).toHaveBeenCalledWith({ top: 352.35, behavior: 'smooth' })
    expect(scrollTo.mock.calls[0][0]).not.toHaveProperty('left')
    expect(scroller.scrollLeft).toBe(0)
  })

  it('没有自定义滚动实现时退化到 scrollIntoView，但仍只对齐目标块级行且 inline=nearest', async () => {
    const original = Element.prototype.scrollIntoView
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      const wrapper = mount(AiEvidenceCode, { props: { code: LONG_CODE } })
      const target = wrapper.get('[data-code-line="13"]').element
      wrapper.vm.focusLine(13)
      await nextTick()
      expect(scrollIntoView).toHaveBeenCalledTimes(1)
      expect(scrollIntoView.mock.instances[0]).toBe(target)
      expect(scrollIntoView).toHaveBeenCalledWith({ block: 'center', inline: 'nearest', behavior: 'smooth' })
    } finally {
      if (original === undefined) delete Element.prototype.scrollIntoView
      else Element.prototype.scrollIntoView = original
    }
  })

  it('复制学生代码走剪贴板，不修改代码内容', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const wrapper = mount(AiEvidenceCode, { props: { code: CODE } })
    await wrapper.get('.ec-copy').trigger('click')
    await Promise.resolve()
    expect(writeText).toHaveBeenCalledWith(CODE)
    expect(wrapper.text()).toContain('已复制')
  })
})
