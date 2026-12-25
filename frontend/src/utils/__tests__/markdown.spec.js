import { describe, expect, it } from 'vitest'
import { marked } from 'marked'
import { sanitizeHtml } from '../sanitize.js'
import { renderMarkdown } from '../markdown.js'

describe('renderMarkdown 安全渲染与跨端一致性 (S02 / T11)', () => {
  it('空值与非字符串安全返回空字符串', () => {
    expect(renderMarkdown('')).toBe('')
    expect(renderMarkdown('   \n\t  ')).toBe('')
    expect(renderMarkdown(null)).toBe('')
    expect(renderMarkdown(undefined)).toBe('')
    expect(renderMarkdown(123)).toBe('')
  })

  it('正确渲染标题、段落、列表、行内代码、代码块与换行，不暴露原始 Markdown 语法', () => {
    const md = [
      '## 课程简介',
      '',
      '本课程围绕 **概率论** 与 `numpy.random` 展开。',
      '',
      '- 目标一：掌握随机变量模拟',
      '- 目标二：完成参数估计实验',
      '',
      '第一行说明  ',
      '第二行硬换行',
      '',
      '```python',
      'def estimate_mean(samples):',
      '    return sum(samples) / len(samples)',
      '```',
    ].join('\n')

    const html = renderMarkdown(md)
    expect(html).toContain('<h2>课程简介</h2>')
    expect(html).toContain('<strong>概率论</strong>')
    expect(html).toContain('<code>numpy.random</code>')
    expect(html).toContain('<ul>')
    expect(html).toContain('<li>目标一：掌握随机变量模拟</li>')
    expect(html).toContain('<br')
    expect(html).toContain('<pre><code class="language-python">')
    expect(html).toContain('def estimate_mean(samples):')
    expect(html).not.toContain('## 课程简介')
    expect(html).not.toContain('```')
  })

  it('过滤恶意 script、onerror 事件属性、svg onload 与 javascript: 协议链接', () => {
    const xss = [
      '## 题目说明',
      '',
      '<script>window.__xss = 1; alert("xss")</script>',
      '',
      '<img src="x" onerror="alert(1)" alt="pic">',
      '',
      '<svg onload="alert(2)"></svg>',
      '',
      '[危险链接](javascript:alert(3))',
      '',
      '<a href="javascript:alert(4)">原始危险链接</a>',
      '',
      '<a href="https://example.com" target="_blank">安全外链</a>',
    ].join('\n')

    const html = renderMarkdown(xss)
    const host = document.createElement('div')
    host.innerHTML = html

    expect(host.querySelector('h2')?.textContent).toBe('题目说明')
    expect(host.querySelector('script')).toBeNull()
    expect(host.querySelector('svg')).toBeNull()
    expect(host.querySelector('[onerror]')).toBeNull()
    expect(host.querySelector('[onload]')).toBeNull()
    expect(html).not.toContain('window.__xss')
    for (const anchor of host.querySelectorAll('a')) {
      expect(anchor.getAttribute('href') || '').not.toMatch(/^\s*javascript:/i)
    }
    const safeLink = [...host.querySelectorAll('a')].find((a) => a.textContent === '安全外链')
    expect(safeLink?.getAttribute('rel')).toContain('noopener')
    expect(safeLink?.getAttribute('rel')).toContain('noreferrer')
  })

  it('与教师端预览管线（marked.parse + sanitizeHtml）对相同 Markdown 产出完全一致的 HTML', () => {
    const sample = [
      '## 题目描述',
      '',
      '请实现函数 `solve(nums)`，返回正数之和。',
      '',
      '### 示例',
      '1. 输入 `[1, -2, 3]`，输出 `4`',
      '2. 输入 `[]`，输出 `0`',
      '',
      '第一行  ',
      '第二行',
      '',
      '```python',
      'def solve(nums):',
      '    return sum(x for x in nums if x > 0)',
      '```',
      '',
      '<script>alert("bad")</script><img src="a.png" onerror="alert(1)">',
    ].join('\n')

    const teacherPreviewHtml = sanitizeHtml(marked.parse(sample, { async: false }))
    const studentHtml = renderMarkdown(sample)
    expect(studentHtml).toBe(teacherPreviewHtml)
  })
})
