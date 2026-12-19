<script setup>
// 环境档位管理（管理员）——与 AdminSidebar `?tab=` 同步：
// profiles（环境档位）/ builds（构建任务）/ packages（库清单）/ resources（实验训练资源与队列）
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import LabRuntimePanel from '../../components/labs/LabRuntimePanel.vue'
import ProfilePanel from '../../components/admin/environment/ProfilePanel.vue'
import BuildTaskPanel from '../../components/admin/environment/BuildTaskPanel.vue'
import PackageCatalogPanel from '../../components/admin/environment/PackageCatalogPanel.vue'
import { environmentsAPI } from '../../api/environments.js'

const route = useRoute()
const router = useRouter()

const VALID_TABS = new Set(['profiles', 'builds', 'packages', 'resources'])
const baseTabs = [
  { key: 'profiles', label: '环境档位' },
  { key: 'builds', label: '构建任务' },
  { key: 'packages', label: '库清单' },
]

function resolveTab(raw) {
  const value = Array.isArray(raw) ? raw[0] : raw
  return VALID_TABS.has(value) ? value : 'profiles'
}

const showLegacyTabs = ref(true)
const activeTab = ref(resolveTab(route?.query?.tab))
const runtimeRef = ref(null)

const tabs = computed(() => baseTabs.map((tab) => (
  tab.key === 'packages' && !showLegacyTabs.value
    ? { ...tab, label: '库清单（审计）' }
    : tab
)))

const pageTitle = computed(() => ({
  profiles: '环境档位管理',
  builds: '构建任务',
  packages: '库清单',
  resources: '实验训练资源与队列',
}[activeTab.value] || '环境档位管理'))

const pageSub = computed(() => {
  if (activeTab.value === 'builds') return '持续更新正在处理的构建任务（排队或构建中每 2 秒刷新）。'
  if (activeTab.value === 'packages') {
    return showLegacyTabs.value
      ? '受控包目录：包名、版本与 import 名严格校验。'
      : '当前环境编辑器使用只读审计视图。'
  }
  if (activeTab.value === 'resources') {
    return runtimeRef.value?.updatedAt
      ? `当前生效的部署配置 / ${runtimeRef.value.updatedAt} 更新`
      : '当前生效的部署配置'
  }
  return '判题与实验共用的运行环境。'
})

function selectTab(nextKey) {
  const resolved = resolveTab(nextKey)
  if (activeTab.value === resolved) return
  activeTab.value = resolved
  if (router?.replace) {
    const query = resolved === 'profiles' ? {} : { tab: resolved }
    router.replace({ path: '/admin/environments', query }).catch(() => {})
  }
}

function handleV2Detected() {
  showLegacyTabs.value = false
}

function refreshRuntime() {
  runtimeRef.value?.load?.()
}

watch(() => route?.query?.tab, (next) => {
  const resolved = resolveTab(next)
  if (resolved !== activeTab.value) activeTab.value = resolved
})

// 直接深链到 builds/packages/resources 时也探测 V2 能力，确保库清单在 V2 下严格只读。
onMounted(async () => {
  if (activeTab.value !== 'profiles' && typeof environmentsAPI.getEditorOptions === 'function') {
    const probe = await Promise.resolve(environmentsAPI.getEditorOptions()).catch(() => null)
    if (probe?.data) showLegacyTabs.value = false
  }
})
</script>

<template>
  <AppLayout content-mode="list" :mobile-title="pageTitle">
    <div class="ws-page env-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">{{ pageTitle }}</h1>
          <p class="ws-page-sub">{{ pageSub }}</p>
        </div>
        <div v-if="activeTab === 'resources'" class="ws-page-actions">
          <button type="button" class="ws-btn ws-btn-ghost" @click="selectTab('profiles')">
            <AppIcon name="back" :size="14" aria-hidden="true" />环境档位
          </button>
          <button type="button" class="ws-btn" :disabled="Boolean(runtimeRef?.loading)" @click="refreshRuntime">
            <AppIcon name="refresh" :size="15" aria-hidden="true" />刷新资源状态
          </button>
        </div>
      </header>

      <div v-if="activeTab !== 'resources'" class="env-tab-bar">
        <nav class="ws-tabs env-tabs" role="tablist" aria-label="环境管理栏目">
          <button
            v-for="t in tabs"
            :key="t.key"
            type="button"
            class="ws-tab tab-btn"
            :class="{ 'is-active': activeTab === t.key, active: activeTab === t.key }"
            role="tab"
            :aria-selected="activeTab === t.key ? 'true' : 'false'"
            @click="selectTab(t.key)"
          >
            {{ t.label }}
          </button>
        </nav>
        <button type="button" class="ws-link runtime-jump" @click="selectTab('resources')">
          实验训练资源与队列 <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
        </button>
      </div>

      <!-- v-if：切换即卸载，构建轮询随组件销毁立即停止 -->
      <ProfilePanel
        v-if="activeTab === 'profiles'"
        @v2-detected="handleV2Detected"
        @open-builds="selectTab('builds')"
      />
      <BuildTaskPanel
        v-else-if="activeTab === 'builds'"
        @open-profiles="selectTab('profiles')"
      />
      <PackageCatalogPanel
        v-else-if="activeTab === 'packages'"
        :read-only="!showLegacyTabs"
      />
      <LabRuntimePanel
        v-else-if="activeTab === 'resources'"
        ref="runtimeRef"
        standalone
      />
    </div>
  </AppLayout>
</template>

<style scoped>
.env-page { display: flex; flex-direction: column; gap: 20px; }
.env-tab-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  border-bottom: 1px solid var(--ws-border);
  flex-wrap: wrap;
}
.env-tabs { border-bottom: 0; }
.runtime-jump { font-size: var(--ws-secondary-size); padding: 8px 0; white-space: nowrap; }
</style>
