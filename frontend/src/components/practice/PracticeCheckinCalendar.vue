<script setup>
// 打卡日历（批次 6）：固定展示当月日期，高亮「有新增通关」的日期。
// 同一天多次通关只算一天；连续天数由后端按同一口径计算，前端只展示。
import { computed } from 'vue'

const props = defineProps({
  activeDates: { type: Array, default: () => [] },
  streakDays: { type: Number, default: 0 },
  today: { type: String, default: '' },
})

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']

const anchor = computed(() => {
  const raw = props.today ? new Date(`${props.today}T00:00:00Z`) : new Date()
  return Number.isNaN(raw.getTime()) ? new Date() : raw
})

const year = computed(() => anchor.value.getUTCFullYear())
const monthIndex = computed(() => anchor.value.getUTCMonth())
const monthLabel = computed(() => `${year.value} 年 ${monthIndex.value + 1} 月`)
const todayKey = computed(() => anchor.value.toISOString().slice(0, 10))

const cells = computed(() => {
  const firstWeekday = new Date(Date.UTC(year.value, monthIndex.value, 1)).getUTCDay()
  // getUTCDay: 0=周日；月历以周一开头
  const leading = (firstWeekday + 6) % 7
  const daysInMonth = new Date(Date.UTC(year.value, monthIndex.value + 1, 0)).getUTCDate()
  const active = new Set(props.activeDates)
  const list = Array.from({ length: leading }, () => ({ key: '', blank: true }))
  for (let day = 1; day <= daysInMonth; day += 1) {
    const key = `${year.value}-${String(monthIndex.value + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
    list.push({
      key,
      day,
      active: active.has(key),
      isToday: key === todayKey.value,
      future: key > todayKey.value,
    })
  }
  return list
})

const activeCount = computed(() => cells.value.filter((cell) => cell.active).length)
</script>

<template>
  <section class="checkin" aria-label="打卡日历">
    <header class="section-head">
      <h2 class="section-title">打卡日历</h2>
      <p class="section-sub">每日首次新增通关记 1 天，仅统计当月</p>
    </header>

    <div class="calendar">
      <div class="calendar-head">
        <p class="month">{{ monthLabel }}</p>
        <div class="chips">
          <span class="chip" :class="{ on: activeCount > 0 }">
            本月打卡 <b class="num">{{ activeCount }}</b> 天
          </span>
          <span class="chip">
            连续 <b class="num">{{ streakDays }}</b> 天
          </span>
        </div>
      </div>

      <ul class="weekdays" aria-hidden="true">
        <li v-for="name in WEEKDAYS" :key="name">{{ name }}</li>
      </ul>

      <ul class="grid">
        <li
          v-for="(cell, index) in cells"
          :key="cell.key || `empty-${index}`"
          class="day"
          :class="{ active: cell.active, blank: cell.blank, today: cell.isToday, future: cell.future }"
          :aria-hidden="cell.blank ? 'true' : undefined"
          :aria-label="cell.blank ? undefined : `${cell.key} ${cell.active ? '已打卡' : '未打卡'}`"
          :title="cell.blank ? undefined : `${cell.key} ${cell.active ? '已打卡' : '未打卡'}`"
        >{{ cell.blank ? '' : cell.day }}</li>
      </ul>

      <footer class="legend" aria-hidden="true">
        <span class="legend-item"><i class="swatch today"></i>今天</span>
        <span class="legend-item"><i class="swatch active"></i>已打卡</span>
        <span class="legend-item"><i class="swatch rest"></i>未打卡</span>
      </footer>
    </div>
  </section>
</template>

<style scoped>
.checkin { display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.section-head { display: flex; flex-direction: column; gap: var(--space-1); }
.section-title { margin: 0; font: 600 18px/1.35 var(--ws-font-title, var(--font-display)); color: var(--ws-ink, var(--fg)); }
.section-sub { margin: 0; color: var(--muted); font-size: var(--text-sm); }

.calendar {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  width: 100%;
  padding: 18px 20px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
}
.calendar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--border);
}
.month {
  margin: 0;
  font-family: var(--font-display);
  font-size: var(--text-xl);
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.2;
}
.chips { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.chip {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  height: 24px;
  padding: 0 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--surface-sunken);
  color: var(--muted);
  font-size: var(--text-xs);
  white-space: nowrap;
}
.chip .num {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--fg);
}
.chip.on { border-color: transparent; background: var(--accent-soft); color: var(--accent); }
.chip.on .num { color: var(--accent); }

.weekdays,
.grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.weekdays { padding-bottom: var(--space-2); border-bottom: 1px solid var(--border); }
.weekdays li {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  letter-spacing: 0.08em;
  line-height: 1;
  text-align: center;
}
.day {
  position: relative;
  display: grid;
  place-items: center;
  height: 54px;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  background: var(--surface-sunken);
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: var(--text-md);
  font-variant-numeric: tabular-nums;
  transition: background 0.12s ease, border-color 0.12s ease, color 0.12s ease;
}
.day.blank { background: transparent; }
.day.future { border-color: var(--border); background: transparent; color: var(--faint); }
.day.today { border-color: var(--accent); background: var(--accent-faint); color: var(--accent); font-weight: 600; }
.day.active {
  border-color: var(--accent);
  background: var(--accent);
  color: var(--surface);
  font-weight: 600;
}
.day.today::after {
  content: '';
  position: absolute;
  bottom: 5px;
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.8;
}
@media (hover: hover) {
  .day:hover:not(.blank):not(.active):not(.today) {
    border-color: var(--border-strong);
    background: var(--surface);
    color: var(--fg);
  }
}

.legend {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-4);
  padding-top: var(--space-1);
  border-top: 1px solid var(--border);
}
.legend-item { display: inline-flex; align-items: center; gap: 6px; color: var(--faint); font-size: var(--text-xs); }
.swatch { width: 9px; height: 9px; border: 1px solid transparent; border-radius: 2px; }
.swatch.today { display: grid; place-items: center; border-color: var(--accent); background: var(--accent-faint); }
.swatch.today::after { content: ''; width: 3px; height: 3px; border-radius: 50%; background: var(--accent); }
.swatch.active { background: var(--accent); }
.swatch.rest { border-color: var(--border); background: var(--surface-sunken); }

@media (max-width: 640px) {
  .calendar { max-width: none; padding: var(--space-3); }
  .calendar-head { align-items: flex-start; flex-direction: column; }
  .weekdays,
  .grid { gap: 4px; }
  .day { height: 34px; font-size: var(--text-xs); }
}
</style>
