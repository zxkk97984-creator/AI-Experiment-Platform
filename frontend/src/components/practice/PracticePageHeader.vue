<script setup>
import PracticeNavigation from './PracticeNavigation.vue'

defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  /** StudentSidebar already renders the practice navigation; keep false on S36/S39/S41 to avoid duplication. */
  showNav: { type: Boolean, default: false },
})
</script>

<template>
  <header class="practice-page-header">
    <div class="ws-page-head practice-heading-row">
      <div class="practice-heading-copy">
        <h1 class="ws-page-title">{{ title }}</h1>
        <p v-if="description || $slots.description" class="ws-page-sub practice-description">
          <slot name="description">{{ description }}</slot>
        </p>
      </div>
      <div v-if="$slots.default" class="ws-page-actions practice-heading-actions">
        <slot />
      </div>
    </div>
    <PracticeNavigation v-if="showNav" mode="tabs" />
  </header>
</template>

<style scoped>
.practice-page-header {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.practice-heading-row {
  margin-bottom: 0;
  align-items: center;
}

.practice-heading-copy {
  min-width: 0;
}

.practice-description {
  margin: 8px 0 0;
  line-height: 1.6;
}

.practice-heading-actions:empty {
  display: none;
}

@media (max-width: 720px) {
  .practice-heading-row {
    align-items: flex-start;
  }
}
</style>
