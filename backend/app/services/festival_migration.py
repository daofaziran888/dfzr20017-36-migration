"""节庆时段迁移与活动时段换版单领域服务。

把民俗节庆的自由文本「时间安排」迁移为「场地时区 + 起止时刻」的新格式，
并以**活动时段换版单**为载体让展演活动消费核对。核心不变量：

1. 可辨认旧时间按举办地时区解释，原文始终保留；
2. 缺日期 / 缺结束时刻 / 场地不可辨别 → 回执与换版单进入「待补」，不生成时段；
3. 跨午夜区间结束日顺延，``occupied_dates`` 同时覆盖首尾日期；
4. 同一原记录重复迁移幂等，不重复占用档期；
5. 并行提交保留全部申请（可追溯），每个 festival_key 只有一个实际生效时段；
6. 办结回执不可变，保留切换当时采用的日期；回滚展示只切视图，不删除新时段；
7. 展演确认关联换版单前必须完成消费核对；待补只能留草稿，不能确认。
"""
from __future__ import annotations

import hashlib
from typing import Any

from app.schedule_store import schedule_repo, now_iso
from app.store import store
from app import timekit


class ScheduleRuleError(Exception):
    """业务规则不满足（路由层统一转成 ok=False 的可读回执）。"""


def festival_key_for(festival_id: int | str | None = None,
                     festival_name: str | None = None,
                     explicit_key: str | None = None) -> str:
    if explicit_key:
        return str(explicit_key)
    if festival_id is not None and str(festival_id).strip():
        return f"festival:{festival_id}"
    if festival_name:
        return f"name:{festival_name.strip()}"
    raise ScheduleRuleError("缺少节庆标识：需要 festival_id、festival_name 或 festival_key 之一")


def first_date_in_text(text: str | None) -> str:
    """从旧时间文本中取第一个可辨认日期（办结回执保留的「原采用日期」）。"""
    if not text:
        return ""
    m = timekit._FULL_DATE_RE.search(text)
    if m:
        try:
            return f"{int(m.group('y')):04d}-{int(m.group('m')):02d}-{int(m.group('d')):02d}"
        except ValueError:
            pass
    m = timekit._BARE_DATE_RE.search(text)
    if m:
        from datetime import datetime
        year = datetime.now().year
        try:
            return f"{year:04d}-{int(m.group('m')):02d}-{int(m.group('d')):02d}"
        except ValueError:
            pass
    return ""


