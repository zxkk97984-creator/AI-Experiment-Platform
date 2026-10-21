<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const items = [
  { path: '/student/practice', label: '练习题库' },
  { path: '/student/practice/mine', label: '练习记录' },
  { path: '/student/practice/leaderboard', label: '排行榜' },
]
const active = computed(() => route.path.includes('/submissions/') ? '/student/practice/mine'
  : items.find(item => item.path === route.path)?.path || '/student/practice')
</script>

<template>
  <nav class="tabs practice-navigation" aria-label="自主练习栏目">
    <RouterLink v-for="item in items" :key="item.path" :to="item.path" class="tab"
      :class="{ active: active === item.path }" :aria-current="active === item.path ? 'page' : undefined">
      {{ item.label }}
    </RouterLink>
  </nav>
</template>

<style scoped>
.practice-navigation { min-height: 44px; flex-shrink: 0; overflow-x: auto; overflow-y: hidden; }
.practice-navigation .tab { flex-shrink: 0; text-decoration: none; }
.practice-navigation .tab.active::after { bottom: 0; }
</style>
