<script setup>
import { computed } from 'vue'
import AppIcon from '../ui/AppIcon.vue'

const props = defineProps({ id: { type: String, required: true } })
const titles = { course: '课程内容地图', notebook: 'experiment_02.ipynb', teacher: '教学工作队列', management: '课程与教学班' }
const title = computed(() => titles[props.id] || titles.course)
const submissions = [
  { name: '林书瑶', task: '实验二 · 线性回归', status: '待复核' },
  { name: '陈明远', task: '作业一 · 正数求和', status: '已评分' },
  { name: '周雨桐', task: '实验二 · 线性回归', status: '待评分' },
]
const courses = [
  { title: 'Python 与 AI 实验全流程', term: '2026 秋', classes: '3 个教学班', status: '已发布' },
  { title: '人工智能导论', term: '2026 秋', classes: '2 个教学班', status: '已发布' },
  { title: '数据科学基础', term: '2027 春', classes: '待安排', status: '草稿' },
]
</script>

<template>
  <div class="capability-visual" :data-capability="id">
    <header class="visual-header"><span>{{ title }}</span><small><i></i>业务结构预览</small></header>

    <div v-if="id === 'course'" class="course-map">
      <div class="map-course"><span><AppIcon name="course" :size="20" /></span><div><strong>Python 与 AI 实验全流程</strong><small>课程信息 · 6 章 · 24 课时</small></div><b>50%</b></div>
      <div class="map-branches">
        <div><span>01</span><p><strong>章节与课时</strong><small>按学习路径组织内容</small></p><AppIcon name="arrow-right" :size="14" /></div>
        <div><span>02</span><p><strong>实验与任务</strong><small>实践和课程自然衔接</small></p><AppIcon name="arrow-right" :size="14" /></div>
        <div><span>03</span><p><strong>反馈与公告</strong><small>学习结果回到课程</small></p><AppIcon name="arrow-right" :size="14" /></div>
      </div>
      <div class="map-legend"><span><i></i>已学习 12 课时</span><span>下一课时：训练第一个回归模型</span></div>
    </div>

    <div v-else-if="id === 'notebook'" class="notebook-map">
      <div class="notebook-intro"><span>实验 02</span><h3>用线性回归完成第一次预测</h3><p>阅读实验说明，运行代码并记录你的观察。</p></div>
      <div class="notebook-cell"><div><span>PYTHON</span><small>In [1]</small></div><pre><code>model = LinearRegression()
model.fit(X_train, y_train)
prediction = model.predict(X_test)</code></pre></div>
      <div class="notebook-result"><span><AppIcon name="check" :size="13" />运行成功</span><code>array([3.18, 4.02, 5.21])</code><small>结果已写入实验报告</small></div>
    </div>

    <div v-else-if="id === 'teacher'" class="teacher-map">
      <div class="queue-summary"><div><strong>12</strong><span>待评分</span></div><div><strong>5</strong><span>待复核</span></div><div><strong>3</strong><span>进行中课程</span></div></div>
      <div class="queue-head"><span>学生</span><span>提交任务</span><span>状态</span></div>
      <div v-for="item in submissions" :key="item.name" class="queue-row"><strong>{{ item.name }}</strong><span>{{ item.task }}</span><small :class="{ pending: item.status !== '已评分' }">{{ item.status }}</small></div>
      <div class="queue-footer"><span>优先呈现需要教师判断的工作</span><AppIcon name="arrow-right" :size="14" /></div>
    </div>

    <div v-else class="management-map">
      <div class="management-filters"><span>全部学期</span><span>全部状态</span><strong><AppIcon name="search" :size="13" />搜索课程</strong></div>
      <div class="course-table-head"><span>课程</span><span>教学安排</span><span>状态</span></div>
      <div v-for="course in courses" :key="course.title" class="course-table-row"><div><strong>{{ course.title }}</strong><small>{{ course.term }}</small></div><span>{{ course.classes }}</span><small :class="{ draft: course.status === '草稿' }">{{ course.status }}</small></div>
      <div class="management-footer"><span>课程设置</span><i></i><span>章节内容</span><i></i><span>教学班</span><i></i><span>成绩管理</span></div>
    </div>
  </div>
