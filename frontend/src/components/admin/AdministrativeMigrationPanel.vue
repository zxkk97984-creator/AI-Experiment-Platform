<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { administrativeAPI, allAdministrativeClasses } from '../../api/administrative.js'
import { errorMessage } from '../../api/accountManagement.js'
import AppIcon from '../ui/AppIcon.vue'
import WsPagination from '../workspace/WsPagination.vue'

defineProps({
  embedded: { type: Boolean, default: false },
})
const emit = defineEmits(['busy-change'])

const inventory = ref({ items: [], total: 0, unmapped_classes: 0, unassigned_students: 0 })
const page = ref(1)
const classes = ref([])
const selected = ref([])
const targets = ref({})
const assignments = ref({})
const plan = ref(null)
const reason = ref('')
const error = ref('')
const message = ref('')
const previewDirty = ref(false)
const loading = ref(false)
const loadFailed = ref(false)
const previewing = ref(false)
const confirming = ref(false)

let generation = 0

const busy = computed(() => loading.value || previewing.value || confirming.value)
const canPreview = computed(() => !busy.value && selected.value.length > 0 && selected.value.every(id => targets.value[id]))
const canConfirm = computed(() => (
  Boolean(plan.value && !previewDirty.value && !plan.value.summary.conflicts && reason.value.trim() && !busy.value)
))

const stepOneDone = computed(() => selected.value.length > 0 && selected.value.every(id => targets.value[id]))
const stepTwoDone = computed(() => Boolean(plan.value && !previewDirty.value && !plan.value.summary.conflicts))
const conflictItems = computed(() => (plan.value?.items || []).filter(row => row.action === 'conflict'))
const resolvedItems = computed(() => (plan.value?.items || []).filter(row => row.action !== 'conflict'))

watch(busy, value => emit('busy-change', value), { immediate: true })

function classLabel(id) {
  const c = classes.value.find(item => item.id === Number(id))
  return c ? `${c.major?.name ? `${c.major.name} · ` : ''}${c.entry_year ? `${c.entry_year}级 · ` : ''}${c.name}（${c.code}）` : `行政班 #${id}`
}

function rowPreviewStatus(row) {
  if (row.administrative_class_id && !selected.value.includes(row.id)) {
    return { text: '已确认', cls: 'acad-status-active' }
  }
  if (!selected.value.includes(row.id)) {
    return { text: '未选择', cls: 'acad-status-muted' }
  }
  if (!targets.value[row.id]) {
    return { text: '待选目标班', cls: 'acad-status-warn' }
  }
  if (plan.value && !previewDirty.value) {
    return plan.value.summary.conflicts > 0
      ? { text: '待处理冲突', cls: 'acad-status-warn' }
      : { text: '核对完成', cls: 'acad-status-active' }
  }
  return { text: previewDirty.value ? '需重新预览' : '待预览', cls: 'acad-status-muted' }
}

function invalidate() {
  plan.value = null
  assignments.value = {}
  previewDirty.value = false
  reason.value = ''
  message.value = ''
}

async function load(next = page.value) {
  const request = ++generation
  page.value = next
  loading.value = true
  loadFailed.value = false
  previewing.value = false
  error.value = ''
  selected.value = []
  targets.value = {}
  invalidate()
  try {
    const [result, options] = await Promise.all([
      administrativeAPI.migrationInventory({ page: next, page_size: 20 }),
      allAdministrativeClasses({ status: 'active' }),
    ])
    if (request !== generation) return
    inventory.value = result.data
    classes.value = options
  } catch (e) {
    if (request === generation) {
      loadFailed.value = true
      error.value = errorMessage(e)
    }
  } finally {
    if (request === generation) loading.value = false
  }
}

function changePage(next) {
  if (!confirming.value) load(next)
}

async function preview() {
  if (!canPreview.value) return
  // A preview token authorizes one batch, not the currently visible page.
  const request = generation
  previewing.value = true
  error.value = ''
  message.value = ''
  try {
    const { data } = await administrativeAPI.previewMigration({
      mappings: selected.value.map(id => ({
        legacy_class_id: id,
        administrative_class_id: Number(targets.value[id]),
      })),
      assignments: Object.entries(assignments.value)
        .filter(([, id]) => id)
        .map(([id, target]) => ({ student_id: Number(id), administrative_class_id: Number(target) })),
    })
    if (request !== generation) return
    plan.value = data
    previewDirty.value = false
  } catch (e) {
    if (request === generation) {
      previewDirty.value = true
      error.value = errorMessage(e)
    }
  } finally {
    if (request === generation) previewing.value = false
  }
}

