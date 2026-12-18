import { describe, expect, it } from 'vitest'
import { defaultConfig } from '../../../labs/labHelpers.js'
import { normalizeProgression } from '../../../labs/labProgressionHelpers.js'
import {
  analyzeStages, evaluationInfo, formatRecentUpdate, moduleVersionInfo, needsAssessmentSave, normalizeConfig,
  placementInfo, stageIssueGroups, stageRows, studentStagePreview, validateResources, validateRubric,
} from '../experimentHelpers.js'

function config(overrides = {}) {
  return normalizeConfig({ ...defaultConfig(), confirmed: true, environment_version_id: 7, ...overrides }, 7)
}
const environment = { environment_version_id: 7, display_name: 'Python 基础', version_number: 1, minimum_memory_mb: 4096, python_version: '3.12', availability: 'available', packages: [] }
const cells = [
  { id: 'c1', type: 'markdown', source: '# 读取数据', order: 0, student_editable: false },
  { id: 'c2', type: 'code', source: 'import numpy as np', order: 1, student_editable: true },
  { id: 'c3', type: 'code', source: 'slope = 2.0', order: 2, student_editable: true },
  { id: 'c4', type: 'markdown', source: '实验报告', order: 3, student_editable: true },
]
function progressionFixture(overrides = {}) {
  return normalizeProgression({
    schema_version: 1, mode: 'linear',
    stages: [
      { id: 'stage-1', title: '读取数据', cell_ids: ['c1', 'c2'], required: true, check_ids: ['check-1'], report_cell_ids: [] },
      { id: 'stage-2', title: '计算斜率', cell_ids: ['c3', 'c4'], required: true, check_ids: ['check-2'], report_cell_ids: ['c4'] },
    ],
    checks: [
      { id: 'check-1', stage_id: 'stage-1', cell_id: 'c2', kind: 'stdout', required: true, expected_output: 'ok', message_fail: '请运行读取代码' },
      { id: 'check-2', stage_id: 'stage-2', cell_id: 'c3', kind: 'numeric_close', required: true, variable: 'slope', expected_value: 2, message_fail: '斜率不正确' },
    ],
    feedback: { enabled: false, criteria: [] }, bonus_criteria: [],
    runtime: { timeout_seconds: 7200, idle_reclaim_seconds: 900, device: 'cpu', environment_version_id: null },
    reference: { status: 'matched', cell_map: [{ stage_id: 'stage-1', reference_cell_ids: ['c2'] }], candidates: [] },
    ...overrides,
  })
}

describe('experimentHelpers 时间与真实状态映射', () => {
  it('最近更新按教学时区显示今天/昨天/当年/跨年，无效与缺失为横杠', () => {
    const now = new Date('2026-12-17T12:46:00Z') // 上海 20:46
    expect(formatRecentUpdate('2026-12-17T12:10:00Z', now)).toBe('今天 20:10')
    expect(formatRecentUpdate('2026-12-17T12:46:00', now)).toBe('今天 20:46') // naive DB time treated as UTC
    expect(formatRecentUpdate('2026-12-16T12:46:00Z', now)).toBe('昨天 20:46')
    expect(formatRecentUpdate('2026-11-30T01:12:00Z', now)).toBe('11 月 30 日 09:12')
    expect(formatRecentUpdate('2025-12-30T01:12:00Z', now)).toBe('2025 年 12 月 30 日 09:12')
    expect(formatRecentUpdate('', now)).toBe('—')
    expect(formatRecentUpdate('not-a-date', now)).toBe('—')
  })

  it('内容版本区分草稿修订、已发布版本、下架与未初始化', () => {
    expect(moduleVersionInfo({ template_id: 1, status: 'draft' }, { draft_revision: 2, current_version: null })).toMatchObject({ text: '草稿 r2', tone: 'draft' })
    expect(moduleVersionInfo({ template_id: 1, status: 'published' }, { draft_revision: 3, current_version: { version_number: 2 } })).toMatchObject({ text: '已发布 v2', tone: 'published' })
    expect(moduleVersionInfo({ template_id: 1, status: 'draft', draft_revision: 4 })).toMatchObject({ text: '草稿 r4' }) // compatible legacy field
    expect(moduleVersionInfo({ template_id: 1, status: 'published' })).toMatchObject({ text: '已发布' })
    expect(moduleVersionInfo({ template_id: 1, status: 'archived' }, { draft_revision: 3 })).toMatchObject({ text: '已下架 · 草稿 r3', tone: 'offline' })
    expect(moduleVersionInfo({ status: 'draft', template_id: null })).toMatchObject({ text: '未初始化模板' })
  })

  it('评测方式来自真实 assessment 读模型，失败不伪造人工评分', () => {
    expect(evaluationInfo({ draft: null, published: null })).toMatchObject({ text: '人工评分', tone: 'manual' })
    expect(evaluationInfo({ published: { id: 9, version: 2 } })).toMatchObject({ text: '自动评测 v2', tone: 'auto', publishedId: 9 })
    expect(evaluationInfo({ draft: { id: 10, version: 3, config: { criteria: [{}] } }, published: null })).toMatchObject({ text: '自动评测草稿' })
    expect(evaluationInfo(null)).toMatchObject({ text: '—' })
  })

  it('班级安排与版本同步状态由 offerings 与评估发布版本推导', () => {
    expect(placementInfo(null, null)).toMatchObject({ text: '—' })
    expect(placementInfo({ offerings: [] }, null)).toMatchObject({ text: '未安排', hint: '' })
    const active = placementInfo({ offerings: [{ offering_id: 1, assessment_id: 9 }, { offering_id: 1, assessment_id: 9 }] }, { published: { id: 9, version: 2 } })
    expect(active).toMatchObject({ text: '1 个班', hint: '评测已生效', tone: 'ok' })
    const stale = placementInfo({ offerings: [{ offering_id: 1, assessment_id: 5 }] }, { published: { id: 9, version: 2 } })
    expect(stale).toMatchObject({ hint: '班级版本待同步', tone: 'warn' })
    const unbound = placementInfo({ offerings: [{ offering_id: 1, assessment_id: null }] }, { published: { id: 9, version: 2 } })
    expect(unbound.hint).toBe('班级未启用自动评测')
  })
})

