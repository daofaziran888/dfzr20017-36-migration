"""节庆时段迁移与活动时段换版单接口。

主路径前缀 ``/api/festival-time``，同时提供 /api/festival/... 与
/api/exhibition/... 下的同义入口，方便旧工作台与新版部署并行对接。
所有业务规则都在 ``app.services.festival_migration`` / ``timekit`` 中，
路由层只做参数解析与回执包装。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.festival_migration import ScheduleRuleError, schedule_service
from app.schedule_store import schedule_repo

router = APIRouter(prefix="/api", tags=["节庆时段换版"])


def _rule_error(exc: ScheduleRuleError) -> dict[str, Any]:
    return {"ok": False, "message": str(exc)}


# ---------------- 迁移 ----------------

@router.post("/festival-time/migrate")
@router.post("/festival-time/migration")
@router.post("/festival/migrate")
def migrate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """迁移节庆时间记录：带 source_id 迁移单条，否则迁移全部。"""
    actor = str(payload.get("actor") or "档期管理员")
    source_id = payload.get("source_id") or payload.get("festival_id")
    try:
        if source_id is not None and not payload.get("migrate_all"):
            receipt = schedule_service.migrate_festival(int(source_id), actor=actor)
            status_text = "已迁移" if receipt.get("status") == "已迁移" else "待补"
            return {
                "ok": True,
                "message": f"迁移回执 {receipt.get('receipt_no')}：{status_text}"
                           + ("（重复迁移，沿用原回执）" if receipt.get("replayed") else ""),
                "receipt": receipt,
                "receipts": [receipt],
                "replayed": bool(receipt.get("replayed")),
            }
        result = schedule_service.migrate_all(actor=actor)
        return {
            "ok": True,
            "message": f"节庆时间迁移完成：可辨认已迁移 {len(result['migrated'])} 条，"
                       f"待补 {len(result['pending'])} 条",
            **result,
        }
    except ScheduleRuleError as exc:
        return _rule_error(exc)


@router.post("/festival-time/festival/{source_id}/migrate")
@router.post("/festival-time/migrate/{source_id}")
@router.post("/festival/{source_id}/migrate")
@router.post("/festival/migrate/{source_id}")
def migrate_one(source_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    actor = str(payload.get("actor") or "档期管理员")
    try:
        receipt = schedule_service.migrate_festival(source_id, actor=actor)
        return {
            "ok": True,
            "message": f"迁移回执 {receipt.get('receipt_no')}：{receipt.get('status')}"
                       + ("（重复迁移，沿用原回执，未重复占用档期）" if receipt.get("replayed") else ""),
            "receipt": receipt,
            "receipts": [receipt],
            "replayed": bool(receipt.get("replayed")),
        }
    except ScheduleRuleError as exc:
        return _rule_error(exc)


# ---------------- 迁移回执 ----------------

@router.get("/festival-time/receipts")
@router.get("/festival/receipts")
def list_receipts(status: str | None = Query(default=None),
                  source_module: str | None = Query(default="festival")) -> dict[str, Any]:
    items = schedule_repo.list_receipts(status=status, source_module=source_module)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/festival-time/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    receipt = schedule_repo.get_receipt(receipt_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"迁移回执 {receipt_no} 不存在")
    return {"ok": True, "receipt": receipt}


# ---------------- 新格式时段 ----------------

@router.get("/festival-time/sessions")
@router.get("/festival/sessions")
def list_sessions(festival_key: str | None = Query(default=None),
                  date: str | None = Query(default=None),
                  venue_tz: str | None = Query(default=None)) -> dict[str, Any]:
    items = schedule_repo.list_sessions(festival_key=festival_key, date=date, venue_tz=venue_tz)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/festival-time/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    session = schedule_repo.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"时段 {session_id} 不存在")
    return {"ok": True, "session": session}


@router.get("/festival-time/schedule")
def schedule_on_date(date: str = Query(..., description="场地本地日期 YYYY-MM-DD")) -> dict[str, Any]:
    """档期核对：返回在某场地本地日期内占用的全部时段（跨午夜会占用次日）。"""
    items = schedule_service.schedule_on_date(date)
    return {"ok": True, "date": date, "items": items, "total": len(items)}


# ---------------- 活动时段换版单 ----------------

@router.get("/festival-time/sheets")
@router.get("/festival-time/version-sheets")
@router.get("/festival-time/change-sheets")
@router.get("/festival-time/session-sheets")
@router.get("/festival/version-sheets")
@router.get("/festival/sheets")
def list_sheets(status: str | None = Query(default=None),
                festival_id: int | None = Query(default=None)) -> dict[str, Any]:
    items = schedule_service.list_sheets(status=status, festival_id=festival_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/festival-time/sheets/{sheet_no}")
@router.get("/festival-time/version-sheets/{sheet_no}")
def get_sheet(sheet_no: str) -> dict[str, Any]:
    try:
        sheet = schedule_service.get_sheet(sheet_no)
    except ScheduleRuleError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    session = schedule_repo.get_session(sheet["session_id"]) if sheet.get("session_id") else None
    applications = schedule_service.list_applications(sheet.get("festival_key"))
    return {"ok": True, "sheet": sheet, "session": session, "applications": applications}


@router.get("/festival-time/sheets/{sheet_no}/cross-check")
@router.get("/festival-time/version-sheets/{sheet_no}/cross-check")
def sheet_cross_check(sheet_no: str) -> dict[str, Any]:
    """只做跨地日期核对（不登记消费），供展演策划在确认前预核对。"""
    try:
        sheet = schedule_service.get_sheet(sheet_no)
    except ScheduleRuleError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    session = schedule_repo.get_session(sheet["session_id"]) if sheet.get("session_id") else None
    if session is None:
        return {"ok": False, "message": f"换版单 {sheet_no} 时段待补，暂无跨地核对表", "sheet": sheet}
    from app import timekit
    return {"ok": True, "sheet_no": sheet_no, "cross_check": timekit.cross_region_check(session)}


@router.post("/festival-time/sheets/{sheet_no}/consume")
@router.post("/festival-time/version-sheets/{sheet_no}/consume")
@router.post("/festival-time/change-sheets/{sheet_no}/consume")
@router.post("/festival-time/sheets/{sheet_no}/verify")
@router.post("/festival-time/sheets/{sheet_no}/check")
@router.post("/festival/version-sheets/{sheet_no}/consume")
@router.post("/festival/sheets/{sheet_no}/consume")
def consume_sheet(sheet_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """展演活动消费换版单：核对跨地日期并登记消费。"""
    try:
        sheet = schedule_service.consume_sheet(
            sheet_no,
            exhibition_id=payload.get("exhibition_id") or payload.get("exhibitionId"),
            note=payload.get("note"),
            actor=str(payload.get("actor") or "展演策划"),
        )
        return {"ok": True, "message": f"换版单 {sheet_no} 已消费核对，跨地日期一致，可据此确认展演活动",
                "sheet": sheet}
    except ScheduleRuleError as exc:
        return _rule_error(exc)


@router.post("/exhibition/{exhibition_id}/consume-sheet")
def consume_for_exhibition(exhibition_id: int,
                           payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """展演活动策划侧入口：绑定换版单到本活动并完成消费核对。"""
    sheet_no = payload.get("sheet_no") or payload.get("换版单号") or payload.get("sheetNo")
    if not sheet_no:
        return _rule_error(ScheduleRuleError("缺少 sheet_no（活动时段换版单编号）"))
    try:
        result = schedule_service.consume_for_exhibition(
            exhibition_id, str(sheet_no), note=payload.get("note"))
        return {"ok": True,
                "message": f"展演活动 {exhibition_id} 已消费换版单 {sheet_no} 并核对跨地日期",
                "entry": result["entry"], "sheet": result["sheet"]}
    except ScheduleRuleError as exc:
        return _rule_error(exc)


# ---------------- 申请（新旧工作台并行提交） ----------------

@router.post("/festival-time/applications")
@router.post("/festival/applications")
def submit_application(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        return schedule_service.submit_application(payload)
    except ScheduleRuleError as exc:
        return _rule_error(exc)


@router.get("/festival-time/applications")
@router.get("/festival/applications")
def list_applications(festival_key: str | None = Query(default=None)) -> dict[str, Any]:
    items = schedule_service.list_applications(festival_key)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/festival-time/applications/{app_no}")
def get_application(app_no: str) -> dict[str, Any]:
    app = schedule_service.get_application(app_no)
    if app is None:
        raise HTTPException(status_code=404, detail=f"申请 {app_no} 不存在")
    return {"ok": True, "application": app}


# ---------------- 办结回执 ----------------

@router.get("/festival-time/completion-receipts")
def list_completion_receipts(module: str | None = Query(default=None),
                             entry_id: int | None = Query(default=None)) -> dict[str, Any]:
    items = schedule_service.list_completion_receipts(module=module, entry_id=entry_id)
    return {"ok": True, "items": items, "total": len(items)}


# ---------------- 概览 / 回滚展示 ----------------

@router.get("/festival-time/overview")
def overview() -> dict[str, Any]:
    return {"ok": True, **schedule_service.overview()}


@router.get("/festival-time/rollback-view")
def rollback_view() -> dict[str, Any]:
    return schedule_service.rollback_view()


@router.post("/festival-time/display-mode")
def set_display_mode(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    mode = str(payload.get("mode") or "parallel")
    try:
        return schedule_service.set_display_mode(mode)
    except ScheduleRuleError as exc:
        return _rule_error(exc)


@router.post("/festival-time/rollback")
def rollback(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """回滚到旧版展示模式；新办时段/换版单/申请全部保留。"""
    view = schedule_service.set_display_mode("legacy")
    view["message"] = "已切换为旧版回滚展示；新办时段未被抹除"
    return view
