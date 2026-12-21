<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import AdministrativeClassesPanel from '../../components/admin/AdministrativeClassesPanel.vue'
import AcademicTermsPanel from '../../components/admin/AcademicTermsPanel.vue'
import AdministrativeMigrationPanel from '../../components/admin/AdministrativeMigrationPanel.vue'
import '../../components/admin/administrative.css'

const route = useRoute()
const router = useRouter()

const tabs = [
  {
    id: 'classes',
    label: '专业与行政班',
    heading: '专业与行政班',
    description: '行政班跨学期保留，用于维护学生长期学籍归属；课程教学名单请前往授课安排。',
  },
  {
    id: 'terms',
    label: '学期',
    heading: '学期管理',
    description: '设置教学起止日期与学期状态；关闭学期不会归档行政班。',
  },
  {
    id: 'migration',
    label: '旧数据归属核对',
    heading: '旧数据归属核对',
    description: '核对旧班级成员的行政归属。旧班级仅作来源依据，不自动猜测专业年级，不修改教学班或历史成绩。',
  },
]

const tab = computed(() => (tabs.some(item => item.id === route.query.tab) ? route.query.tab : 'classes'))
const activeMeta = computed(() => tabs.find(item => item.id === tab.value) || tabs[0])

const classesPanel = ref(null)
const termsPanel = ref(null)
const migrationPanel = ref(null)
const classesState = ref({ hasActiveMajors: true, loading: false })
const migrationBusy = ref(false)

watch(tab, () => {
  migrationBusy.value = false
})

function selectTab(id) {
  router.push({ path: '/admin/academics', query: id === 'classes' ? {} : { tab: id } })
}
</script>

<template>
  <AppLayout content-mode="list" :mobile-title="activeMeta.heading">
    <section class="ws-page administrative-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">{{ activeMeta.heading }}</h1>
          <p class="ws-page-sub">{{ activeMeta.description }}</p>
        </div>
        <div class="ws-page-actions">
          <template v-if="tab === 'classes'">
            <button type="button" class="ws-btn" @click="classesPanel?.openCreateMajor?.()">新建专业</button>
            <button
              type="button"
              class="ws-btn ws-btn-primary"
              :disabled="!classesState.hasActiveMajors"
              :title="!classesState.hasActiveMajors ? '请先新建在用专业后再创建行政班' : undefined"
              @click="classesPanel?.openCreateClass?.()"
            >
              <AppIcon name="plus" :size="15" aria-hidden="true" />
              新建行政班
            </button>
          </template>
          <button
            v-else-if="tab === 'terms'"
            type="button"
            class="ws-btn ws-btn-primary"
            @click="termsPanel?.openCreate?.()"
          >
            <AppIcon name="plus" :size="15" aria-hidden="true" />
            新建学期
          </button>
          <button
            v-else
            type="button"
            class="ws-btn"
            :disabled="migrationBusy"
            @click="migrationPanel?.refresh?.()"
          >
            刷新清单
          </button>
        </div>
      </header>

      <nav class="ws-tabs acad-tabs" aria-label="教务管理栏目">
        <button
          v-for="item in tabs"
          :key="item.id"
          type="button"
          class="ws-tab"
          :class="{ 'is-active': tab === item.id }"
          :aria-current="tab === item.id ? 'page' : undefined"
          @click="selectTab(item.id)"
        >
          {{ item.label }}
        </button>
      </nav>

      <AdministrativeClassesPanel
        v-if="tab === 'classes'"
        ref="classesPanel"
        embedded
        @state-change="classesState = $event"
      />
      <AcademicTermsPanel
        v-else-if="tab === 'terms'"
        ref="termsPanel"
        embedded
      />
      <AdministrativeMigrationPanel
        v-else
        ref="migrationPanel"
        embedded
        @busy-change="migrationBusy = $event"
      />
    </section>
  </AppLayout>
</template>
