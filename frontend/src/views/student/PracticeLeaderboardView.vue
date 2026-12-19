<script setup>
// 学生练习排行榜：全平台榜 / 行政班榜 × 普通测试 / AI 综合。
// 复用共享只读组件 PracticeScopeBoard（student+teacher），此处仅用 :deep() 对齐学生端 S41 视觉。
// 榜单只展示服务端提供的化名与排名，不展示学号、源码或他人评分详情。
import AppLayout from '../../components/layout/AppLayout.vue'
import PracticePageHeader from '../../components/practice/PracticePageHeader.vue'
import PracticeScopeBoard from '../../components/practice/PracticeScopeBoard.vue'
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page practice-board">
      <PracticePageHeader title="练习排行榜">
        <template #description>
          <span>全平台以化名展示</span>
          <span class="sub-sep" aria-hidden="true">/</span>
          <span>只统计自主练习</span>
        </template>
      </PracticePageHeader>
      <PracticeScopeBoard show-opt-in />
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-board {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.sub-sep {
  color: var(--ws-border-strong);
}

/* Align shared PracticeScopeBoard & PracticeLeaderboardTable to S41 without editing teacher-shared components. */
.practice-board :deep(.practice-notice) {
  border: 0;
  border-left: 3px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  padding: 12px 16px;
  background: var(--ws-surface-subtle);
}

.practice-board :deep(.practice-notice.is-warning) {
  border-left-color: #b67b25;
  background: var(--ws-warning-bg);
}

.practice-board :deep(.practice-notice.is-danger) {
  border-left-color: var(--ws-danger);
  background: var(--ws-danger-bg);
}

.practice-board :deep(.practice-notice.is-info) {
  border-left-color: var(--ws-info);
  background: var(--ws-info-bg);
}

.practice-board :deep(.leaderboard-toolbar) {
  flex-direction: column;
  align-items: stretch;
  gap: 14px;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
}

.practice-board :deep(.scope-switch) {
  display: flex;
  gap: 24px;
  padding: 0;
  border-radius: 0;
  border-bottom: 1px solid var(--ws-border);
  background: transparent;
}

.practice-board :deep(.scope-switch button) {
  position: relative;
  min-height: 42px;
  padding: 0 2px;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ws-muted);
  font-size: 14px;
  font-weight: 500;
  box-shadow: none;
}

.practice-board :deep(.scope-switch button:hover) {
  color: var(--ws-primary);
}

.practice-board :deep(.scope-switch button.active) {
  color: var(--ws-primary);
  background: transparent;
  box-shadow: none;
  font-weight: 600;
}

.practice-board :deep(.scope-switch button.active::after) {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3px;
  background: var(--ws-primary);
}

.practice-board :deep(.toolbar-context) {
  justify-content: flex-start;
  gap: 10px;
}

.practice-board :deep(.board-switch) {
  padding: 2px;
  border: 1px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
}

.practice-board :deep(.board-switch button) {
  min-height: 32px;
  padding: 4px 12px;
  border-radius: 2px;
  color: var(--ws-muted);
  font-size: 13px;
}

.practice-board :deep(.board-switch button.active) {
  background: var(--ws-canvas);
  color: var(--ws-primary);
  box-shadow: none;
  font-weight: 600;
}

.practice-board :deep(.refresh) {
  margin-left: auto;
  min-height: 37px;
  padding: 0 14px;
  border: 1px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  color: var(--ws-ink);
  font-size: 13px;
}

.practice-board :deep(.refresh:hover:not(:disabled)) {
  border-color: #8f9e96;
  background: #f8f9f6;
}

.practice-board :deep(.podium article) {
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  box-shadow: none;
}

.practice-board :deep(.podium article.place-1) {
  border-color: var(--ws-border);
  border-left: 3px solid var(--ws-primary);
  background: #f7faf8;
}

.practice-board :deep(.podium article.mine) {
  border-left: 3px solid var(--ws-primary);
  background: var(--ws-selected);
  box-shadow: none;
}

.practice-board :deep(.me-summary) {
  padding: 14px 0;
  border: 0;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
  border-radius: 0;
  background: transparent;
}

.practice-board :deep(.me-summary .btn) {
  min-height: 34px;
  padding: 0 14px;
  border: 1px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  color: var(--ws-ink);
}

.practice-board :deep(.leaderboard) {
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}

.practice-board :deep(.ds-table) {
  border-collapse: separate;
  border-spacing: 0;
}

.practice-board :deep(.ds-table thead th) {
  height: var(--ws-table-head-h);
  padding: 0 14px;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
  font-size: 13px;
  font-weight: 500;
}

.practice-board :deep(.ds-table tbody td) {
  height: var(--ws-row-h);
  padding: 10px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-canvas);
  color: var(--ws-ink);
}

.practice-board :deep(.ds-table tbody tr:hover td) {
  background: #fafaf7;
}

.practice-board :deep(.ds-table tbody tr.is-me td) {
  background: #f2f7f3;
}

.practice-board :deep(.ds-table tbody tr.is-me td:first-child) {
  box-shadow: inset 3px 0 0 var(--ws-primary);
}

.practice-board :deep(.me-tag) {
  background: var(--ws-selected);
  color: var(--ws-primary);
  border-radius: var(--ws-radius);
}

.practice-board :deep(.score) {
  color: var(--ws-ink);
}

@media (max-width: 720px) {
  .practice-board :deep(.refresh) {
    margin-left: 0;
  }
}
</style>
