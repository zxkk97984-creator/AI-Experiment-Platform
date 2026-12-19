<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import NotebookPlayer from '../../components/notebook/NotebookPlayer.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { useExperimentStore } from '../../stores/experiment.js'
import { useProgressionStore } from '../../stores/progression.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { stageStateLabel, stageStateTone } from '../../components/labs/labProgressionHelpers.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const store = useExperimentStore()
const progression = useProgressionStore()
const studentContext = useStudentContext()

const playerRef = ref(null)
const moduleId = computed(() => route.params.id)
const offeringId = computed(() => positiveRouteId(route.query?.offering_id) || '')

const matchedEntry = computed(() => {
  if (!offeringId.value) return null
  return (studentContext.visibleCourses.value || []).find(
    (entry) => String(entry.offeringId) === offeringId.value,
  ) || null
})

const contextLabel = computed(() => {
  const entry = matchedEntry.value
  if (!entry) return ''
  return [entry.title, [entry.className, entry.termName].filter(Boolean).join(' · ')].filter(Boolean).join(' / ')
})

const visibleOutline = computed(() => (store.cells || [])
  .filter((cell) => !cell.source_hidden && !cell.hidden && !cell.is_reference && cell.role !== 'reference')
  .map((cell, index) => {
    let label
    if (cell.type === 'markdown' && cell.student_editable) {
      label = '实验报告'
    } else if (cell.type === 'markdown') {
      const heading = String(cell.source || '').split('\n').find((line) => line.trim())
      label = (heading || '任务说明').replace(/^#+\s*/, '').trim().slice(0, 18)
    } else {
      const comment = String(cell.source || '').split('\n').find((line) => line.trim().startsWith('#'))
      label = comment ? comment.replace(/^#+\s*/, '').trim().slice(0, 18) : (cell.student_editable ? '编写函数' : '准备数据')
    }
    return {
      id: cell.id,
      num: String(index + 1).padStart(2, '0'),
      label,
    }
  }))

const activeStageId = computed(() => (
  playerRef.value?.selectedStageId || progression.currentStage?.id || progression.stages[0]?.id || ''
))

function jumpStage(stageId, dismiss) {
  dismiss?.()
  playerRef.value?.focusStage?.(stageId)
}

function jumpCell(cellId, dismiss) {
  dismiss?.()
  playerRef.value?.scrollToCell?.(cellId)
}

function jumpSection(section, dismiss) {
  dismiss?.()
  playerRef.value?.scrollToSection?.(section)
}

function backToCatalog(dismiss) {
  dismiss?.()
  router.push('/student/experiments')
}
</script>

<template>
  <AppLayout content-mode="workspace" mobile-title="实验">
    <template #sidebar="{ dismiss }">
      <!-- S21: 分关实验侧栏 -->
      <template v-if="progression.enabled">
        <div class="ws-side-switcher-wrap">
          <button type="button" class="ws-side-switcher" @click="backToCatalog(dismiss)">
            <span class="ws-side-switcher-label">分关实验</span>
            <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
          </button>
        </div>

        <div class="ws-side-heading-row"><p class="ws-side-heading">学习进度</p></div>
        <ul class="ws-side-list">
          <li v-for="(stage, index) in progression.stages" :key="stage.id">
            <button
              type="button"
              class="ws-side-item"
              :class="{ 'is-active': activeStageId === stage.id }"
              :aria-current="activeStageId === stage.id ? 'step' : undefined"
              @click="jumpStage(stage.id, dismiss)"
            >
              <span class="ws-side-item-title">
                {{ String(index + 1).padStart(2, '0') }} {{ stage.title || stage.id }}
              </span>
              <span class="ws-side-item-meta" :class="`tone-${stageStateTone(stage.state)}`">
                {{ stageStateLabel(stage.state) }}
              </span>
            </button>
          </li>
        </ul>

        <div class="ws-side-heading-row"><p class="ws-side-heading">记录与反馈</p></div>
        <nav class="ws-side-links" aria-label="实验导航">
          <button type="button" class="ws-side-link" @click="jumpSection('stage', dismiss)">实验记录</button>
          <button type="button" class="ws-side-link" @click="jumpSection('feedback', dismiss)">提交与反馈</button>
        </nav>

        <div class="ws-side-rule"></div>
        <div class="ws-side-heading-row" style="margin-top:0"><p class="ws-side-heading is-strong">本次评测</p></div>
        <p class="ws-side-note">
          共 {{ progression.stages.length }} 关，必做关已通过 {{ progression.passedRequiredCount }} / {{ progression.requiredStages.length }}。
        </p>
        <p v-if="store.deadline" class="ws-side-note">
          截止：{{ formatDateTime(store.deadline) }}
        </p>
      </template>

      <!-- S22–S24: 含训练与评测的实验侧栏 -->
      <template v-else-if="store.labEnabled">
        <div class="ws-side-switcher-wrap">
          <button type="button" class="ws-side-switcher" @click="backToCatalog(dismiss)">
            <span class="ws-side-switcher-label">实验内容</span>
            <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
          </button>
        </div>

        <nav class="ws-side-links" style="margin-top:12px" aria-label="实验导航">
          <button type="button" class="ws-side-link" @click="jumpSection('top', dismiss)">实验任务</button>
          <button type="button" class="ws-side-link" @click="jumpSection('cells', dismiss)">实验正文</button>
          <button type="button" class="ws-side-link is-active" @click="jumpSection('lab', dismiss)">训练与评测</button>
          <button type="button" class="ws-side-link" @click="jumpSection('feedback', dismiss)">提交与反馈</button>
        </nav>

        <div class="ws-side-rule"></div>
        <div class="ws-side-heading-row" style="margin-top:0"><p class="ws-side-heading is-strong">本次评测</p></div>
        <p v-if="store.deadline" class="ws-side-note">截止：{{ formatDateTime(store.deadline) }}</p>
        <p v-if="store.submitAttemptCount > 0" class="ws-side-note">已提交 {{ store.submitAttemptCount }} 次。</p>
        <p v-else class="ws-side-note">尚未正式提交。</p>
        <p class="ws-side-note">Shift + Enter 运行当前代码格。</p>
      </template>

      <!-- S20: 普通独立实验侧栏 -->
      <template v-else>
        <div class="ws-side-switcher-wrap">
          <button type="button" class="ws-side-switcher" @click="backToCatalog(dismiss)">
            <span class="ws-side-switcher-label">实验内容</span>
            <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
          </button>
        </div>

        <template v-if="visibleOutline.length">
          <div class="ws-side-heading-row"><p class="ws-side-heading">本次实验</p></div>
          <nav class="ws-side-links" aria-label="实验大纲">
            <button
              v-for="item in visibleOutline"
              :key="item.id"
              type="button"
              class="ws-side-link"
              @click="jumpCell(item.id, dismiss)"
            >
              <span><span class="outline-num">{{ item.num }}</span> {{ item.label }}</span>
            </button>
          </nav>
        </template>

        <div class="ws-side-heading-row"><p class="ws-side-heading">记录与环境</p></div>
        <nav class="ws-side-links" aria-label="记录与环境导航">
          <button type="button" class="ws-side-link" @click="jumpSection('submit', dismiss)">提交与反馈</button>
          <button type="button" class="ws-side-link" @click="jumpSection('env', dismiss)">运行环境</button>
        </nav>

        <div class="ws-side-rule"></div>
        <div class="ws-side-heading-row" style="margin-top:0"><p class="ws-side-heading is-strong">快捷键</p></div>
        <p class="ws-side-note">Shift + Enter 运行当前代码格。</p>
      </template>
    </template>

    <!-- 保留 preserveRouteView: true，不加 :key，由 NotebookPlayer.onBeforeRouteUpdate 原地切换 -->
    <NotebookPlayer ref="playerRef" mode="module" :entry-id="moduleId" :context-label="contextLabel" />
  </AppLayout>
</template>

<style scoped>
.outline-num {
  display: inline-block;
  width: 22px;
  font-family: var(--ws-font-mono);
  font-size: 12px;
  color: var(--ws-muted);
}

.tone-passed { color: var(--ws-primary); }
.tone-failed { color: var(--ws-danger); }
.tone-stale { color: var(--ws-warning); }
</style>
