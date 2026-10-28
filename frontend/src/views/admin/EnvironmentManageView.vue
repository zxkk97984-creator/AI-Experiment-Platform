<script setup>
import LabRuntimePanel from '../../components/labs/LabRuntimePanel.vue'
// 环境档位管理（管理员）——一个页面三个 tab：
// 环境档位（档位 + 不可变版本）/ 构建任务（轮询 + 脱敏日志 + 重试）/ 库清单（受控包目录）
import { computed, ref } from 'vue'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import ProfilePanel from '../../components/admin/environment/ProfilePanel.vue'
import BuildTaskPanel from '../../components/admin/environment/BuildTaskPanel.vue'
import PackageCatalogPanel from '../../components/admin/environment/PackageCatalogPanel.vue'

const allTabs = [
  { key: 'profiles', label: '环境档位', icon: 'cube' },
  { key: 'builds', label: '构建任务', icon: 'server' },
  { key: 'packages', label: '库清单', icon: 'folder' },
]
const showLegacyTabs = ref(true)
const tabs = computed(() => allTabs.map((tab) => (
  tab.key === 'packages' && !showLegacyTabs.value
    ? { ...tab, label: '库清单（审计）' }
    : tab
)))
const activeTab = ref('profiles')

function handleV2Detected() {
  showLegacyTabs.value = false
  activeTab.value = 'profiles'
}
</script>

<template>
  <AppLayout content-mode="list">
    <div class="page">
      <!-- ── Page Head ─────────────────────────────────────────────────── -->
      <header class="page-head">
        <div>
          <h1 class="page-title">环境档位管理</h1>
          <p class="page-sub">管理员维护不可变判题/实验环境：受控包目录 → 档位版本 → 构建与镜像审计</p>
        </div>
      </header>
      <LabRuntimePanel />

      <!-- ── Tabs ─────────────────────────────────────────────────────── -->
      <nav class="tabs env-tabs" role="tablist" aria-label="环境管理栏目">
        <button
          v-for="t in tabs" :key="t.key"
          type="button"
          class="tab tab-btn"
          :class="{ active: activeTab === t.key }"
          role="tab"
          :aria-selected="activeTab === t.key ? 'true' : 'false'"
          @click="activeTab = t.key"
        ><AppIcon :name="t.icon" :size="15" />{{ t.label }}</button>
      </nav>

      <!-- ── Tab panels（v-if：切换即卸载，构建轮询随组件销毁停止） ──── -->
      <ProfilePanel v-if="activeTab === 'profiles'" @v2-detected="handleV2Detected" />
      <BuildTaskPanel v-else-if="activeTab === 'builds'" />
      <PackageCatalogPanel v-else-if="activeTab === 'packages'" :read-only="!showLegacyTabs" />
    </div>
  </AppLayout>
</template>

<style scoped>
.page { display: flex; flex-direction: column; gap: 24px; }

/* ── Page Head ─────────────────────────────────────────────────────── */
.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; }
.page-title {
  font-size: 28px; font-weight: 700;
  color: var(--fg); letter-spacing: -0.02em; line-height: 1.15;
  margin: 0 0 6px;
}
.page-sub { font-size: var(--text-sm); color: var(--muted); margin: 0; }

/* ── Tab bar ───────────────────────────────────────────────────────── */
.env-tabs { width: 100%; overflow-x: auto; }
.env-tabs .tab { flex: none; }

@media (max-width: 768px) {
  .page-head { flex-direction: column; }
  .page-title { font-size: 24px; }
}
</style>
