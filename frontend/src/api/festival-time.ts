/** 节庆时段迁移 / 活动时段换版单接口封装。 */
import { request } from './client'

export type AnyRecord = Record<string, any>

async function jsonRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const data = (await response.json().catch(() => ({}))) as T & { ok?: boolean; message?: string }
  if (!response.ok) {
    throw new Error(data?.message || `接口返回 ${response.status}`)
  }
  return data
}

function post<T>(path: string, body: unknown): Promise<T> {
  return jsonRequest<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) })
}

function get<T>(path: string): Promise<T> {
  return jsonRequest<T>(path)
}

export type MigrationReceipt = AnyRecord & {
  receipt_no: string
  status: '已迁移' | '待补'
  source_id: number
  source_name: string
  raw_text: string
  venue: string
  reasons: { code: string; message: string }[]
  session_id: string | null
  sheet_no: string | null
  replayed?: boolean
}

export type SessionSlot = AnyRecord & {
  session_id: string
  festival_key: string
  venue: string
  venue_tz: string
  utc_offset: string
  start_local: string
  end_local: string
  start_utc: string
  end_utc: string
  start_date: string
  end_date: string
  crosses_midnight: boolean
  occupied_dates: string[]
  effective: boolean
  status: string
  raw_text: string
}

export type VersionSheet = AnyRecord & {
  sheet_no: string
  festival_key: string
  festival_name: string
  version: number
  status: '待核对' | '已核对' | '待补'
  old_text: string
  venue: string
  venue_tz: string
  session_id: string | null
  cross_check: AnyRecord
  applications: string[]
  receipt_nos: string[]
  consumption: AnyRecord | null
  pending_reasons?: { code: string; message: string }[]
  history: AnyRecord[]
}

export type ApplicationRecord = AnyRecord & {
  app_no: string
  festival_key: string
  channel: 'old_workbench' | 'new_deployment' | string
  submitter: string
  raw_text: string
  venue: string
  parse_status: 'recognizable' | 'pending'
  state: 'received' | 'adopted' | 'conflicted' | 'pending'
  session_id: string | null
  submitted_at: string
}

export type Overview = {
  ok: boolean
  receipt_total: number
  migrated_total: number
  pending_total: number
  sheet_total: number
  sheet_verified_total: number
  sheet_pending_total: number
  session_total: number
  effective_total: number
  application_total: number
  application_channels: Record<string, number>
  completion_receipt_total: number
  display_mode: string
}

export type RollbackView = {
  ok: boolean
  display_mode: string
  rolled_back: boolean
  note: string
  legacy_festivals: AnyRecord[]
  new_sessions: SessionSlot[]
  sheets: VersionSheet[]
  receipts: MigrationReceipt[]
  applications: ApplicationRecord[]
  preserved_session_count: number
  effective_session_count: number
}

export const festivalTimeApi = {
  overview: () => get<Overview>('/api/festival-time/overview'),
  migrateAll: (actor = '档期管理员') =>
    post<{ ok: boolean; message: string; total: number; migrated: MigrationReceipt[]; pending: MigrationReceipt[]; receipts: MigrationReceipt[] }>(
      '/api/festival-time/migrate',
      { actor },
    ),
  migrateOne: (sourceId: number, actor = '档期管理员') =>
    post<{ ok: boolean; message: string; receipt: MigrationReceipt; replayed: boolean }>(
      `/api/festival-time/festival/${sourceId}/migrate`,
      { actor },
    ),
  listReceipts: () =>
    get<{ ok: boolean; items: MigrationReceipt[]; total: number }>('/api/festival-time/receipts'),
  listSessions: (date?: string) =>
    get<{ ok: boolean; items: SessionSlot[]; total: number }>(
      `/api/festival-time/sessions${date ? `?date=${encodeURIComponent(date)}` : ''}`,
    ),
  listSheets: () =>
    get<{ ok: boolean; items: VersionSheet[]; total: number }>('/api/festival-time/sheets'),
  getSheet: (sheetNo: string) =>
    get<{ ok: boolean; sheet: VersionSheet; session: SessionSlot | null; applications: ApplicationRecord[] }>(
      `/api/festival-time/sheets/${encodeURIComponent(sheetNo)}`,
    ),
  consumeSheet: (sheetNo: string, exhibitionId?: number, note?: string) =>
    post<{ ok: boolean; message: string; sheet: VersionSheet }>(
      `/api/festival-time/sheets/${encodeURIComponent(sheetNo)}/consume`,
      { exhibition_id: exhibitionId ?? null, note },
    ),
  consumeForExhibition: (exhibitionId: number, sheetNo: string, note?: string) =>
    post<{ ok: boolean; message: string; entry: AnyRecord; sheet: VersionSheet }>(
      `/api/exhibition/${exhibitionId}/consume-sheet`,
      { sheet_no: sheetNo, note },
    ),
  listApplications: (festivalKey?: string) =>
    get<{ ok: boolean; items: ApplicationRecord[]; total: number }>(
      `/api/festival-time/applications${festivalKey ? `?festival_key=${encodeURIComponent(festivalKey)}` : ''}`,
    ),
  submitApplication: (payload: Record<string, unknown>) =>
    post<{ ok: boolean; message: string; application: ApplicationRecord; sheet: VersionSheet; effective_session: SessionSlot | null; conflict: boolean }>(
      '/api/festival-time/applications',
      payload,
    ),
  scheduleOnDate: (date: string) =>
    get<{ ok: boolean; date: string; items: SessionSlot[]; total: number }>(
      `/api/festival-time/schedule?date=${encodeURIComponent(date)}`,
    ),
  rollbackView: () => get<RollbackView>('/api/festival-time/rollback-view'),
  setDisplayMode: (mode: 'new' | 'legacy' | 'parallel') =>
    post<RollbackView>('/api/festival-time/display-mode', { mode }),
  rollback: () => post<RollbackView & { message: string }>('/api/festival-time/rollback', {}),
  listCompletionReceipts: (module?: string, entryId?: number) => {
    const params = new URLSearchParams()
    if (module) params.set('module', module)
    if (entryId != null) params.set('entry_id', String(entryId))
    const qs = params.toString()
    return get<{ ok: boolean; items: AnyRecord[]; total: number }>(
      `/api/festival-time/completion-receipts${qs ? `?${qs}` : ''}`,
    )
  },
}
