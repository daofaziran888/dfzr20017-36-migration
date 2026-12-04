<template>
  <section class="page festival-time-page" data-testid="festival-time-view">
    <header class="page-head">
      <div>
        <h2>节庆时段换版单</h2>
        <p class="page-desc">
          把民俗节庆自由文本时间按举办地时区迁移为起止时刻；换版单记录实际采用时段与跨地日期核对结果，
          展演活动策划必须消费换版单后才能确认。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="migrate-all" type="button" :disabled="busy" @click="migrateAll">
          {{ busy ? '迁移中…' : '迁移全部节庆时间' }}
        </button>
        <button class="btn" data-testid="refresh" type="button" @click="loadAll">刷新</button>
      </div>
    </header>

    <p v-if="message" class="notice" :class="{ error: messageError }" data-testid="ft-message">{{ message }}</p>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">迁移回执</span><strong class="stat-value">{{ overview.receipt_total }}</strong></article>
      <article class="stat-card"><span class="stat-label">已迁移</span><strong class="stat-value ok">{{ overview.migrated_total }}</strong></article>
      <article class="stat-card"><span class="stat-label">待补</span><strong class="stat-value warn">{{ overview.pending_total }}</strong></article>
      <article class="stat-card"><span class="stat-label">换版单 / 已核对</span><strong class="stat-value">{{ overview.sheet_total }} / {{ overview.sheet_verified_total }}</strong></article>
      <article class="stat-card"><span class="stat-label">申请 / 生效时段</span><strong class="stat-value">{{ overview.application_total }} / {{ overview.effective_total }}</strong></article>
      <article class="stat-card"><span class="stat-label">办结回执</span><strong class="stat-value">{{ overview.completion_receipt_total }}</strong></article>
    </div>

    <!-- 迁移回执 -->
    <h3 class="section-title">迁移回执与新格式时段</h3>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>回执号</th><th>节庆</th><th>举办地点 / 场地时区</th><th>旧时间原文（保留）</th>
            <th>迁移状态</th><th>新格式起止（场地本地 / UTC）</th><th>占用日期</th><th>换版单</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in receipts" :key="r.receipt_no" :data-testid="`receipt-${r.receipt_no}`">
            <td>{{ r.receipt_no }}<span v-if="r.replayed" class="tag">重复迁移</span></td>
            <td>{{ r.source_name || `节庆#${r.source_id}` }}</td>
            <td>{{ r.venue || '—' }}<br /><span class="muted">{{ tzOfReceipt(r) }}</span></td>
            <td class="raw-text">{{ r.raw_text || '—' }}</td>
            <td>
              <span class="badge" :class="r.status === '已迁移' ? 'badge-ok' : 'badge-warn'">{{ r.status }}</span>
              <div v-for="reason in r.reasons" :key="reason.code" class="reason">{{ reason.message }}</div>
            </td>
            <td v-if="sessionOf(r.session_id)">
              <div>{{ sessionOf(r.session_id)!.start_local }} ~</div>
              <div>{{ sessionOf(r.session_id)!.end_local }}<span v-if="sessionOf(r.session_id)!.crosses_midnight" class="tag">跨午夜</span></div>
              <div class="muted">UTC：{{ sessionOf(r.session_id)!.start_utc }} → {{ sessionOf(r.session_id)!.end_utc }}</div>
            </td>
            <td v-else class="muted">未生成时段（待补）</td>
            <td>{{ sessionOf(r.session_id) ? (sessionOf(r.session_id)!.occupied_dates || []).join('、') : '—' }}</td>
            <td>
              <button v-if="r.sheet_no" class="link" type="button" @click="focusSheet(r.sheet_no)">{{ r.sheet_no }}</button>
              <span v-else>—</span>
            </td>
          </tr>
          <tr v-if="!receipts.length"><td colspan="8" class="empty-state">暂无迁移回执，点击「迁移全部节庆时间」</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 换版单 -->
    <h3 class="section-title">活动时段换版单（展演核对依据）</h3>
    <div class="sheet-grid">
      <article v-for="s in sheets" :key="s.sheet_no" class="sheet-card" :data-testid="`sheet-${s.sheet_no}`">
        <header class="sheet-head">
          <div>
            <strong>{{ s.sheet_no }}</strong>
            <span class="muted"> v{{ s.version }} · {{ s.festival_name || s.festival_key }}</span>
          </div>
          <span class="badge" :class="sheetBadgeClass(s.status)">{{ s.status }}</span>
        </header>
        <dl class="sheet-dl">
          <dt>旧信息原文</dt><dd class="raw-text">{{ s.old_text || '—' }}</dd>
          <dt>场地</dt><dd>{{ s.venue || '—' }} <span class="muted">{{ s.venue_tz }}</span></dd>
          <dt>实际生效时段</dt>
          <dd v-if="s.session_id && sessionMap[s.session_id]">
            {{ sessionMap[s.session_id].start_local }} ～ {{ sessionMap[s.session_id].end_local }}
            <span v-if="sessionMap[s.session_id].crosses_midnight" class="tag">跨午夜占次日</span>
            <div class="muted">时段编号 {{ s.session_id }}（{{ sessionMap[s.session_id].channel || '' }}）</div>
          </dd>
          <dd v-else class="warn-text">待补：{{ pendingText(s) }}</dd>
          <dt>跨地日期核对</dt>
          <dd v-if="s.cross_check && s.cross_check.venue_dates">
            场地日期：{{ s.cross_check.venue_dates.join('、') }}<br />
            {{ s.cross_check.viewer_tz }} 日期：{{ s.cross_check.viewer_dates.join('、') }}
            <div class="muted">{{ s.cross_check.note }}</div>
          </dd>
          <dd v-else class="muted">时段补全后生成跨地核对表</dd>
          <dt>申请追溯</dt>
          <dd>
            <span v-for="appNo in s.applications" :key="appNo" class="app-chip" :class="appStateClass(appNo)">
              {{ appNo }} · {{ appChannel(appNo) }} · {{ appState(appNo) }}
            </span>
            <span v-if="!s.applications.length" class="muted">迁移任务直接生成</span>
          </dd>
          <dt>消费记录</dt>
          <dd v-if="s.consumption">
            <span class="ok-text">已消费核对</span>
            {{ s.consumption.exhibition_name || `展演#${s.consumption.exhibition_id ?? '—'}` }}
            <span class="muted">{{ s.consumption.consumed_at }}</span>
          </dd>
          <dd v-else class="muted">尚未被展演活动消费</dd>
        </dl>
        <div class="consume-bar">
          <input v-model="consumeExhibition[s.sheet_no]" class="consume-input" inputmode="numeric"
                 :data-testid="`consume-ex-id-${s.sheet_no}`" placeholder="展演活动ID（可选）" />
          <button class="btn primary" type="button" :data-testid="`consume-${s.sheet_no}`"
                  :disabled="s.status === '待补' || consuming === s.sheet_no"
                  @click="consumeSheet(s)">
            {{ consuming === s.sheet_no ? '核对中…' : '消费并核对跨地日期' }}
          </button>
        </div>
      </article>
      <p v-if="!sheets.length" class="empty-state">暂无换版单</p>
    </div>

    <!-- 并行申请登记 -->
    <h3 class="section-title">新旧通道并行提交申请（两次申请 · 一个生效时段）</h3>
    <form class="analysis-form" data-testid="application-form" @submit.prevent="submitApplication">
      <label>节庆ID<input v-model.number="appForm.festival_id" type="number" placeholder="如 4" /></label>
      <label>节庆名称（无ID时）<input v-model="appForm.festival_name" placeholder="可留空" /></label>
      <label>提交通道
        <select v-model="appForm.channel" data-testid="app-channel">
          <option value="old_workbench">旧工作台（旧文本）</option>
          <option value="new_deployment">新版部署（新格式时段）</option>
          <option value="manual">手工登记</option>
        </select>
      </label>
      <label>举办地点<input v-model="appForm.venue" placeholder="如 乌鲁木齐市国际大巴扎" /></label>
      <label class="wide">旧时间原文
        <input v-model="appForm.raw_text" data-testid="app-raw" placeholder="如 2026年10月3日 20:00-次日00:30（当地时间）" />
      </label>
      <label>新格式开始（可选）<input v-model="appForm.start_local" placeholder="2026-10-03T20:00:00+06:00" /></label>
      <label>新格式结束（可选）<input v-model="appForm.end_local" placeholder="2026-10-04T00:30:00+06:00" /></label>
      <label>场地时区<input v-model="appForm.venue_tz" placeholder="Asia/Urumqi" /></label>
      <button class="btn primary" type="submit" :disabled="submitting">{{ submitting ? '提交中…' : '提交申请并消解时段' }}</button>
    </form>

    <!-- 档期日期核对 -->
    <h3 class="section-title">档期占用按日核对（跨午夜占用次日）</h3>
    <form class="filter-bar" @submit.prevent="querySchedule">
      <label class="filter-item"><span>场地本地日期</span>
        <input v-model="scheduleDate" type="date" data-testid="schedule-date" />
      </label>
      <button class="btn" type="submit" data-testid="schedule-query">查询占用</button>
      <span v-if="scheduleResult" class="muted">共 {{ scheduleResult.total }} 个时段占用 {{ scheduleDate }}</span>
    </form>
    <div class="table-scroll" v-if="scheduleResult">
      <table class="data-table">
        <thead><tr><th>时段</th><th>场地</th><th>场地时区</th><th>本地起止</th><th>UTC</th><th>跨午夜</th><th>生效</th></tr></thead>
        <tbody>
          <tr v-for="s in scheduleResult.items" :key="s.session_id">
            <td>{{ s.session_id }}</td><td>{{ s.venue }}</td><td>{{ s.venue_tz }} {{ s.utc_offset }}</td>
            <td>{{ s.start_local }} ~ {{ s.end_local }}</td>
            <td class="muted">{{ s.start_utc }} ~ {{ s.end_utc }}</td>
            <td>{{ s.crosses_midnight ? '是（占次日）' : '否' }}</td>
            <td>{{ s.effective ? '唯一生效' : '候选' }}</td>
          </tr>
          <tr v-if="!scheduleResult.items.length"><td colspan="7" class="empty-state">该日期无占用时段</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 办结回执 -->
    <h3 class="section-title">办结回执（保留确认当时采用的日期）</h3>
    <div class="table-scroll">
      <table class="data-table">
        <thead><tr><th>回执号</th><th>模块</th><th>对象ID</th><th>名称</th><th>动作</th><th>原采用日期</th><th>原时间文本</th><th>换版单</th></tr></thead>
        <tbody>
          <tr v-for="cr in completionReceipts" :key="cr.receipt_no">
            <td>{{ cr.receipt_no }}</td><td>{{ cr.module }}</td><td>{{ cr.entry_id }}</td>
            <td>{{ cr.entry_name }}</td><td>{{ cr.action }}</td>
            <td><strong>{{ cr.adopted_date || '—' }}</strong></td>
            <td class="raw-text">{{ cr.adopted_text || '—' }}</td>
            <td>{{ cr.sheet_no || '—' }}</td>
          </tr>
          <tr v-if="!completionReceipts.length"><td colspan="8" class="empty-state">暂无办结回执（对节庆/展演执行确认后生成）</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 回滚展示 -->
    <h3 class="section-title">回滚展示（旧版视图与新时段并存）</h3>
    <div class="rollback-bar">
      <button class="btn" :class="{ primary: rollbackView?.display_mode === 'legacy' }" type="button"
              data-testid="rollback-legacy" @click="enableLegacyView">切换旧版回滚展示</button>
      <button class="btn" :class="{ primary: rollbackView?.display_mode === 'parallel' }" type="button"
              data-testid="rollback-parallel" @click="enableParallelView">恢复新旧并行视图</button>
      <span v-if="rollbackView" class="muted" data-testid="rollback-info">
        当前模式：{{ rollbackView.display_mode }}；新格式时段 {{ rollbackView.preserved_session_count }} 个、
        生效 {{ rollbackView.effective_session_count }} 个，回滚展示不会抹除新办时段。
      </span>
    </div>
    <div v-if="rollbackView" class="rollback-grid">
      <div>
        <h4>旧工作台：节庆自由文本（原文）</h4>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th>ID</th><th>节庆</th><th>地点</th><th>时间安排</th><th>迁移状态</th><th>操作</th></tr></thead>
            <tbody>
              <tr v-for="f in rollbackView.legacy_festivals" :key="f.id">
                <td>{{ f.id }}</td><td>{{ f.节庆名称 }}</td><td>{{ f.举办地点 }}</td>
                <td class="raw-text">{{ f.时间安排 }}</td>
                <td>{{ f.迁移状态 || '未迁移' }}</td>
                <td><button class="link" type="button" :data-testid="`legacy-migrate-${f.id}`" @click="migrateOne(f.id)">迁移</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <div>
        <h4>新版部署：保留的新格式时段</h4>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th>时段</th><th>时区</th><th>本地起止</th><th>占用</th><th>生效</th></tr></thead>
            <tbody>
              <tr v-for="s in rollbackView.new_sessions" :key="s.session_id">
                <td>{{ s.session_id }}</td><td>{{ s.venue_tz }}</td>
                <td>{{ s.start_local }}~{{ s.end_local }}</td>
                <td>{{ (s.occupied_dates || []).join('、') }}</td>
                <td>{{ s.effective ? '是' : '候选' }}</td>
              </tr>
              <tr v-if="!rollbackView.new_sessions.length"><td colspan="5" class="empty-state">暂无新时段</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>节庆时段迁移与换版单核对</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  festivalTimeApi,
  type ApplicationRecord,
  type MigrationReceipt,
  type RollbackView,
  type SessionSlot,
  type VersionSheet,
} from '@/api/festival-time'

