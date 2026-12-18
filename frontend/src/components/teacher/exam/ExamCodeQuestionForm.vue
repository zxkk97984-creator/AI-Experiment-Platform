<script setup>
// E04 编程题整页编辑：代码模板、运行限制、公开样例/私有测试、AI 评分配置与可信数据判题版本。
import AppIcon from '../../ui/AppIcon.vue'
import AIQuestionConfig from '../../ai/AIQuestionConfig.vue'
import QeTestCases from '../question-editor/QeTestCases.vue'
import ExamGradingVersionPanel from '../../grading/ExamGradingVersionPanel.vue'

defineProps({
  form: { type: Object, required: true },
  editingId: { type: [Number, String], default: null },
  functionName: { type: String, default: 'solution' },
  testCasesKey: { type: Number, default: 0 },
  aiExpanded: { type: Boolean, default: true },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits([
  'update:starter', 'update:timeLimit', 'update:memoryLimit',
  'update:publicCases', 'update:hiddenTests', 'update:aiExpanded', 'parse-failed',
])
</script>

<template>
  <section class="code-form-section">
    <div class="code-section-heading">
      <span>1</span>
      <div><h4>代码模板</h4><p>为学生提供起始代码并设置运行限制</p></div>
    </div>
    <div class="ta-field">
      <label for="exam-code-starter">初始代码</label>
      <textarea
        id="exam-code-starter"
        class="ta-textarea code-input"
        rows="8"
        spellcheck="false"
        placeholder="def solution():&#10;    pass"
        :value="form.starter_code"
        :disabled="disabled"
        @input="emit('update:starter', $event.target.value)"
      ></textarea>
    </div>
    <div class="limit-grid">
      <div class="ta-field">
        <label for="exam-code-time-limit">时间限制（毫秒）</label>
        <input id="exam-code-time-limit" class="ta-input" type="number" min="1" :value="form.time_limit_ms" :disabled="disabled" @input="emit('update:timeLimit', $event.target.value === '' ? '' : Number($event.target.value))" />
      </div>
      <div class="ta-field">
        <label for="exam-code-memory-limit">内存限制（MB）</label>
        <input id="exam-code-memory-limit" class="ta-input" type="number" min="1" :value="form.memory_limit_mb" :disabled="disabled" @input="emit('update:memoryLimit', $event.target.value === '' ? '' : Number($event.target.value))" />
      </div>
    </div>
  </section>

  <section class="code-form-section">
    <div class="code-section-heading">
      <span>2</span>
      <div><h4>样例与测试</h4><p>公开样例展示给学生，私有测试用于传统或影子判题</p></div>
    </div>
    <div v-if="form.grading_mode === 'active'" class="ta-alert is-info active-optional-note">
      <AppIcon name="info" :size="14" />
      <span>当前为 <strong>AI 正式评分（active）</strong>：私有测试不参与判题，本区块均可选填——公开样例仅用于向学生展示输入输出示例，实际判题使用下方「AI 评分」中的功能/鲁棒性测试组。</span>
    </div>
    <QeTestCases
      :key="testCasesKey"
      :public-cases="form.public_cases"
      :hidden-tests="form.hidden_tests"
      :function-name="functionName"
      :question-id="editingId"
      :show-run="false"
      @update:public-cases="emit('update:publicCases', $event)"
      @update:hidden-tests="emit('update:hiddenTests', $event)"
      @parse-failed="emit('parse-failed')"
    />
  </section>

  <section class="code-form-section ai-section">
    <div class="code-section-heading">
      <span>3</span>
      <div><h4>AI 评分</h4><p>默认按百分制 AI 得分折算到本题分值，例如 10 分题获得 80 分即计 8.0 分</p></div>
    </div>
    <div v-if="!editingId" class="ta-help save-first-note">先保存基础信息，即可生成测试组、配置评分规则并锁定 Rubric。</div>
    <template v-else>
      <button v-if="!aiExpanded" type="button" class="ta-btn ta-btn-sm ta-btn-ghost" @click="emit('update:aiExpanded', true)">展开 AI 配置</button>
      <button v-else type="button" class="ta-btn ta-btn-sm ta-btn-text ai-collapse" @click="emit('update:aiExpanded', false)">收起 AI 配置</button>
      <AIQuestionConfig v-if="aiExpanded" kind="exam" :question-id="editingId" :expanded="true" @close="emit('update:aiExpanded', false)" />
    </template>
  </section>

  <!-- 可信数据判题（考试题）：转换预检 → 草稿 → 确认 → 启用；开考时冻结版本 -->
  <section v-if="editingId" class="code-form-section ai-section">
    <div class="code-section-heading">
      <span>4</span>
      <div>
        <h4>可信数据判题</h4>
        <p>数据用例在平台侧比较；启用只影响新开考的场次，进行中的考试使用开考时冻结的版本</p>
      </div>
    </div>
    <ExamGradingVersionPanel :key="`gv-exam-${editingId}`" :question-id="editingId" kind="exam" />
  </section>
</template>

<style scoped>
.code-form-section { display: grid; gap: 14px; padding: 20px 0; border-bottom: 1px solid #e1e4df; }
.code-form-section:last-child { border-bottom: 0; }
.code-section-heading { display: flex; align-items: flex-start; gap: 12px; }
.code-section-heading > span { display: grid; place-items: center; flex: none; width: 26px; height: 26px; border: 1px solid #cfd5cf; border-radius: 50%; color: #136548; font-size: 12px; font-weight: 600; }
.code-section-heading h4 { margin: 1px 0 3px; color: #222a29; font-size: 15px; font-weight: 600; }
.code-section-heading p { margin: 0; color: #66706c; font-size: 12px; line-height: 1.55; }
.limit-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; max-width: 520px; }
.code-input { min-height: 190px; font-family: "JetBrains Mono", Consolas, monospace; font-size: 13px; line-height: 1.65; tab-size: 4; }
.active-optional-note { display: flex; align-items: flex-start; gap: 8px; margin: 0; }
.active-optional-note :deep(svg) { flex: none; margin-top: 3px; }
.save-first-note { padding: 10px 12px; border-left: 3px solid #cfd5cf; background: #f7f7f3; }
.ai-collapse { justify-self: start; }
@media (max-width: 720px) {
  .limit-grid { grid-template-columns: 1fr; }
  .code-form-section { padding: 16px 0; }
}
</style>
