<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import StudioEditor from '../../components/notebook/StudioEditor.vue'

const route = useRoute()
const templateId = computed(() => route.params.lid)
const prefix = computed(() => (route.path.startsWith('/admin') ? '/admin' : '/teacher'))
// Course Studio keeps its own return point; administrator reuse keeps the legacy shell.
const backTo = computed(() => `${prefix.value}/courses/${route.params.id}/manage`)
</script>

<template>
  <AppLayout content-mode="workspace" hide-sidebar>
    <StudioEditor :template-id="templateId" :back-to="backTo" />
  </AppLayout>
</template>