const busy = ref(false)
const submitting = ref(false)
const consuming = ref('')
const errorMessage = ref('')
const message = ref('')
const messageError = ref(false)

const overview = ref({
  receipt_total: 0, migrated_total: 0, pending_total: 0, sheet_total: 0,
  sheet_verified_total: 0, sheet_pending_total: 0, session_total: 0,
  effective_total: 0, application_total: 0, application_channels: {} as Record<string, number>,
  completion_receipt_total: 0, display_mode: 'parallel',
})
const receipts = ref<MigrationReceipt[]>([])
const sheets = ref<VersionSheet[]>([])
const sessions = ref<SessionSlot[]>([])
const applications = ref<ApplicationRecord[]>([])
const completionReceipts = ref<Record<string, any>[]>([])
const rollbackView = ref<RollbackView | null>(null)
const consumeExhibition = reactive<Record<string, string>>({})

const scheduleDate = ref(new Date().toISOString().slice(0, 10))
const scheduleResult = ref<{ items: SessionSlot[]; total: number } | null>(null)

const appForm = reactive({
  festival_id: undefined as number | undefined,
  festival_name: '',
  channel: 'old_workbench',
  venue: '',
  raw_text: '',
  start_local: '',
  end_local: '',
  venue_tz: '',
})

const sessionMap = computed<Record<string, SessionSlot>>(() =>
  Object.fromEntries(sessions.value.map((s) => [s.session_id, s])),
)

