<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AdministrativeClassesPanel from '../../components/admin/AdministrativeClassesPanel.vue'
import AcademicTermsPanel from '../../components/admin/AcademicTermsPanel.vue'
import AdministrativeMigrationPanel from '../../components/admin/AdministrativeMigrationPanel.vue'
import '../../components/admin/administrative.css'
const route=useRoute(),router=useRouter()
const tabs=[{id:'classes',label:'专业与行政班'},{id:'terms',label:'学期'},{id:'migration',label:'旧数据归属核对'}]
const tab=computed(()=>tabs.some(t=>t.id===route.query.tab)?route.query.tab:'classes')
function selectTab(id){router.push({path:'/admin/academics',query:id==='classes'?{}:{tab:id}})}
</script>
<template>
  <AppLayout content-mode="list"><section class="administrative-page"><header><h1>教务管理</h1><p class="admin-muted">行政班维护学生长期归属；课程教学名单请前往授课安排。</p></header><nav class="tabs" aria-label="教务管理栏目"><button v-for="item in tabs" :key="item.id" type="button" class="tab" :class="{active:tab===item.id}" :aria-current="tab===item.id?'page':undefined" @click="selectTab(item.id)">{{ item.label }}</button></nav><AdministrativeClassesPanel v-if="tab==='classes'" /><AcademicTermsPanel v-else-if="tab==='terms'" /><AdministrativeMigrationPanel v-else /></section></AppLayout>
</template>
