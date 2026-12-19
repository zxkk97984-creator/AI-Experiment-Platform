<script setup>
// StudentCourseTabs：课程详情 8 栏水平下划线标签条（S03–S11）。
// 激活项使用墨绿 #136548 下划线，无 pill 背景；支持方向键、Home/End 焦点切换。

import { computed, ref } from 'vue'

const props = defineProps({
  active: { type: String, default: 'overview' },
  gradeOnly: Boolean,
})

const emit = defineEmits(['change'])

const TABS = [
  { key: 'overview', label: '概览' },
  { key: 'chapters', label: '章节内容' },
  { key: 'assignments', label: '作业' },
  { key: 'experiments', label: '实验' },
  { key: 'exams', label: '考试' },
  { key: 'announcements', label: '公告' },
  { key: 'materials', label: '课程资料' },
  { key: 'grades', label: '课程成绩' },
]

const listRef = ref(null)
const visibleTabs = computed(() => (props.gradeOnly ? TABS.filter(item => item.key === 'grades') : TABS))

function onKeydown(event) {
  const buttons = [...(listRef.value?.querySelectorAll('button[role="tab"]') || [])]
  if (!buttons.length) return
  const index = buttons.indexOf(event.currentTarget)
  if (index < 0) return
  let nextIndex = -1
  if (event.key === 'ArrowRight') nextIndex = (index + 1) % buttons.length
  else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + buttons.length) % buttons.length
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = buttons.length - 1
  if (nextIndex < 0) return
  event.preventDefault()
  buttons[nextIndex]?.focus?.()
  const targetTab = visibleTabs.value[nextIndex]
  if (targetTab && targetTab.key !== props.active) emit('change', targetTab.key)
}
</script>

<template>
  <nav ref="listRef" class="tabs ws-tabs course-tabs" role="tablist" aria-label="课程栏目">
    <button
      v-for="t in visibleTabs"
      :key="t.key"
      type="button"
      class="tab ws-tab course-tab"
      :class="{ active: active === t.key, 'is-active': active === t.key }"
      role="tab"
      :aria-selected="active === t.key"
      @click="$emit('change', t.key)"
      @keydown="onKeydown"
    >
      {{ t.label }}
    </button>
  </nav>
</template>

<style scoped>
.course-tabs {
  display: flex;
  align-items: center;
  gap: 28px;
  height: auto;
  min-height: 44px;
  padding: 0;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  border-radius: 0;
  box-shadow: none;
  overflow-x: auto;
  scrollbar-width: none;
}

.course-tabs::-webkit-scrollbar {
  display: none;
}

.course-tab {
  position: relative;
  flex-shrink: 0;
  min-height: 44px;
  padding: 0 2px;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ws-muted, #596862);
  font-size: 15px;
  font-weight: 400;
  white-space: nowrap;
  cursor: pointer;
}

.course-tab:hover {
  color: var(--ws-primary, #136548);
  background: transparent;
}

.course-tab.active,
.course-tab.is-active {
  color: var(--ws-primary, #136548);
  font-weight: 600;
  background: transparent;
}

.course-tab.active::after,
.course-tab.is-active::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3px;
  background: var(--ws-primary, #136548);
}

@media (max-width: 720px) {
  .course-tabs {
    gap: 20px;
  }
  .course-tab {
    font-size: 14px;
  }
}
</style>