async function confirm() {
  if (!canConfirm.value) return
  const request = generation
  confirming.value = true
  error.value = ''
  try {
    const { data } = await administrativeAPI.confirmMigration({
      preview_id: plan.value.preview_id,
      reason: reason.value.trim(),
    })
    if (request !== generation) return
    await load()
    message.value = `已确认映射：新分配 ${data.assign} 人，保持原归属 ${data.unchanged} 人。课程和成绩未合并。`
  } catch (e) {
    error.value = errorMessage(e)
    plan.value = null
  } finally {
    confirming.value = false
  }
}

function chooseAssignment() {
  previewDirty.value = true
}

defineExpose({
  refresh: () => load(),
})

onMounted(load)
onBeforeUnmount(() => generation++)
</script>

<template>
  <section class="admin-panel" aria-label="旧数据归属核对">
    <header v-if="!embedded" class="admin-section-head">
      <div>
        <h2>旧数据归属核对</h2>
        <p class="admin-muted">旧班级只作来源证据，不自动猜测专业年级，不合并课程教学班或历史成绩。</p>
      </div>
      <button class="ws-btn" type="button" :disabled="busy" @click="load()">刷新核对清单</button>
    </header>

    <ol class="acad-steps" aria-label="核对步骤">
      <li class="acad-step" :class="{ 'is-done': stepOneDone, 'is-active': !stepOneDone }">
        <AppIcon v-if="stepOneDone" name="check" :size="15" class="acad-step-icon" aria-hidden="true" />
        <span v-else class="acad-step-num">01</span>
        <span>选择旧班级</span>
      </li>
      <li class="acad-step" :class="{ 'is-done': stepTwoDone, 'is-active': stepOneDone && !stepTwoDone }">
        <AppIcon v-if="stepTwoDone" name="check" :size="15" class="acad-step-icon" aria-hidden="true" />
        <span v-else class="acad-step-num">02</span>
        <span>预览归属</span>
      </li>
      <li class="acad-step" :class="{ 'is-active': stepTwoDone }">
        <span class="acad-step-num">03</span>
        <span>确认映射</span>
      </li>
    </ol>

    <p v-if="error" class="account-error" role="alert">{{ error }}</p>
    <div v-if="message" class="ws-alert" role="status">{{ message }}</div>

    <div v-if="loading" class="acad-loading" role="status" aria-label="正在加载核对清单">
      <span v-for="i in 4" :key="i"></span>
    </div>

    <div v-else-if="loadFailed" class="ws-empty">
      <strong>清单加载失败</strong>
      <p>请刷新后再继续核对，旧预览已失效。</p>
      <button type="button" class="ws-btn ws-btn-sm" @click="load()">重新加载</button>
    </div>

    <template v-else>
      <div class="admin-summary">
        <span>待确认旧班级<strong>{{ inventory.unmapped_classes ?? 0 }}</strong></span>
        <span>尚未分行政班学生<strong>{{ inventory.unassigned_students ?? 0 }}</strong></span>
      </div>
      <p class="admin-muted">先在“专业与行政班”创建目标档案，再明确选择旧班级对应关系。同一学生来自多个旧关系时，必须核对其当前归属。</p>

      <div v-if="!inventory.items.length" class="ws-empty">
        <strong>暂无旧班级记录</strong>
        <p>当前没有需要核对的旧学期班级数据。</p>
      </div>

      <div v-else class="ws-table-wrap">
        <table class="ws-table">
          <thead>
            <tr>
              <th scope="col" class="acad-check-col"><span class="ws-sr-only">选择</span></th>
              <th scope="col">旧班级 / 学期</th>
              <th scope="col">人数</th>
              <th scope="col">目标行政班</th>
              <th scope="col">预览状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in inventory.items" :key="row.id">
              <td class="acad-check-col">
                <input
                  v-model="selected"
                  type="checkbox"
                  :value="row.id"
                  :disabled="busy"
                  :aria-label="`选择旧班级 ${row.name} ${row.term_name}`"
                  @change="invalidate"
                />
              </td>
              <td>
                <div class="acad-cell-primary">
                  <strong>{{ row.name }}</strong>
                  <small>{{ row.code }} · {{ row.term_name }}</small>
                </div>
              </td>
              <td class="is-numeric">{{ row.active_members }} 人</td>
              <td>
                <template v-if="row.administrative_class_id">
                  <span>{{ classLabel(row.administrative_class_id) }} · 已确认</span>
                  <button
                    v-if="selected.includes(row.id) && !targets[row.id]"
                    type="button"
                    class="ws-link"
                    style="margin-left:10px"
                    :disabled="busy"
                    @click="targets[row.id] = row.administrative_class_id; invalidate()"
                  >
                    使用已确认映射
                  </button>
                </template>
                <DsSelect
                  v-else
                  v-model="targets[row.id]"
                  :disabled="busy || !selected.includes(row.id)"
                  :aria-label="`目标行政班 ${row.code} ${row.term_name}`"
                  @update:model-value="invalidate"
                >
                  <option value="">请选择目标行政班</option>
                  <option v-for="c in classes" :key="c.id" :value="c.id">{{ classLabel(c.id) }}</option>
                </DsSelect>
              </td>
              <td>
                <span :class="rowPreviewStatus(row).cls">{{ rowPreviewStatus(row).text }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <fieldset class="acad-pagination-lock" :disabled="confirming" :inert="confirming">
        <WsPagination
          v-if="inventory.total > 0"
          :page="page"
          :page-size="20"
          :total="inventory.total"
          :show-page-size="false"
          aria-label="旧班级核对分页"
          @change="changePage"
        />
      </fieldset>

      <div class="acad-preview-bar">
        <button
          class="ws-btn ws-btn-primary btn-primary"
          type="button"
          :disabled="!canPreview"
          @click="preview"
        >
          {{ busy ? '处理中…' : plan ? '重新预览' : '预览映射与分班' }}
        </button>
        <span v-if="previewDirty" class="admin-muted" role="status">
          {{ error ? '当前预览不可确认，请重新预览' : '归属选择已修改，请重新预览' }}
        </span>
      </div>

      <section v-if="plan" class="admin-preview" aria-label="归属预览结果">
        <div
          class="ws-alert"
          :class="{ 'is-warning': plan.summary.conflicts > 0 || previewDirty }"
          role="status"
        >
          共 {{ plan.summary.students }} 人。新分配 {{ plan.summary.assign }} 人，原归属不变 {{ plan.summary.unchanged }} 人，待处理 {{ plan.summary.conflicts }} 人。
        </div>

        <div class="acad-preview-split">
          <div class="acad-preview-main">
            <template v-if="conflictItems.length">
              <h3>存在多个候选行政班</h3>
              <ul class="admin-options">
                <li v-for="row in conflictItems" :key="row.student_id">
                  <div class="acad-cell-primary">
                    <strong>{{ row.real_name }} <span class="ws-mono" style="font-weight:400;margin-left:6px">{{ row.student_no || '无学号' }}</span></strong>
                    <p class="admin-muted">{{ row.message || '请依据当前学籍选择行政班。' }}</p>
                  </div>
                  <div class="acad-conflict-select">
                    <DsSelect
                      v-model="assignments[row.student_id]"
                      :disabled="busy"
                      :aria-label="`确认 ${row.real_name} 当前行政班`"
                      @update:model-value="chooseAssignment"
                    >
                      <option value="">请选择后重新预览</option>
                      <option v-for="id in row.candidate_class_ids" :key="id" :value="id">{{ classLabel(id) }}</option>
                    </DsSelect>
                  </div>
                </li>
              </ul>
            </template>

            <template v-if="resolvedItems.length">
              <h3>归属明细</h3>
              <ul class="admin-options">
                <li v-for="row in resolvedItems" :key="row.student_id">
                  <div class="acad-cell-primary">
                    <strong>{{ row.real_name }} · {{ row.student_no || '无学号' }}</strong>
                    <p class="admin-muted">{{ classLabel(row.administrative_class_id) }} · {{ row.action === 'assign' ? '将建立当前归属' : '保持当前归属' }}</p>
                  </div>
                  <span :class="row.action === 'assign' ? 'acad-status-active' : 'acad-status-muted'">
                    {{ row.action === 'assign' ? '将分配' : '不变' }}
                  </span>
                </li>
              </ul>
            </template>
          </div>

          <aside class="acad-preview-side">
            <h3>核对原因</h3>
            <form class="acad-form" @submit.prevent="confirm">
              <div class="ws-field">
                <label class="ws-sr-only" for="migration-reason-input">核对原因</label>
                <input
                  id="migration-reason-input"
                  v-model="reason"
                  class="ws-input"
                  maxlength="500"
                  required
                  :disabled="busy"
                  placeholder="例如：2024 级行政班信息核对"
                />
              </div>
              <button class="ws-btn ws-btn-primary" type="submit" :disabled="!canConfirm">
                {{ confirming ? '应用中…' : '确认应用本次映射' }}
              </button>
              <p class="admin-muted">
                修改逐人选择后需先重新预览。确认仅建立行政归属，不修改课程教学班名单、历史提交或成绩。
              </p>
            </form>
          </aside>
        </div>
      </section>
    </template>
  </section>
</template>
