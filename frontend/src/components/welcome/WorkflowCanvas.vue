<script setup>
import { computed, ref } from 'vue'
import AppIcon from '../ui/AppIcon.vue'

const stages = [
  { id: 'course', n: '01', label: '课程', title: '机器学习入门', desc: '第2章 · 从数据到第一个模型', icon: 'course' },
  { id: 'lab', n: '02', label: '实验', title: '动手实验：线性回归', desc: 'Notebook · 代码与结果同步保存', icon: 'python' },
  { id: 'submit', n: '03', label: '提交', title: '实验成果已提交', desc: '自动判题完成 · 等待教师复核', icon: 'clipboard' },
  { id: 'feedback', n: '04', label: '反馈', title: '不只一个分数', desc: '测试、量规与评语共同构成反馈', icon: 'chart' },
]
const activeId = ref('lab')
const activeStage = computed(() => stages.find(stage => stage.id === activeId.value) || stages[1])
const codeLines = [
  'from sklearn.linear_model import LinearRegression',
  'model = LinearRegression()',
  'model.fit(X_train, y_train)',
  'print(model.score(X_test, y_test))',
]
const tests = ['数据加载与预处理', '模型训练与预测', '结果准确性检查', '实验报告完整性']
</script>

<template>
  <div class="workflow-canvas">
    <span class="canvas-coordinate coordinate-top" aria-hidden="true">LEARNING MAP / 01—04</span>
    <header class="canvas-header">
      <div class="canvas-course">
        <span class="course-symbol"><AppIcon name="python" :size="21" /></span>
        <div><strong>Python 与 AI 实验全流程</strong><small>2026 秋 · 人工智能基础</small></div>
      </div>
      <span class="canvas-status"><i></i>学习进行中</span>
    </header>

    <div class="canvas-body">
      <nav class="stage-nav" aria-label="学习路径预览">
        <button
          v-for="stage in stages"
          :key="stage.id"
          type="button"
          :class="{ active: activeId === stage.id }"
          :aria-pressed="activeId === stage.id"
          @click="activeId = stage.id"
        >
          <span>{{ stage.n }}</span><AppIcon :name="stage.icon" :size="16" /><strong>{{ stage.label }}</strong>
        </button>
      </nav>

      <div class="stage-view" aria-live="polite">
        <header class="stage-heading">
          <span>LEARNING WORKSPACE / {{ activeStage.n }}</span>
          <h2>{{ activeStage.title }}</h2>
          <p>{{ activeStage.desc }}</p>
        </header>

        <div v-if="activeId === 'course'" class="course-view">
          <div class="chapter-progress"><span>本章学习进度</span><strong>2 / 4 课时</strong><i><b></b></i></div>
          <div class="lesson-row done"><AppIcon name="check" :size="14" /><span>2.1 机器学习的基本概念</span><small>已完成</small></div>
          <div class="lesson-row current"><span class="lesson-play">02</span><span>2.2 训练第一个回归模型</span><small>继续学习</small></div>
          <div class="lesson-row"><span class="lesson-play">03</span><span>2.3 动手实验：线性回归</span><small>Notebook</small></div>
        </div>

        <div v-else-if="activeId === 'lab'" class="notebook-view">
          <div class="notebook-bar"><span>experiment_02.ipynb</span><small><i></i>已保存</small></div>
          <div class="code-cell">
            <span class="cell-count">[ 1 ]</span>
            <div class="code-lines"><div v-for="(line, index) in codeLines" :key="line"><span>{{ index + 1 }}</span><code>{{ line }}</code></div></div>
          </div>
          <div class="cell-output"><span>OUT</span><strong>0.92</strong><small><AppIcon name="check" :size="12" />运行完成 · 0.18s</small></div>
        </div>

        <div v-else-if="activeId === 'submit'" class="submit-view">
          <div class="submit-summary"><span><AppIcon name="check" :size="20" /></span><div><strong>4 / 4 项检查通过</strong><small>代码、结果与报告已一并提交</small></div><b>100%</b></div>
          <div v-for="(test, index) in tests" :key="test" class="test-row"><span>0{{ index + 1 }}</span><strong>{{ test }}</strong><small><AppIcon name="check" :size="12" />通过</small></div>
        </div>

        <div v-else class="feedback-view">
          <div class="feedback-overview"><div class="score"><strong>92</strong><span>综合评分</span></div><div class="rubrics"><div><span>代码正确性</span><i><b style="width: 96%"></b></i><strong>96</strong></div><div><span>实验过程</span><i><b style="width: 90%"></b></i><strong>90</strong></div><div><span>报告表达</span><i><b style="width: 88%"></b></i><strong>88</strong></div></div></div>
          <blockquote>“模型训练流程完整，建议进一步比较不同特征对结果的影响。”<span>— 教师复核评语</span></blockquote>
        </div>
      </div>
    </div>

    <footer class="canvas-footer"><span><i></i>学习记录自动保存</span><div><b v-for="stage in stages" :key="stage.id" :class="{ active: activeId === stage.id }"></b></div><span>{{ activeStage.n }} / 04</span></footer>
  </div>