function sessionOf(id: string | null | undefined): SessionSlot | undefined {
  return id ? sessionMap.value[id] : undefined
}

function notify(text: string, isError = false) {
  message.value = text
  messageError.value = isError
  if (isError) errorMessage.value = text
}

async function loadAll() {
  errorMessage.value = ''
  try {
    const [ov, rc, sh, se, ap, cr] = await Promise.all([
      festivalTimeApi.overview(),
      festivalTimeApi.listReceipts(),
      festivalTimeApi.listSheets(),
      festivalTimeApi.listSessions(),
      festivalTimeApi.listApplications(),
      festivalTimeApi.listCompletionReceipts(),
    ])
    overview.value = ov
    receipts.value = rc.items
    sheets.value = sh.items
    sessions.value = se.items
    applications.value = ap.items
    completionReceipts.value = cr.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '换版单数据读取失败'
  }
}

function tzOfReceipt(r: MigrationReceipt): string {
  const s = sessionOf(r.session_id)
  return s ? `${s.venue_tz} ${s.utc_offset}` : '场地时区待辨别'
}

function sheetBadgeClass(status: string): string {
  if (status === '已核对') return 'badge-ok'
  if (status === '待补') return 'badge-warn'
  return 'badge-info'
}

function pendingText(s: VersionSheet): string {
  const reasons = (s.pending_reasons || []).map((r) => r.message).join('；')
  return reasons || '缺少具体日期或场地无法辨别，需补全后迁移'
}

