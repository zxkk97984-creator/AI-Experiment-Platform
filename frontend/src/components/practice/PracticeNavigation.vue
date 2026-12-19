<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../ui/AppIcon.vue'
import { requestNavigation } from '../../composables/useLeaveGuard.js'
import {
  STUDENT_PRACTICE_LINKS,
  STUDENT_SECTION_SWITCHER,
  isStudentPracticeLinkActive,
} from '../student/layout/studentNavigation.js'

const props = defineProps({
  /** 'tabs' (legacy inline tab strip) or 'sidebar' (contextual StudentSidebar slot matching S36/S39/S40/S41/S46). */
  mode: {
    type: String,
    default: 'tabs',
    validator: value => ['tabs', 'sidebar'].includes(value),
  },
  /** Available knowledge-point tags returned strictly by the API. Never hardcoded. */
  tags: { type: Array, default: () => [] },
  activeTag: { type: String, default: '' },
})

const emit = defineEmits(['navigate', 'select-tag'])

const route = useRoute()
const router = useRouter()

const switcherOpen = ref(false)
const switcherBtn = ref(null)
const switcherMenu = ref(null)

const visibleTags = computed(() => (
  Array.isArray(props.tags) ? props.tags.filter(t => typeof t === 'string' && t.trim()) : []
))

function isActive(item) {
  return isStudentPracticeLinkActive(item, route)
}

function toggleSwitcher() {
  switcherOpen.value = !switcherOpen.value
  if (switcherOpen.value) {
    nextTick(() => {
      const target = switcherMenu.value?.querySelector('.is-selected')
        || switcherMenu.value?.querySelector('button')
      target?.focus?.()
    })
  }
}

function closeSwitcher({ restore = false } = {}) {
  if (!switcherOpen.value) return
  switcherOpen.value = false
  if (restore) nextTick(() => switcherBtn.value?.focus?.())
}

function onSwitcherKey(event) {
  const items = [...(switcherMenu.value?.querySelectorAll('button:not(:disabled)') || [])]
  const index = items.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeSwitcher({ restore: true })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!items.length) return
    items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus?.()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    items[event.key === 'Home' ? 0 : items.length - 1]?.focus?.()
  } else if (event.key === 'Tab') {
    closeSwitcher({ restore: false })
  }
}

function chooseSection(section) {
  closeSwitcher({ restore: false })
  emit('navigate')
  requestNavigation(() => router.push(section.to), { actionLabel: '切换栏目' })
}

function navigateTo(to) {
  emit('navigate')
  requestNavigation(() => router.push(to), { actionLabel: '切换页面' })
}

function chooseTag(tag) {
  emit('select-tag', tag)
}

function onOutside(event) {
  if (switcherOpen.value && !switcherBtn.value?.contains(event.target) && !switcherMenu.value?.contains(event.target)) {
    closeSwitcher({ restore: false })
  }
}

watch(() => route.fullPath, () => closeSwitcher({ restore: false }))

onMounted(() => {
  if (props.mode === 'sidebar') {
    document.addEventListener('pointerdown', onOutside, true)
  }
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutside, true)
})
</script>

<template>
  <template v-if="mode === 'sidebar'">
    <div class="ws-side-switcher-wrap">
      <button
        ref="switcherBtn"
        type="button"
        class="ws-side-switcher"
        aria-haspopup="menu"
        :aria-expanded="switcherOpen"
        @click="toggleSwitcher"
      >
        <span class="ws-side-switcher-label">自主练习</span>
        <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
      </button>
      <div
        v-if="switcherOpen"
        ref="switcherMenu"
        class="ws-menu ws-side-menu-inline"
        role="menu"
        aria-label="切换栏目"
        @keydown="onSwitcherKey"
      >
        <button
          v-for="sec in STUDENT_SECTION_SWITCHER"
          :key="sec.key"
          type="button"
          role="menuitem"
          class="ws-menu-item"
          :class="{ 'is-selected': sec.key === 'practice' }"
          @click="chooseSection(sec)"
        >
          <span>{{ sec.label }}</span>
          <AppIcon v-if="sec.key === 'practice'" name="check" :size="15" aria-hidden="true" />
        </button>
      </div>
    </div>

    <div class="ws-side-heading-row">
      <p class="ws-side-heading">练习空间</p>
    </div>
    <nav class="ws-side-links" aria-label="自主练习导航">
      <button
        v-for="item in STUDENT_PRACTICE_LINKS"
        :key="item.to"
        type="button"
        class="ws-side-link"
        :class="{ 'is-active': isActive(item) }"
        :aria-current="isActive(item) ? 'page' : undefined"
        @click="navigateTo(item.to)"
      >
        {{ item.label }}
      </button>
    </nav>

    <template v-if="visibleTags.length">
      <div class="ws-side-heading-row">
        <p class="ws-side-heading">常用知识点</p>
      </div>
      <div class="ws-side-links practice-side-tags" role="group" aria-label="按常用知识点筛选">
        <button
          v-for="tag in visibleTags"
          :key="tag"
          type="button"
          class="ws-side-link"
          :class="{ 'is-active': activeTag === tag }"
          :aria-pressed="activeTag === tag"
          @click="chooseTag(tag)"
        >
          <span class="practice-side-tag-text">{{ tag }}</span>
        </button>
      </div>
    </template>

    <div class="ws-side-rule"></div>
    <div class="ws-side-heading-row" style="margin-top:0">
      <p class="ws-side-heading is-strong">成绩范围</p>
    </div>
    <p class="ws-side-note">自主练习独立计分，不计入课程总评。</p>
  </template>

  <nav v-else class="ws-tabs practice-navigation" aria-label="自主练习栏目">
    <RouterLink
      v-for="item in STUDENT_PRACTICE_LINKS"
      :key="item.to"
      :to="item.to"
      class="ws-tab"
      :class="{ 'is-active': isActive(item) }"
      :aria-current="isActive(item) ? 'page' : undefined"
    >
      {{ item.label }}
    </RouterLink>
  </nav>
</template>

<style scoped>
.practice-side-tags {
  max-height: 280px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.practice-side-tag-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.practice-navigation {
  flex-shrink: 0;
  overflow-x: auto;
  overflow-y: hidden;
}

.practice-navigation .ws-tab {
  flex-shrink: 0;
  text-decoration: none;
}
</style>