</template>

<style scoped>
.workflow-canvas { position: relative; border: 1px solid var(--border-strong); border-radius: 8px; background: var(--surface); box-shadow: var(--welcome-shadow); }
.workflow-canvas::before { content: ''; position: absolute; z-index: -1; inset: 14px -12px -14px 16px; border: 1px solid color-mix(in srgb, var(--accent) 18%, transparent); border-radius: 8px; background: color-mix(in srgb, var(--accent) 5%, var(--bg)); }
.canvas-coordinate { position: absolute; top: -25px; right: 0; color: var(--faint); font-family: var(--font-mono); font-size: 9px; letter-spacing: .12em; }
.canvas-header { display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 68px; padding: 12px 16px; border-bottom: 1px solid var(--border); }
.canvas-course { display: flex; align-items: center; gap: 10px; min-width: 0; }
.course-symbol { display: grid; place-items: center; flex: 0 0 36px; width: 36px; height: 36px; border-radius: 5px; color: var(--accent); background: var(--accent-faint); }
.canvas-course strong, .canvas-course small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.canvas-course strong { font-size: 13px; font-weight: 600; }
.canvas-course small { margin-top: 4px; color: var(--muted); font-size: 10px; }
.canvas-status { display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0; color: var(--accent); font-size: 10px; }
.canvas-status i, .canvas-footer > span:first-child i { width: 5px; height: 5px; border-radius: 50%; background: var(--success); }
.canvas-body { display: grid; grid-template-columns: 76px minmax(0, 1fr); min-height: 380px; }
.stage-nav { display: flex; flex-direction: column; padding: 14px 8px; border-right: 1px solid var(--border); background: color-mix(in srgb, var(--bg) 65%, var(--surface)); }
.stage-nav button { position: relative; display: flex; align-items: center; flex-direction: column; gap: 7px; padding: 13px 2px; border: 0; border-radius: 4px; color: var(--faint); background: transparent; cursor: pointer; transition: color .18s ease, background .18s ease; }
.stage-nav button + button { margin-top: 5px; }
.stage-nav button > span { font-family: var(--font-mono); font-size: 8px; }
.stage-nav button strong { font-size: 11px; font-weight: 500; }
.stage-nav button.active { color: var(--accent); background: var(--accent-faint); }
.stage-nav button.active::before { content: ''; position: absolute; top: 12px; bottom: 12px; left: -8px; width: 2px; background: var(--accent); }
.stage-view { min-width: 0; padding: 24px; }
.stage-heading > span { color: var(--faint); font-family: var(--font-mono); font-size: 8px; letter-spacing: .1em; }
.stage-heading h2 { margin: 8px 0 5px; font-size: 20px; font-weight: 650; letter-spacing: -.02em; }
.stage-heading p { margin: 0; color: var(--muted); font-size: 11px; }
.course-view, .notebook-view, .submit-view, .feedback-view { margin-top: 24px; }
.chapter-progress { display: grid; grid-template-columns: 1fr auto; gap: 8px; margin-bottom: 14px; color: var(--muted); font-size: 10px; }
.chapter-progress strong { color: var(--fg); font-weight: 500; }
.chapter-progress i { grid-column: 1 / -1; height: 3px; overflow: hidden; background: var(--border); }
.chapter-progress b { display: block; width: 50%; height: 100%; background: var(--accent); }
.lesson-row { display: grid; grid-template-columns: 20px minmax(0, 1fr) auto; align-items: center; gap: 8px; min-height: 45px; padding: 0 10px; border-top: 1px solid var(--border); font-size: 11px; }
.lesson-row > span:nth-child(2) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lesson-row small { color: var(--faint); font-size: 9px; }
.lesson-row.done > :deep(.app-icon) { color: var(--success); }
.lesson-row.current { color: var(--accent); background: var(--accent-faint); }
.lesson-row.current small { color: var(--accent); }
.lesson-play { color: var(--faint); font-family: var(--font-mono); font-size: 9px; }
.notebook-view { overflow: hidden; border: 1px solid var(--border); border-radius: 5px; }
.notebook-bar { display: flex; align-items: center; justify-content: space-between; padding: 9px 12px; border-bottom: 1px solid var(--border); background: var(--bg); font-family: var(--font-mono); font-size: 9px; }
.notebook-bar small { display: inline-flex; align-items: center; gap: 5px; color: var(--muted); }
.notebook-bar i { width: 4px; height: 4px; border-radius: 50%; background: var(--success); }
.code-cell { display: grid; grid-template-columns: 34px minmax(0, 1fr); padding: 15px 12px 14px 0; }
.cell-count { padding-top: 2px; color: var(--faint); font-family: var(--font-mono); font-size: 8px; text-align: center; }
.code-lines { min-width: 0; overflow: hidden; }
.code-lines > div { display: grid; grid-template-columns: 22px minmax(0, 1fr); min-height: 23px; }
.code-lines span { color: var(--faint); font-family: var(--font-mono); font-size: 8px; }
.code-lines code { overflow: hidden; color: var(--fg); font-family: var(--font-mono); font-size: 9px; text-overflow: ellipsis; white-space: nowrap; }
.cell-output { display: grid; grid-template-columns: 34px auto 1fr; align-items: center; gap: 8px; padding: 10px 12px 10px 0; border-top: 1px solid var(--border); background: color-mix(in srgb, var(--success) 5%, var(--surface)); }
.cell-output > span { color: var(--faint); font-family: var(--font-mono); font-size: 8px; text-align: center; }
.cell-output strong { color: var(--accent); font-family: var(--font-mono); font-size: 17px; }
.cell-output small { display: inline-flex; align-items: center; justify-content: flex-end; gap: 4px; color: var(--success); font-size: 9px; }
.submit-summary { display: grid; grid-template-columns: 38px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 13px; margin-bottom: 10px; border: 1px solid color-mix(in srgb, var(--success) 25%, var(--border)); border-radius: 5px; background: color-mix(in srgb, var(--success) 5%, var(--surface)); }
.submit-summary > span { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 50%; color: var(--surface); background: var(--success); }
.submit-summary strong, .submit-summary small { display: block; }
.submit-summary strong { font-size: 12px; }
.submit-summary small { margin-top: 4px; color: var(--muted); font-size: 9px; }
.submit-summary > b { color: var(--success); font-family: var(--font-mono); font-size: 18px; }
.test-row { display: grid; grid-template-columns: 28px minmax(0, 1fr) auto; align-items: center; min-height: 37px; border-bottom: 1px solid var(--border); font-size: 10px; }
.test-row > span { color: var(--faint); font-family: var(--font-mono); font-size: 8px; }
.test-row strong { font-weight: 500; }
.test-row small { display: inline-flex; align-items: center; gap: 3px; color: var(--success); font-size: 9px; }
.feedback-overview { display: grid; grid-template-columns: 90px 1fr; gap: 22px; align-items: center; }
.score { display: flex; align-items: center; flex-direction: column; padding-right: 20px; border-right: 1px solid var(--border); }
.score strong { color: var(--accent); font-family: var(--font-display); font-size: 44px; font-weight: 500; line-height: 1; }
.score span { margin-top: 7px; color: var(--muted); font-size: 9px; }
.rubrics > div { display: grid; grid-template-columns: 64px 1fr 20px; align-items: center; gap: 8px; margin: 10px 0; font-size: 9px; }
.rubrics i { height: 3px; background: var(--border); }
.rubrics b { display: block; height: 100%; background: var(--accent); }
.rubrics strong { font-family: var(--font-mono); font-size: 9px; }
blockquote { margin: 22px 0 0; padding: 12px 14px; border-left: 2px solid var(--welcome-amber); background: color-mix(in srgb, var(--welcome-amber) 6%, var(--surface)); color: var(--muted); font-size: 10px; line-height: 1.7; }
blockquote span { display: block; margin-top: 5px; color: var(--faint); font-size: 9px; }
.canvas-footer { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; min-height: 38px; padding: 0 14px; border-top: 1px solid var(--border); color: var(--faint); font-family: var(--font-mono); font-size: 8px; }
.canvas-footer > span:first-child { display: inline-flex; align-items: center; gap: 5px; }
.canvas-footer > span:last-child { text-align: right; }
.canvas-footer > div { display: flex; gap: 5px; }
.canvas-footer b { width: 14px; height: 2px; background: var(--border); }
.canvas-footer b.active { background: var(--accent); }
@media (max-width: 520px) {
  .canvas-coordinate { display: none; }
  .canvas-header { padding: 10px 12px; }
  .canvas-status { display: none; }
  .canvas-body { grid-template-columns: 1fr; min-height: 390px; }
  .stage-nav { display: grid; grid-template-columns: repeat(4, 1fr); padding: 6px; border-right: 0; border-bottom: 1px solid var(--border); }
  .stage-nav button { gap: 4px; padding: 8px 2px; }
  .stage-nav button + button { margin-top: 0; }
  .stage-nav button > span { display: none; }
  .stage-nav button.active::before { inset: auto 10px -6px; width: auto; height: 2px; }
  .stage-view { padding: 18px 14px; }
  .stage-heading h2 { font-size: 18px; }
  .code-lines code { font-size: 8px; }
  .feedback-overview { grid-template-columns: 74px 1fr; gap: 14px; }
  .score { padding-right: 12px; }
}
@media (prefers-reduced-motion: reduce) { .stage-nav button { transition: none; } }
</style>