</template>

<style scoped>
.capability-visual { overflow: hidden; min-height: 370px; border: 1px solid var(--border-strong); border-radius: 7px; background: var(--surface); }
.visual-header { display: flex; align-items: center; justify-content: space-between; height: 46px; padding: 0 16px; border-bottom: 1px solid var(--border); color: var(--muted); font-family: var(--font-mono); font-size: 10px; }
.visual-header small { display: inline-flex; align-items: center; gap: 6px; color: var(--faint); font-family: var(--font-body); font-size: 9px; }
.visual-header i { width: 5px; height: 5px; border-radius: 50%; background: var(--accent); }
.course-map, .notebook-map, .teacher-map, .management-map { padding: 22px; }
.map-course { display: grid; grid-template-columns: 40px minmax(0, 1fr) auto; align-items: center; gap: 12px; padding: 15px; border: 1px solid color-mix(in srgb, var(--accent) 22%, var(--border)); border-radius: 5px; background: var(--accent-faint); }
.map-course > span { display: grid; place-items: center; width: 38px; height: 38px; border-radius: 5px; color: var(--surface); background: var(--accent); }
.map-course strong, .map-course small { display: block; }
.map-course strong { font-size: 12px; }
.map-course small { margin-top: 4px; color: var(--muted); font-size: 9px; }
.map-course > b { color: var(--accent); font-family: var(--font-mono); font-size: 18px; }
.map-branches { position: relative; display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; padding-top: 32px; }
.map-branches::before { content: ''; position: absolute; top: 0; left: 50%; width: 1px; height: 16px; background: var(--border-strong); }
.map-branches > div { position: relative; padding: 14px 12px; border: 1px solid var(--border); border-radius: 5px; }
.map-branches > div::before { content: ''; position: absolute; top: -17px; left: 50%; width: 1px; height: 16px; background: var(--border-strong); }
.map-branches > div > span { color: var(--welcome-amber); font-family: var(--font-mono); font-size: 9px; }
.map-branches p { margin: 12px 0 14px; }
.map-branches strong, .map-branches small { display: block; }
.map-branches strong { font-size: 11px; }
.map-branches small { margin-top: 5px; color: var(--muted); font-size: 9px; line-height: 1.5; }
.map-branches :deep(.app-icon) { color: var(--faint); }
.map-legend { display: flex; justify-content: space-between; gap: 12px; margin-top: 20px; color: var(--muted); font-size: 9px; }
.map-legend span:first-child { display: inline-flex; align-items: center; gap: 6px; }
.map-legend i { width: 5px; height: 5px; border-radius: 50%; background: var(--success); }
.notebook-intro > span { color: var(--accent); font-family: var(--font-mono); font-size: 9px; }
.notebook-intro h3 { margin: 7px 0; font-size: 16px; font-weight: 600; }
.notebook-intro p { margin: 0; color: var(--muted); font-size: 10px; }
.notebook-cell { margin-top: 20px; overflow: hidden; border: 1px solid var(--border); border-radius: 5px; }
.notebook-cell > div { display: flex; justify-content: space-between; padding: 8px 12px; border-bottom: 1px solid var(--border); background: var(--bg); color: var(--faint); font-family: var(--font-mono); font-size: 8px; }
.notebook-cell pre { margin: 0; padding: 16px; overflow: hidden; }
.notebook-cell code { color: var(--fg); font-family: var(--font-mono); font-size: 11px; line-height: 1.8; }
.notebook-result { display: grid; grid-template-columns: auto 1fr auto; align-items: center; gap: 12px; padding: 11px 12px; border: 1px solid var(--border); border-top: 0; border-radius: 0 0 5px 5px; background: color-mix(in srgb, var(--success) 5%, var(--surface)); font-size: 9px; }
.notebook-result > span { display: inline-flex; align-items: center; gap: 4px; color: var(--success); }
.notebook-result code { color: var(--accent); font-family: var(--font-mono); font-size: 10px; }
.notebook-result small { color: var(--faint); font-size: 8px; }
.queue-summary { display: grid; grid-template-columns: repeat(3, 1fr); border: 1px solid var(--border); border-radius: 5px; }
.queue-summary > div { padding: 14px 16px; border-left: 1px solid var(--border); }
.queue-summary > div:first-child { border-left: 0; }
.queue-summary strong, .queue-summary span { display: block; }
.queue-summary strong { color: var(--accent); font-family: var(--font-display); font-size: 26px; font-weight: 500; }
.queue-summary span { margin-top: 3px; color: var(--muted); font-size: 9px; }
.queue-head, .queue-row { display: grid; grid-template-columns: 90px minmax(0, 1fr) 60px; align-items: center; gap: 12px; }
.queue-head { margin-top: 20px; padding: 8px 10px; color: var(--faint); background: var(--bg); font-size: 8px; }
.queue-row { min-height: 43px; padding: 0 10px; border-bottom: 1px solid var(--border); font-size: 10px; }
.queue-row strong { font-weight: 500; }
.queue-row > span { overflow: hidden; color: var(--muted); text-overflow: ellipsis; white-space: nowrap; }
.queue-row small { color: var(--success); font-size: 9px; }
.queue-row small.pending { color: var(--welcome-amber); }
.queue-footer { display: flex; align-items: center; justify-content: space-between; margin-top: 14px; color: var(--muted); font-size: 9px; }
.management-filters { display: flex; gap: 8px; }
.management-filters span, .management-filters strong { padding: 7px 10px; border: 1px solid var(--border); border-radius: 4px; color: var(--muted); font-size: 9px; font-weight: 400; }
.management-filters strong { display: inline-flex; align-items: center; gap: 6px; margin-left: auto; }
.course-table-head, .course-table-row { display: grid; grid-template-columns: minmax(0, 1fr) 100px 54px; align-items: center; gap: 12px; }
.course-table-head { margin-top: 20px; padding: 8px 10px; color: var(--faint); background: var(--bg); font-size: 8px; }
.course-table-row { min-height: 56px; padding: 0 10px; border-bottom: 1px solid var(--border); font-size: 10px; }
.course-table-row strong, .course-table-row small { display: block; }
.course-table-row strong { overflow: hidden; font-size: 11px; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.course-table-row div small { margin-top: 4px; color: var(--faint); font-size: 8px; }
.course-table-row > span { color: var(--muted); }
.course-table-row > small { color: var(--success); font-size: 9px; }
.course-table-row > small.draft { color: var(--faint); }
.management-footer { display: flex; align-items: center; justify-content: center; gap: 9px; margin-top: 18px; color: var(--muted); font-size: 9px; }
.management-footer i { width: 14px; height: 1px; background: var(--border-strong); }
@media (max-width: 520px) {
  .capability-visual { min-height: 390px; }
  .course-map, .notebook-map, .teacher-map, .management-map { padding: 14px; }
  .map-branches { grid-template-columns: 1fr; gap: 8px; padding-top: 16px; }
  .map-branches::before, .map-branches > div::before { display: none; }
  .map-branches > div { display: grid; grid-template-columns: 24px 1fr auto; align-items: center; gap: 6px; padding: 10px; }
  .map-branches p { margin: 0; }
  .map-legend { align-items: flex-start; flex-direction: column; }
  .notebook-result { grid-template-columns: 1fr; gap: 5px; }
  .queue-head, .queue-row { grid-template-columns: 62px minmax(0, 1fr) 48px; gap: 7px; }
  .management-filters strong { font-size: 0; }
  .course-table-head, .course-table-row { grid-template-columns: minmax(0, 1fr) 70px 42px; gap: 6px; }
  .management-footer { gap: 5px; font-size: 8px; }
  .management-footer i { width: 7px; }
}
</style>