describe('评分标准即时校验', () => {
  it('默认量表合计 100 通过，改动分值后实时定位合计错误', () => {
    const cfg = config()
    expect(validateRubric(cfg)).toMatchObject({ total: 100, valid: true })
    cfg.criteria[0].max_score = 50
    const result = validateRubric(cfg)
    expect(result.total).toBe(80)
    expect(result.valid).toBe(false)
    expect(result.errors.some((e) => e.index === -1 && e.message.includes('还差 20 分'))).toBe(true)
  })

  it('逐项校验名称、满分、AI 等级零分/满分与重复 ID，保留输入由调用方负责', () => {
    const cfg = config({ criteria: [
      { id: 'dup', name: '', description: '要求', source: 'ai', max_score: 70, levels: [{ id: 'a', description: '零', points: 1 }, { id: 'b', description: '满', points: 70 }] },
      { id: 'dup', name: '分析', description: '', source: 'ai', max_score: 30, levels: [{ id: 'a', description: '零', points: 0 }, { id: 'b', description: '满', points: 30 }] },
    ] })
    const result = validateRubric(cfg)
    expect(result.errors.some((e) => e.index === 0 && e.message.includes('请填写评分项名称'))).toBe(true)
    expect(result.errors.some((e) => e.index === 0 && e.message.includes('须包含零分'))).toBe(true)
    expect(result.errors.some((e) => e.index === 1 && e.message.includes('ID 与第 1 项重复'))).toBe(true)
    expect(result.errors.some((e) => e.index === 1 && e.message.includes('请填写具体要求'))).toBe(true)
  })

  it('检查脚本、单元格评分点与模型指标约束由前端先行提示', () => {
    const cfg = config({ task_type: 'tabular_regression', criteria: [
      { id: 'c1', name: '代码检查', description: '检查输出', source: 'check', max_score: 50, levels: [] },
      { id: 'c2', name: 'AI 分析', description: '分析结果', source: 'ai', max_score: 50, levels: [{ id: 'a', description: '零', points: 0 }, { id: 'b', description: '满', points: 50 }] },
    ], cell_checks: [{ id: 'orphan', cell_id: 'missing' }] })
    const result = validateRubric(cfg)
    expect(result.errors.some((e) => e.message.includes('代码检查项需要提供检查脚本'))).toBe(true)
    expect(result.errors.some((e) => e.message.includes('客观指标评分项'))).toBe(true)
    expect(result.errors.some((e) => e.message.includes('逐一对应'))).toBe(true)
  })
})

