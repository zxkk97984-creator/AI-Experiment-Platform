import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ExamReviewView from '../ExamReviewView.vue'

function mountReview(questions, savedAnswers = []) {
  const savedAnswerMap = new Map(savedAnswers.map((item) => [item.question_id, item]))
  return mount(ExamReviewView, {
    props: {
      exam: {
        id: 12,
        title: '概率论与数据分析测验',
        max_score: 100,
        server_now: '2026-12-23T08:00:00Z',
      },
      submission: {
        id: 88,
        status: 'graded',
        score: 80,
        score_visible: true,
        submitted_at: '2026-12-23T07:55:00Z',
        submission_reason: 'manual',
      },
      questions,
      savedAnswerMap,
      visibility: { score: true, questions: true, answers: true, review_released: true },
      scoreVisible: true,
      resultTitle: '成绩已开放',
      resultMessage: '讲评已开放',
      trueFalseOptions: [
        { key: 'T', label: '正确' },
        { key: 'F', label: '错误' },
      ],
    },
    global: {
      stubs: {
        Teleport: true,
        AppIcon: { template: '<span />' },
        WsDrawer: { template: '<div><slot /></div>' },
      },
    },
  })
}

describe('ExamReviewView 小屏与代码换行排版 (S08)', () => {
  it('标准答案包含 mean() 等代码表达式时放入独立可横向滚动代码块，不拆分标识符', () => {
    const questions = [
      {
        id: 1,
        question_type: 'single_choice',
        prompt: '在 Pandas 中计算列均值应调用哪个方法？',
        options: {
          A: 'df["score"].sum()',
          B: 'df["score"].mean()',
        },
        correct_answer: { correct: ['B'] },
        points: 20,
      },
      {
        id: 2,
        question_type: 'fill_blank',
        prompt: '补全均值计算表达式：[[blank:b1]]',
        correct_answer: {
          blanks: [{ id: 'b1', accepted_answers: ["df['score'].mean()"] }],
        },
        points: 30,
      },
      {
        id: 3,
        question_type: 'code',
        prompt: '实现带均值的标准化函数',
        reference_solution: 'def normalize_scores(df):\n    return (df["score"] - df["score"].mean()) / df["score"].std()',
        points: 50,
      },
    ]
    const wrapper = mountReview(questions, [
      { question_id: 1, selected_options: ['B'], score: 20 },
      { question_id: 2, text_answers: { b1: "df['score'].mean()" }, score: 30 },
      { question_id: 3, code_answer: 'def normalize_scores(df):\n    return df["score"].mean()', score: 30 },
    ])

    const stdBlocks = wrapper.findAll('.standard-answer pre.ex-answer-code code')
    expect(stdBlocks).toHaveLength(2)
    expect(stdBlocks[0].text()).toContain('df["score"].mean()')
    expect(stdBlocks[1].text()).toContain("df['score'].mean()")

    const refCode = wrapper.get('pre.review-code code')
    expect(refCode.text()).toContain('df["score"].mean()')
    expect(wrapper.findAll('.ex-review-item')[2].classes()).toContain('is-code-question')
    wrapper.unmount()
  })

  it('样式规则禁止代码区 word-break: break-word 强制拆词，启用横向滚动并在 1024px 窄屏堆叠', () => {
    const source = readFileSync(
      resolve(process.cwd(), 'src/components/student/exam/ExamReviewView.vue'),
      'utf8',
    )
    expect(source).toMatch(/\.ex-student-code,\s*\.review-code,\s*\.ex-answer-code\s*\{[^}]*overflow-x:\s*auto[^}]*white-space:\s*pre;[^}]*word-break:\s*normal;[^}]*overflow-wrap:\s*normal;/s)
    expect(source).toMatch(/@media\s*\(max-width:\s*1080px\)\s*\{[^}]*\.ex-review-item\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/s)
    expect(source).toMatch(/@media\s*\(max-width:\s*1280px\)\s*\{[\s\S]*?\.ex-review-item\.is-code-question\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/s)
  })
})
