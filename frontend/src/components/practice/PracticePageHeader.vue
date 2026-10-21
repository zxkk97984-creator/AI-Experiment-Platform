<script setup>
import PracticeNavigation from './PracticeNavigation.vue'
import './practiceStudent.css'
defineProps({ title: { type: String, required: true }, description: { type: String, default: '' } })
</script>
<template>
  <header class="practice-page-header">
    <div class="practice-heading-row"><div><p class="practice-eyebrow">自主练习 · PYTHON</p><h1>{{ title }}</h1><p class="practice-description">{{ description }}</p></div><div class="practice-heading-actions"><slot /></div></div>
    <PracticeNavigation />
  </header>
</template>