describe('运行环境与高级资源即时校验', () => {
  it('内存低于环境最低要求、超出范围与小数核数分别报错并保留输入', () => {
    const cfg = config({ resources: { cpus: 0, memory_mb: 2048, timeout_seconds: 5, disk_mb: 32 }, evaluation_resources: { cpus: 1, memory_mb: 1024, timeout_seconds: 300, disk_mb: 2048 } })
    const errors = validateResources(cfg, { environments: [environment], mode: 'auto' })
    expect(errors.some((e) => e.scope === 'resources' && e.message.includes('训练内存 2048 MiB 低于所选环境的最低要求 4096 MiB'))).toBe(true)
    expect(errors.some((e) => e.scope === 'evaluation_resources' && e.message.includes('评测内存 1024 MiB 低于所选环境的最低要求 4096 MiB'))).toBe(true)
    expect(errors.some((e) => e.field === 'cpus' && e.message.includes('CPU 核数'))).toBe(true)
    expect(errors.some((e) => e.field === 'timeout_seconds')).toBe(true)
    expect(errors.some((e) => e.field === 'disk_mb')).toBe(true)
    const fixed = validateResources(config(), { environments: [environment], mode: 'auto' })
    expect(fixed).toHaveLength(0)
  })

  it('区分环境缺失、未安装不可用与历史绑定信息缺失', () => {
    const missing = validateResources(config({ environment_version_id: 7 }), { environments: [], mode: 'auto' })
    expect(missing.some((e) => e.message.includes('没有可用的运行环境档位'))).toBe(true)
    const unavailable = validateResources(config(), { environments: [{ ...environment, availability: 'not_installed' }], mode: 'auto' })
    expect(unavailable.some((e) => e.message.includes('不可用（尚未安装）'))).toBe(true)
    const historical = validateResources(config(), { environments: [{ environment_version_id: 7, display_name: '旧环境', version_number: 1, minimum_memory_mb: 4096, historical: true, missing: true }], mode: 'auto' })
    expect(historical.some((e) => e.message.includes('不可用') || e.message.includes('无法读取'))).toBe(true)
    const noSelection = validateResources({ ...config(), environment_version_id: null }, { environments: [environment], mode: 'auto' })
    expect(noSelection.some((e) => e.message === '请选择运行环境')).toBe(true)
  })
})

describe('分关依赖、参考配对与学生预览', () => {
  it('线性关卡依赖与参考配对摘要来自真实 stages/checks/cell_map', () => {
    const progression = progressionFixture()
    const rows = stageRows(progression, cells)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({ title: '读取数据', cellText: '第 1 格、第 2 格', dependencyText: '起始关卡', referenceText: '已配对 1 格', checkText: '1 项程序检查' })
    expect(rows[1].dependencyText).toContain('依赖第 1 关')
    expect(rows[1].referenceText).toBe('未配对')
  })

  it('缺失、重复单元格与循环依赖分别检测并先提示', () => {
    const broken = progressionFixture({ stages: [
      { id: 'stage-1', title: '读取数据', cell_ids: ['c1', 'gone'], required: true, check_ids: ['check-1'], report_cell_ids: [] },
      { id: 'stage-2', title: '计算斜率', cell_ids: ['c1', 'c3'], required: true, check_ids: ['check-2'], report_cell_ids: [] },
    ] })
    const groups = stageIssueGroups(broken, cells)
    expect(groups.errors.length).toBeGreaterThan(0)
    expect(groups.missing.join('|')).toContain('已不存在')
    expect(groups.duplicated.join('|')).toContain('同时属于')
    expect(stageIssueGroups(progressionFixture(), cells).errors).toHaveLength(0)
    const cycle = analyzeStages({ stages: [
      { id: 'a', title: 'A', depends_on: ['b'] }, { id: 'b', title: 'B', depends_on: ['a'] }, { id: 'c', title: 'C', depends_on: ['ghost'] },
    ] }, cells)
    expect(cycle.some((issue) => issue.code === 'STAGE_DEPENDENCY_CYCLE' && issue.message.includes('A → B → A'))).toBe(true)
    expect(cycle.some((issue) => issue.code === 'STAGE_DEPENDENCY_MISSING' && issue.message.includes('ghost'))).toBe(true)
  })

  it('学生视角按已通过关卡数解锁下一关', () => {
    const progression = progressionFixture()
    expect(studentStagePreview(progression, 0).map((s) => s.state)).toEqual(['available', 'locked'])
    expect(studentStagePreview(progression, 1).map((s) => s.state)).toEqual(['program_passed', 'available'])
    expect(studentStagePreview(progression, 2).map((s) => s.state)).toEqual(['program_passed', 'program_passed'])
  })

  it('仅真实改动或模板变化才需要保存评测草稿', () => {
    const draft = { status: 'draft', validated: true }
    expect(needsAssessmentSave({ assessment: draft, configDirty: false, templateSignature: 'a', savedTemplateSignature: 'a', templateDirty: false })).toBe(false)
    expect(needsAssessmentSave({ assessment: draft, configDirty: true, templateSignature: 'a', savedTemplateSignature: 'a', templateDirty: false })).toBe(true)
    expect(needsAssessmentSave({ assessment: draft, configDirty: false, templateSignature: 'b', savedTemplateSignature: 'a', templateDirty: false })).toBe(true)
    expect(needsAssessmentSave({ assessment: { status: 'published' }, configDirty: false, templateSignature: 'a', savedTemplateSignature: 'a', templateDirty: false })).toBe(true)
    expect(needsAssessmentSave({ assessment: null, configDirty: false, templateSignature: 'a', savedTemplateSignature: 'a', templateDirty: false })).toBe(true)
  })
})
