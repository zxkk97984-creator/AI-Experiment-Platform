<script setup>
// 学生练习排行榜（批次 6）：全平台榜 / 班内榜 × 普通测试榜 / AI 综合榜，
// 支持「只看我的名次（前后各 3 名）」与全平台榜主动加入/退出。
// 榜单只展示聚合与化名：不展示学号、源码或他人评分详情，也不做末位展示。
import PracticePageHeader from '../../components/practice/PracticePageHeader.vue'
import AppLayout from '../../components/layout/AppLayout.vue'
import PracticeScopeBoard from '../../components/practice/PracticeScopeBoard.vue'
</script>

<template>
  <AppLayout content-mode="list">
    <section class="practice-board student-practice">
      <PracticePageHeader title="练习排行榜" description="与同学一起进步。练习排名独立于课程总评，全平台以化名展示。" />
      <PracticeScopeBoard show-opt-in />
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-board { display: flex; flex-direction: column; gap: var(--space-4); }
</style>