function appByNo(no: string): ApplicationRecord | undefined {
  return applications.value.find((a) => a.app_no === no)
}
function appChannel(no: string): string {
  const ch = appByNo(no)?.channel
  return ch === 'old_workbench' ? '旧工作台' : ch === 'new_deployment' ? '新版部署' : (ch || '申请')
}
function appState(no: string): string {
  return appByNo(no)?.state || '已登记'
}
function appStateClass(no: string): string {
  const state = appByNo(no)?.state
  if (state === 'adopted') return 'chip-adopted'
  if (state === 'conflicted') return 'chip-conflict'
  if (state === 'pending') return 'chip-pending'
  return 'chip-received'
}

function focusSheet(sheetNo: string) {
  const el = document.querySelector(`[data-testid="sheet-${sheetNo}"]`)
  el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

async function migrateAll() {
  busy.value = true
  try {
    const result = await festivalTimeApi.migrateAll()
    notify(result.message)
    await loadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '迁移失败', true)
  } finally {
    busy.value = false
  }
}

async function migrateOne(id: number) {
  try {
    const result = await festivalTimeApi.migrateOne(id)
    notify(result.message)
    await loadAll()
    await refreshRollback()
  } catch (error) {
    notify(error instanceof Error ? error.message : '迁移失败', true)
  }
}

async function consumeSheet(s: VersionSheet) {
  consuming.value = s.sheet_no
  try {
    const rawId = consumeExhibition[s.sheet_no]?.trim()
    const exhibitionId = rawId ? Number(rawId) : undefined
    const result = await festivalTimeApi.consumeSheet(s.sheet_no, exhibitionId)
    notify(result.message)
    await loadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '换版单消费失败', true)
  } finally {
    consuming.value = ''
  }
}