class FestivalScheduleService:
    MODULE = "festival_time"

    # ---------------- 迁移 ----------------

    def migrate_festival(self, source_id: int, actor: str = "档期管理员") -> dict[str, Any]:
        """迁移单条节庆记录（HTTP/动作入口；自带 festival 写事务）。"""
        with store.edit("festival"):
            return self._migrate_locked(int(source_id), actor=actor)

    def migrate_all(self, actor: str = "档期管理员") -> dict[str, Any]:
        """迁移数据库中全部节庆时间记录。"""
        with store.edit("festival"):
            rows = list(store.rows("festival"))
            receipts = [self._migrate_locked(int(row["id"]), actor=actor) for row in rows]
        return {
            "total": len(receipts),
            "migrated": [r for r in receipts if r["status"] == "已迁移"],
            "pending": [r for r in receipts if r["status"] == "待补"],
            "receipts": receipts,
        }

    def _migrate_locked(self, source_id: int, actor: str = "档期管理员") -> dict[str, Any]:
        """在 store.edit('festival') 事务内执行；repo 写入复用同一连接。"""
        row = store.find("festival", source_id)
        if row is None:
            raise ScheduleRuleError(f"节庆记录 {source_id} 不存在，无法迁移")

        idem_key = f"festival-migration:{source_id}"
        existing = schedule_repo.get_receipt_by_idem(idem_key)
        if existing is not None:
            # 同一原记录重复迁移：直接回执旧结果，不再产生时段/占用。
            return {**existing, "replayed": True}

        raw_text = str(row.get("时间安排") or "")
        venue_text = str(row.get("举办地点") or "")
        festival_name = str(row.get("节庆名称") or "")
        key = f"festival:{source_id}"
        created_at = now_iso()

        parsed = timekit.parse_legacy_schedule(raw_text, venue_text)
        receipt_no = f"RCV-{schedule_repo.next_seq('receipt'):04d}"

        if parsed.recognizable:
            session_data = parsed.session_dict()
            fp = timekit.interval_fingerprint(session_data)
            fingerprint = f"{fp[0]}|{fp[1]}"
            existing_session = schedule_repo.find_session_by_fingerprint(key, fp)
            if existing_session is not None:
                session = existing_session
            else:
                session_id = f"SES-{schedule_repo.next_seq('session'):04d}"
                session = {
                    **session_data,
                    "session_id": session_id,
                    "festival_key": key,
                    "fingerprint": fingerprint,
                    "origin": f"migration:{key}",
                    "channel": "migration",
                    "source_module": "festival",
                    "source_id": source_id,
                    "app_no": None,
                    "effective": False,
                    "status": "candidate",
                    "created_at": created_at,
                }
                schedule_repo.insert_session(session)

            receipt = {
                "receipt_no": receipt_no,
                "kind": "migration",
                "idem_key": idem_key,
                "festival_key": key,
                "source_module": "festival",
                "source_id": source_id,
                "source_name": festival_name,
                "raw_text": raw_text,
                "venue": venue_text,
                "status": "已迁移",
                "reasons": [],
                "session_id": session["session_id"],
                "sheet_no": None,
                "actor": actor,
                "created_at": created_at,
                "migrated_at": now_iso(),
                "replayed": False,
            }
            schedule_repo.upsert_receipt(receipt)

            resolution = self._resolve_key(key)
            sheet_no = resolution["sheet"]["sheet_no"]
            receipt["sheet_no"] = sheet_no
            schedule_repo.upsert_receipt(receipt)

            # 回写节庆记录的迁移标注（原文「时间安排」保持不动，旧环境仍可核对）
            row["迁移状态"] = "已迁移"
            row["迁移回执号"] = receipt_no
            row["换版单号"] = sheet_no
            row["时段"] = {
                "session_id": session["session_id"],
                "venue_tz": session.get("venue_tz"),
                "utc_offset": session.get("utc_offset"),
                "start_local": session.get("start_local"),
                "end_local": session.get("end_local"),
                "start_utc": session.get("start_utc"),
                "end_utc": session.get("end_utc"),
                "start_date": session.get("start_date"),
                "end_date": session.get("end_date"),
                "occupied_dates": session.get("occupied_dates"),
                "crosses_midnight": session.get("crosses_midnight"),
            }
            return receipt
        else:
            reasons = parsed.reasons or [{"code": "unparseable", "message": "时间文本无法辨认"}]
            receipt = {
                "receipt_no": receipt_no,
                "kind": "migration",
                "idem_key": idem_key,
                "festival_key": key,
                "source_module": "festival",
                "source_id": source_id,
                "source_name": festival_name,
                "raw_text": raw_text,
                "venue": venue_text,
                "status": "待补",
                "reasons": reasons,
                "session_id": None,
                "sheet_no": None,
                "actor": actor,
                "created_at": created_at,
                "migrated_at": None,
                "replayed": False,
            }
            schedule_repo.upsert_receipt(receipt)

            resolution = self._resolve_key(key, pending={
                "festival_id": source_id,
                "festival_name": festival_name,
                "old_text": raw_text,
                "venue": venue_text,
                "venue_tz": parsed.venue_zone.iana if parsed.venue_zone else None,
                "reasons": reasons,
                "receipt_no": receipt_no,
            })
            sheet_no = resolution["sheet"]["sheet_no"]
            receipt["sheet_no"] = sheet_no
            schedule_repo.upsert_receipt(receipt)

            row["迁移状态"] = "待补"
            row["迁移回执号"] = receipt_no
            row["换版单号"] = sheet_no
            row["待补原因"] = "；".join(r["message"] for r in reasons)
            return receipt

    # ---------------- 申请提交与冲突消解 ----------------

    def submit_application(self, payload: dict[str, Any]) -> dict[str, Any]:
        """登记一次时段申请（旧工作台 / 新版部署 / 手工），并消解到唯一生效时段。"""
        with store.transaction():
            festival_id = payload.get("festival_id")
            festival_name = payload.get("festival_name")
            if festival_id is None and festival_name:
                match = next((r for r in store.rows("festival")
                              if str(r.get("节庆名称")) == str(festival_name)), None)
                if match is not None:
                    festival_id = match["id"]
            key = festival_key_for(festival_id, festival_name, payload.get("festival_key"))

            channel = str(payload.get("channel") or (
                "new_deployment" if payload.get("slot") else "old_workbench"))
            submitter = str(payload.get("submitter") or {
                "old_workbench": "旧工作台",
                "new_deployment": "新版部署",
                "migration": "迁移任务",
                "manual": "手工登记",
            }.get(channel, channel))

            raw_text = payload.get("raw_text") or payload.get("时间安排") or ""
            venue_text = payload.get("venue") or payload.get("举办地点") or ""
            if not venue_text and festival_id is not None:
                fest = store.find("festival", int(festival_id))
                if fest is not None:
                    venue_text = str(fest.get("举办地点") or "")
                    if not raw_text:
                        raw_text = str(fest.get("时间安排") or "")

            idem_source = "|".join([
                key, channel, str(payload.get("client_request_id") or payload.get("request_id") or ""),
                str(raw_text),
                json_dumps(payload.get("slot")) if payload.get("slot") else "",
                str(venue_text),
            ])
            idem_key = f"application:{hashlib.sha1(idem_source.encode('utf-8')).hexdigest()[:16]}"
            if payload.get("idempotency_key"):
                idem_key = f"application:{payload['idempotency_key']}"

            existing = schedule_repo.get_application_by_idem(idem_key)
            if existing is not None:
                resolution = self._resolve_key(key)
                return {
                    "ok": True, "replayed": True,
                    "application": existing,
                    **resolution,
                    "message": "相同申请已登记，未重复生成时段",
                }

            if payload.get("slot"):
                parsed = timekit.normalize_structured_slot(payload["slot"], venue_text or None)
                if not parsed.raw_text:
                    parsed.raw_text = str(raw_text)
            else:
                parsed = timekit.parse_legacy_schedule(str(raw_text), venue_text or None)

            app_seq = schedule_repo.next_seq("app")
            app_no = f"APP-{app_seq:04d}"
            now = now_iso()
            candidate_session_id: str | None = None

            if parsed.recognizable:
                session_data = parsed.session_dict()
                fp = timekit.interval_fingerprint(session_data)
                fingerprint = f"{fp[0]}|{fp[1]}"
                reused = schedule_repo.find_session_by_fingerprint(key, fp)
                if reused is not None:
                    candidate_session_id = reused["session_id"]
                else:
                    session_id = f"SES-{schedule_repo.next_seq('session'):04d}"
                    session = {
                        **session_data,
                        "session_id": session_id,
                        "festival_key": key,
                        "fingerprint": fingerprint,
                        "origin": f"application:{app_no}",
                        "channel": channel,
                        "source_module": payload.get("source_module") or (
                            "festival" if festival_id is not None else None),
                        "source_id": int(festival_id) if festival_id is not None else payload.get("source_id"),
                        "app_no": app_no,
                        "effective": False,
                        "status": "candidate",
                        "created_at": now,
                    }
                    schedule_repo.insert_session(session)
                    candidate_session_id = session_id

            app = {
                "app_no": app_no,
                "idem_key": idem_key,
                "festival_key": key,
                "channel": channel,
                "submitter": submitter,
                "source_module": "festival" if festival_id is not None else payload.get("source_module"),
                "source_id": int(festival_id) if festival_id is not None else payload.get("source_id"),
                "raw_text": str(raw_text),
                "venue": str(venue_text),
                "slot": payload.get("slot"),
                "parse_status": "recognizable" if parsed.recognizable else "pending",
                "reasons": parsed.reasons,
                "session_id": candidate_session_id,
                "state": "received",
                "seq": app_seq,
                "submitted_at": now,
            }
            schedule_repo.insert_application(app)

            resolution = self._resolve_key(key)
            adopted = resolution["effective_session"]
            if resolution["conflict"]:
                message = (f"已登记申请 {app_no}；同一节庆存在冲突时段，"
                           f"换版单 {resolution['sheet']['sheet_no']} 采用实际生效时段 "
                           f"{adopted['session_id'] if adopted else '无'}，两次申请均可追溯")
            elif not adopted:
                message = f"已登记申请 {app_no}；时间信息待补，未生成可排演时段"
            else:
                message = (f"已登记申请 {app_no}；换版单 {resolution['sheet']['sheet_no']} "
                           f"对应唯一实际生效时段 {adopted['session_id']}")
            return {"ok": True, "replayed": False, "application": app, **resolution, "message": message}

    def list_applications(self, festival_key: str | None = None) -> list[dict[str, Any]]:
        return schedule_repo.list_applications(festival_key)

    def get_application(self, app_no: str) -> dict[str, Any] | None:
        return schedule_repo.get_application(app_no)

    # ---------------- 消解 / 换版单版本 ----------------

    def _resolve_key(self, key: str, pending: dict[str, Any] | None = None) -> dict[str, Any]:
        apps = schedule_repo.list_applications(key)
        sessions = schedule_repo.list_sessions(festival_key=key)

        def score(session: dict[str, Any]) -> int:
            channel = session.get("channel") or ""
            origin = session.get("origin") or ""
            if channel == "new_deployment":
                return 100
            if origin.startswith("migration:"):
                return 80
            if channel == "old_workbench":
                return 70
            return 50

        ordered = sorted(sessions, key=lambda s: (-score(s), s.get("created_at", ""), s.get("session_id", "")))
        winner = ordered[0] if ordered else None
        winner_id = winner["session_id"] if winner else None

        for session in sessions:
            is_winner = session["session_id"] == winner_id
            schedule_repo.update_session_state(
                session["session_id"], "effective" if is_winner else "candidate", is_winner)
            session["status"] = "effective" if is_winner else "candidate"
            session["effective"] = is_winner

        for app in apps:
            if winner is not None and app.get("session_id") == winner_id:
                state = "adopted"
            elif app.get("parse_status") == "pending" or not app.get("session_id"):
                state = "pending"
            else:
                state = "conflicted"
            schedule_repo.update_application_state(app["app_no"], state, app.get("session_id"))
            app["state"] = state

        distinct_fingerprints = {s.get("fingerprint") for s in sessions if s.get("fingerprint")}
        conflict = len(distinct_fingerprints) > 1

        receipt_nos = sorted({
            r["receipt_no"] for r in schedule_repo.list_receipts()
            if r.get("festival_key") == key
        })
        app_nos = [a["app_no"] for a in apps]
        now = now_iso()
        sheet = schedule_repo.get_latest_sheet_for_key(key)

        if sheet is None:
            sheet_no = f"HBB-{schedule_repo.next_seq('sheet'):04d}"
            if winner is not None:
                cross = timekit.cross_region_check(winner)
                sheet = {
                    "sheet_no": sheet_no,
                    "festival_key": key,
                    "festival_id": winner.get("source_id") or (pending or {}).get("festival_id"),
                    "festival_name": (pending or {}).get("festival_name", "") or self._festival_name(key, winner),
                    "version": 1,
                    "status": "待核对",
                    "old_text": winner.get("raw_text", ""),
                    "venue": winner.get("venue", ""),
                    "venue_tz": winner.get("venue_tz", ""),
                    "session_id": winner["session_id"],
                    "cross_check": cross,
                    "applications": app_nos,
                    "receipt_nos": receipt_nos,
                    "consumption": None,
                    "history": [],
                    "created_at": now,
                    "updated_at": now,
                }
            else:
                p = pending or {}
                sheet = {
                    "sheet_no": sheet_no,
                    "festival_key": key,
                    "festival_id": p.get("festival_id"),
                    "festival_name": p.get("festival_name", ""),
                    "version": 1,
                    "status": "待补",
                    "old_text": p.get("old_text", ""),
                    "venue": p.get("venue", ""),
                    "venue_tz": p.get("venue_tz"),
                    "session_id": None,
                    "cross_check": {},
                    "applications": app_nos,
                    "receipt_nos": receipt_nos or ([p["receipt_no"]] if p.get("receipt_no") else []),
                    "consumption": None,
                    "history": [],
                    "created_at": now,
                    "updated_at": now,
                    "pending_reasons": p.get("reasons", []),
                }
            schedule_repo.upsert_sheet(sheet)
        else:
            new_sid = winner_id
            if sheet.get("session_id") != new_sid:
                sheet.setdefault("history", []).append({
                    "version": sheet.get("version", 1),
                    "session_id": sheet.get("session_id"),
                    "status": sheet.get("status"),
                    "at": sheet.get("updated_at"),
                })
                sheet["version"] = int(sheet.get("version", 1)) + 1
                sheet["session_id"] = new_sid
                sheet["consumption"] = None
                sheet["status"] = "待核对" if winner else "待补"
                if winner is not None:
                    sheet["cross_check"] = timekit.cross_region_check(winner)
                    sheet["old_text"] = winner.get("raw_text") or sheet.get("old_text", "")
                    sheet["venue"] = winner.get("venue") or sheet.get("venue", "")
                    sheet["venue_tz"] = winner.get("venue_tz") or sheet.get("venue_tz", "")
                elif pending:
                    sheet["old_text"] = pending.get("old_text", sheet.get("old_text", ""))
                    sheet["venue"] = pending.get("venue", sheet.get("venue", ""))
                    sheet["venue_tz"] = pending.get("venue_tz", sheet.get("venue_tz"))
                    sheet["pending_reasons"] = pending.get("reasons", [])
            sheet["applications"] = app_nos
            sheet["receipt_nos"] = sorted(set(sheet.get("receipt_nos", []) + receipt_nos))
            if winner is None:
                sheet["status"] = "待补"
            elif sheet.get("status") != "已核对":
                sheet["status"] = "待核对"
            sheet["updated_at"] = now
            schedule_repo.upsert_sheet(sheet)

        return {"sheet": sheet, "effective_session": winner, "conflict": conflict, "applications": apps}

    def _festival_name(self, key: str, session: dict[str, Any] | None) -> str:
        if key.startswith("festival:"):
            try:
                fest = store.find("festival", int(key.split(":", 1)[1]))
                if fest:
                    return str(fest.get("节庆名称") or "")
            except (ValueError, TypeError):
                pass
        if session and session.get("source_id"):
            fest = store.find("festival", int(session["source_id"]))
            if fest:
                return str(fest.get("节庆名称") or "")
        return ""

    # ---------------- 换版单查询与消费 ----------------

    def list_sheets(self, status: str | None = None, festival_id: int | None = None) -> list[dict[str, Any]]:
        return schedule_repo.list_sheets(status=status, festival_id=festival_id)

    def get_sheet(self, sheet_no: str) -> dict[str, Any]:
        sheet = schedule_repo.get_sheet(sheet_no)
        if sheet is None:
            raise ScheduleRuleError(f"活动时段换版单 {sheet_no} 不存在")
        return sheet

    def consume_sheet(self, sheet_no: str, exhibition_id: int | None = None,
                     note: str | None = None, actor: str = "展演策划") -> dict[str, Any]:
        """消费换版单：核对跨地日期并登记消费记录（展演确认的前置条件）。"""
        sheet = self.get_sheet(sheet_no)
        session = schedule_repo.get_session(sheet["session_id"]) if sheet.get("session_id") else None
        if sheet.get("status") == "待补" or session is None:
            reasons = sheet.get("pending_reasons") or []
            detail = "；".join(r.get("message", "") if isinstance(r, dict) else str(r) for r in reasons)
            raise ScheduleRuleError(
                f"换版单 {sheet_no} 的时段仍为「待补」{('：' + detail) if detail else ''}，"
                "不能消费核对、不能据猜测档期发送确认；需求可保留排演草案")
        cross = timekit.cross_region_check(session)
        exhibition_name = None
        if exhibition_id is not None:
            ex = store.find("exhibition", int(exhibition_id))
            if ex is None:
                raise ScheduleRuleError(f"展演活动 {exhibition_id} 不存在")
            exhibition_name = str(ex.get("活动名称") or "")
        consumed_at = now_iso()
        sheet["status"] = "已核对"
        sheet["cross_check"] = cross
        sheet["consumption"] = {
            "consumed_at": consumed_at,
            "exhibition_id": int(exhibition_id) if exhibition_id is not None else None,
            "exhibition_name": exhibition_name,
            "actor": actor,
            "note": note or "已按场地时区核对起止时刻与跨地日期，确认实际采用时段",
            "cross_check": cross,
        }
        sheet["updated_at"] = consumed_at
        schedule_repo.upsert_sheet(sheet)
        return sheet

    def consume_for_exhibition(self, exhibition_id: int, sheet_no: str,
                               note: str | None = None) -> dict[str, Any]:
        """展演活动侧消费：把换版单绑定到活动行并完成核对（同一事务）。"""
        with store.edit("exhibition"):
            entry = store.find("exhibition", int(exhibition_id))
            if entry is None:
                raise ScheduleRuleError(f"展演活动 {exhibition_id} 不存在")
            sheet = self.consume_sheet(sheet_no, exhibition_id=int(exhibition_id), note=note)
            entry["换版单号"] = sheet_no
            entry["时段核对"] = {
                "sheet_no": sheet_no,
                "status": sheet["status"],
                "session_id": sheet.get("session_id"),
                "cross_check": sheet.get("cross_check"),
                "consumed_at": (sheet.get("consumption") or {}).get("consumed_at"),
            }
            return {"entry": entry, "sheet": sheet}

    def assert_exhibition_ready(self, entry: dict[str, Any]) -> str | None:
        """展演活动进入「已确认」前的换版单消费校验；返回错误消息或 None。"""
        sheet_no = entry.get("换版单号") or entry.get("sheet_no") or entry.get("活动时段换版单") or entry.get("换版单")
        if not sheet_no:
            # 未关联换版单的活动沿用既有流程（兼容旧数据与通用模块测试）
            return None
        sheet = schedule_repo.get_sheet(str(sheet_no))
        if sheet is None:
            return f"关联的活动时段换版单 {sheet_no} 不存在，请先完成节庆时间迁移生成换版单"
        if sheet.get("status") == "待补" or not sheet.get("session_id"):
            reasons = sheet.get("pending_reasons") or []
            detail = "；".join(r.get("message", "") if isinstance(r, dict) else str(r) for r in reasons)
            return (f"换版单 {sheet_no} 的活动时段仍待补{('：' + detail) if detail else ''}，"
                    "不能据猜测档期发送确认；可先保留排演草案，待日期与场地补全后再核对")
        consumption = sheet.get("consumption")
        if sheet.get("status") != "已核对" or not consumption:
            return (f"换版单 {sheet_no} 尚未被展演活动消费核对，"
                    "请先消费活动时段换版单核对跨地日期，再执行确认")
        linked_ex = consumption.get("exhibition_id")
        if linked_ex is not None and int(linked_ex) != int(entry["id"]):
            return (f"换版单 {sheet_no} 已由展演活动「{consumption.get('exhibition_name') or linked_ex}」"
                    "消费核对，本活动需重新消费该换版单后再确认")
        return None

    # ---------------- 办结回执 ----------------

    def record_completion(self, module: str, entry: dict[str, Any], action: str) -> dict[str, Any]:
        """状态进入已确认时写不可变办结回执，保留当时采用的日期原文。"""
        time_text = str(entry.get("时间安排") or entry.get("举办时间") or "")
        receipt = {
            "receipt_no": f"CJ-{schedule_repo.next_seq('completion'):04d}",
            "kind": "completion",
            "module": module,
            "entry_id": int(entry["id"]),
            "entry_name": str(entry.get("节庆名称") or entry.get("活动名称") or ""),
            "action": action,
            "adopted_date": first_date_in_text(time_text),
            "adopted_text": time_text,
            "status": str(entry.get("status") or "已确认"),
            "sheet_no": entry.get("换版单号"),
            "created_at": now_iso(),
        }
        schedule_repo.insert_completion_receipt(receipt)
        return receipt

    def list_completion_receipts(self, module: str | None = None, entry_id: int | None = None) -> list[dict[str, Any]]:
        return schedule_repo.list_completion_receipts(module, entry_id)

    # ---------------- 档期查询 / 回滚展示 / 概览 ----------------

    def schedule_on_date(self, day: str) -> list[dict[str, Any]]:
        return schedule_repo.list_sessions(date=day)

    def set_display_mode(self, mode: str) -> dict[str, Any]:
        if mode not in ("new", "legacy", "parallel"):
            raise ScheduleRuleError("展示模式只支持 new / legacy / parallel")
        schedule_repo.meta_set("display_mode", mode)
        return self.rollback_view()

    def rollback_view(self) -> dict[str, Any]:
        """回滚展示：并排返回旧版原文记录与新版时段；只读，绝不删除新办时段。"""
        mode = schedule_repo.meta_get("display_mode", "parallel") or "parallel"
        festival_rows = list(store.rows("festival"))
        legacy = [
            {
                "id": r.get("id"),
                "节庆名称": r.get("节庆名称"),
                "举办地点": r.get("举办地点"),
                "时间安排": r.get("时间安排"),
                "status": r.get("status"),
                "迁移状态": r.get("迁移状态"),
                "换版单号": r.get("换版单号"),
            }
            for r in festival_rows
        ]
        sessions = schedule_repo.list_sessions()
        sheets = schedule_repo.list_sheets()
        receipts = schedule_repo.list_receipts()
        applications = schedule_repo.list_applications()
        return {
            "ok": True,
            "display_mode": mode,
            "rolled_back": mode == "legacy",
            "note": "回滚展示仅切换为旧版自由文本视图，新格式时段、换版单与申请记录均保留",
            "legacy_festivals": legacy,
            "new_sessions": sessions,
            "sheets": sheets,
            "receipts": receipts,
            "applications": applications,
            "preserved_session_count": len(sessions),
            "effective_session_count": len([s for s in sessions if s.get("effective")]),
        }

    def overview(self) -> dict[str, Any]:
        receipts = schedule_repo.list_receipts()
        sheets = schedule_repo.list_sheets()
        sessions = schedule_repo.list_sessions()
        apps = schedule_repo.list_applications()
        completions = schedule_repo.list_completion_receipts()
        return {
            "receipt_total": len(receipts),
            "migrated_total": len([r for r in receipts if r["status"] == "已迁移"]),
            "pending_total": len([r for r in receipts if r["status"] == "待补"]),
            "sheet_total": len(sheets),
            "sheet_verified_total": len([s for s in sheets if s.get("status") == "已核对"]),
            "sheet_pending_total": len([s for s in sheets if s.get("status") == "待补"]),
            "session_total": len(sessions),
            "effective_total": len([s for s in sessions if s.get("effective")]),
            "application_total": len(apps),
            "application_channels": {
                channel: len([a for a in apps if a.get("channel") == channel])
                for channel in sorted({a.get("channel", "unknown") for a in apps})
            },
            "completion_receipt_total": len(completions),
            "display_mode": schedule_repo.meta_get("display_mode", "parallel") or "parallel",
        }


def json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


schedule_service = FestivalScheduleService()
