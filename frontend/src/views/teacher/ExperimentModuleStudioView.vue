<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import StudioEditor from '../../components/notebook/StudioEditor.vue'
import { readString, safeInternalPath } from '../../components/submission/queryState.js'

const route = useRoute()
const templateId = computed(() => route.params.lid)
const prefix = computed(() => (route.path.startsWith('/admin') ? '/admin' : '/teacher'))
const backTo = computed(() => {
  const candidate = safeInternalPath(readString(route.query?.return_to, ''))
  if (candidate && (candidate === prefix.value || candidate.startsWith(`${prefix.value}/`) || candidate.startsWith(`${prefix.value}?`))) {
    return candidate
  }
  return `${prefix.value}/experiments`
})
</script>

<template>
  <AppLayout content-mode="workspace" hide-sidebar>
    <StudioEditor :template-id="templateId" :back-to="backTo" />
  </AppLayout>
</template>