async function submitApplication() {
  submitting.value = true
  try {
    const payload: Record<string, unknown> = {
      channel: appForm.channel,
      venue: appForm.venue,
    }
    if (appForm.festival_id) payload.festival_id = appForm.festival_id
    if (appForm.festival_name) payload.festival_name = appForm.festival_name
    if (appForm.raw_text) payload.raw_text = appForm.raw_text
    if (appForm.start_local && appForm.end_local) {
      payload.slot = {
        venue: appForm.venue,
        venue_tz: appForm.venue_tz || undefined,
        start_local: appForm.start_local,
        end_local: appForm.end_local,
        raw_text: appForm.raw_text,
      }
    }
    const result = await festivalTimeApi.submitApplication(payload)
    notify(result.message)
    appForm.raw_text = ''
    appForm.start_local = ''
    appForm.end_local = ''
    await loadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '申请提交失败', true)
  } finally {
    submitting.value = false
  }
}

async function querySchedule() {
  try {
    scheduleResult.value = await festivalTimeApi.scheduleOnDate(scheduleDate.value)
  } catch (error) {
    notify(error instanceof Error ? error.message : '档期查询失败', true)
  }
}

async function refreshRollback() {
  rollbackView.value = await festivalTimeApi.rollbackView()
}

async function enableLegacyView() {
  try {
    rollbackView.value = await festivalTimeApi.rollback()
    notify('已切换旧版回滚展示，新办时段与换版单均保留')
    await loadAll()
  } catch (error) {
    notify(error instanceof Error ? error.message : '回滚展示切换失败', true)
  }
}

async function enableParallelView() {
  try {
    rollbackView.value = await festivalTimeApi.setDisplayMode('parallel')
  } catch (error) {
    notify(error instanceof Error ? error.message : '视图切换失败', true)
  }
}

onMounted(async () => {
  await loadAll()
  await querySchedule()
  await refreshRollback()
})
</script>

<style scoped>
.section-title {
  margin: 26px 0 10px;
  font-size: 17px;
  color: #163e32;
}
.notice {
  background: #e6ede7;
  border: 1px solid #cfdbd5;
  color: #163e32;
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 13px;
}
.notice.error {
  background: #fdecea;
  border-color: #f5c2c0;
  color: #b42318;
}
.stat-value.ok { color: #176b3a; }
.stat-value.warn { color: #b54708; }
.muted { color: var(--muted); font-size: 12px; }
.warn-text { color: #b54708; font-size: 13px; }
.ok-text { color: #176b3a; font-weight: 700; }
.raw-text { white-space: pre-wrap; word-break: break-all; min-width: 18em; }
.badge {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
}
.badge-ok { background: #dcf3e4; color: #176b3a; }
.badge-warn { background: #fef0d9; color: #b54708; }
.badge-info { background: #e3edff; color: #1d4ed8; }
.tag {
  display: inline-block;
  margin-left: 6px;
  background: #f1f5f9;
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 0 6px;
  font-size: 11px;
  color: var(--muted);
}
.reason { color: #b54708; font-size: 12px; margin-top: 2px; }
.sheet-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(420px, 1fr));
  gap: 14px;
}
.sheet-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sheet-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.sheet-dl { margin: 0; display: grid; grid-template-columns: 86px 1fr; gap: 6px 10px; font-size: 13px; }
.sheet-dl dt { color: var(--muted); }
.sheet-dl dd { margin: 0; }
.app-chip {
  display: inline-block;
  margin: 0 6px 4px 0;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  border: 1px solid var(--border);
  background: #f8fafc;
}
.chip-adopted { background: #dcf3e4; border-color: #a7dcbb; color: #176b3a; }
.chip-conflict { background: #fdecea; border-color: #f5c2c0; color: #b42318; }
.chip-pending { background: #fef0d9; border-color: #f3d9a4; color: #b54708; }
.chip-received { background: #e3edff; border-color: #b9cdfb; color: #1d4ed8; }
.consume-bar { display: flex; gap: 8px; align-items: center; margin-top: 4px; flex-wrap: wrap; }
.consume-input { flex: 1; min-width: 150px; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; }
.analysis-form .wide { flex: 1 1 320px; }
.rollback-bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }
.rollback-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.rollback-grid h4 { margin: 0 0 8px; font-size: 14px; color: #344e40; }
@media (max-width: 1100px) { .rollback-grid { grid-template-columns: 1fr; } }
</style>
