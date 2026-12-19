<script setup>
// CourseIdentity：课程身份块——封面图（或克制的语义图标占位）+ 标题 + 元信息插槽。
// Python 类课程使用 Python 品牌图标（logos 集）；其余按稳定标题关键词选库图标。
// 有封面 URL 且未加载失败时优先显示封面，否则回退语义图标与浅色底块。

import { computed, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'

const props = defineProps({
  title: { type: String, default: '' },
  meta: { type: String, default: '' },
  coverUrl: { type: String, default: '' },
  compact: { type: Boolean, default: false },
})

const coverFailed = ref(false)
watch(() => props.coverUrl, () => { coverFailed.value = false })

const KEYWORD_ICONS = [
  { re: /机器|数据|分析|挖掘|人工智能|深度|统计|算法/, icon: 'chart' },
  { re: /编程|代码|开发|软件|网络|系统|前端|后端/, icon: 'code' },
  { re: /实验|实践|工程|项目/, icon: 'experiment' },
  { re: /数学|概率|线性代数|微积分/, icon: 'clipboard' },
  { re: /英语|语言|写作|人文|历史/, icon: 'book' },
]

const TILE_TONES = {
  python: 'tone-neutral',
  chart: 'tone-info',
  code: 'tone-neutral',
  experiment: 'tone-primary',
  clipboard: 'tone-warning',
  book: 'tone-neutral',
  course: 'tone-neutral',
}

const iconName = computed(() => {
  const title = props.title || ''
  if (/python/i.test(title)) return 'python'
  const hit = KEYWORD_ICONS.find((k) => k.re.test(title))
  return hit ? hit.icon : 'course'
})

const tileTone = computed(() => TILE_TONES[iconName.value] || 'tone-neutral')
const iconSize = computed(() => (props.compact ? 20 : 24))
</script>

<template>
  <div class="course-identity" :class="{ 'is-compact': compact }">
    <img
      v-if="coverUrl && !coverFailed"
      class="course-identity__cover"
      :src="coverUrl"
      :alt="`${title}课程封面`"
      @error="coverFailed = true"
    />
    <span v-else class="course-identity__icon" :class="tileTone" aria-hidden="true">
      <AppIcon :name="iconName" :size="iconSize" />
    </span>
    <div class="course-identity__text">
      <h3 class="course-identity__title">{{ title }}</h3>
      <div v-if="meta || $slots.default" class="course-identity__meta">
        <slot>{{ meta }}</slot>
      </div>
    </div>
  </div>
</template>

<style scoped>
.course-identity {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.course-identity.is-compact {
  gap: 12px;
}

.course-identity__icon,
.course-identity__cover {
  flex-shrink: 0;
  width: 56px;
  height: 56px;
  border-radius: var(--ws-radius, 4px);
  border: 1px solid var(--ws-border, var(--border));
}

.course-identity.is-compact .course-identity__icon,
.course-identity.is-compact .course-identity__cover {
  width: 40px;
  height: 40px;
}

.course-identity__icon {
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-primary, #136548);
  display: flex;
  align-items: center;
  justify-content: center;
}

.course-identity__cover {
  display: block;
  object-fit: contain;
  background: var(--ws-surface-subtle, #f6f6f2);
}

.course-identity__icon.tone-neutral {
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
}

.course-identity__icon.tone-primary {
  background: var(--ws-selected, #e1ebe3);
  color: var(--ws-primary, #136548);
}

.course-identity__icon.tone-info {
  background: var(--ws-info-bg, #edf3f8);
  color: var(--ws-info, #3e6a9a);
}

.course-identity__icon.tone-warning {
  background: var(--ws-warning-bg, #fff6df);
  color: var(--ws-warning, #9a5a16);
}

.course-identity__text {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.course-identity__title {
  margin: 0;
  font-family: var(--ws-font-body, var(--font-body));
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.course-identity.is-compact .course-identity__title {
  font-size: 14px;
}

.course-identity__meta {
  font-size: var(--ws-secondary-size, 13px);
  color: var(--ws-muted, var(--muted));
  line-height: 1.45;
  overflow-wrap: anywhere;
}
</style>
