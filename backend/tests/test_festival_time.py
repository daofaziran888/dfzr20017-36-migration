"""节庆时间迁移、活动时段换版单与展演核对的端到端/领域测试。

覆盖任务约定的全部验收点：
- 可辨认旧时间按举办地时区解释且保留原文；新旧环境可核对；
- 缺日期 / 场地不可辨别进入待补，不猜时段；
- 跨午夜正确占用次日；切换前办结回执保留原采用日期；
- 重复迁移幂等不重复占档期；
- 新旧工作台并行提交可追两次申请与一个生效时段；
- 回滚展示不抹掉新办时段；
- 展演确认必须消费换版单核对跨地日期；待补只能留草案不能确认。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.schedule_store import schedule_repo


# ---------------------------------------------------------------------------
# 纯解析层
# ---------------------------------------------------------------------------

def test_parse_urumqi_local_cross_midnight():
    from app.timekit import parse_legacy_schedule, cross_region_check

    parsed = parse_legacy_schedule(
        "2026年10月3日（周六）20:00-次日00:30（当地时间）",
        "乌鲁木齐市国际大巴扎",
    )
    assert parsed.recognizable is True
    assert parsed.venue_zone is not None
    assert parsed.venue_zone.iana == "Asia/Urumqi"
    session = parsed.session_dict()
    assert session["utc_offset"] == "+06:00"
    assert session["start_local"] == "2026-10-03T20:00:00+06:00"
    assert session["end_local"] == "2026-10-04T00:30:00+06:00"
    assert session["start_utc"] == "2026-10-03T14:00:00Z"
    assert session["end_utc"] == "2026-10-03T18:30:00Z"
    assert session["crosses_midnight"] is True
    assert session["occupied_dates"] == ["2026-10-03", "2026-10-04"]
    assert session["duration_minutes"] == 270
    # 原文保留在新格式时段中，新旧环境都能核对
    assert "2026年10月3日（周六）" in session["raw_text"]
    assert "次日00:30" in session["raw_text"]
    cross = cross_region_check(session)
    assert cross["venue_dates"] == ["2026-10-03", "2026-10-04"]
    assert cross["viewer_dates"] == ["2026-10-03", "2026-10-04"]
    assert parsed.weekday_label == "周六"
    assert parsed.weekday_mismatch is False


def test_parse_weekend_only_goes_pending_without_session():
    from app.timekit import parse_legacy_schedule

    parsed = parse_legacy_schedule("周末", "乌鲁木齐市国际大巴扎")
    assert parsed.recognizable is False
    codes = {r["code"] for r in parsed.reasons}
    assert "weekend_only" in codes
    assert parsed.start_local is None and parsed.end_local is None


def test_parse_missing_date_and_unknown_venue():
    from app.timekit import parse_legacy_schedule

    p1 = parse_legacy_schedule("20:00-22:00", "某未知文化广场")
    assert p1.recognizable is False
    assert "missing_date" in {r["code"] for r in p1.reasons}
    assert "venue_unresolved" in {r["code"] for r in p1.reasons}

    p2 = parse_legacy_schedule("2026年10月3日 20:00-22:00", "一个无法辨别的场地")
    assert p2.recognizable is False
    assert "venue_unresolved" in {r["code"] for r in p2.reasons}


def test_parse_chinese_clock_forms_and_venue_keywords():
    from app.timekit import parse_legacy_schedule

    p = parse_legacy_schedule("2026/10/3 晚上8点至次日凌晨0点30分", "喀什古城")
    assert p.recognizable is True
    s = p.session_dict()
    assert s["start_utc"] == "2026-10-03T14:00:00Z"
    assert s["end_utc"] == "2026-10-03T18:30:00Z"
    assert s["occupied_dates"] == ["2026-10-03", "2026-10-04"]

    p2 = parse_legacy_schedule("2026-12-12 19:30-21:00", "国家大剧院")
    assert p2.venue_zone.iana == "Asia/Shanghai"
    assert p2.session_dict()["start_utc"] == "2026-12-12T11:30:00Z"


def test_cross_region_date_shift_for_western_venue():
    """乌鲁木齐深夜场在北京时间侧可能只落在次日，核对表必须暴露日期差。"""
    from app.timekit import parse_legacy_schedule, cross_region_check

    p = parse_legacy_schedule("2026年10月3日 23:00-次日01:00", "乌鲁木齐")
    s = p.session_dict()
    assert s["occupied_dates"] == ["2026-10-03", "2026-10-04"]
    cross = cross_region_check(s, viewer_tz="Asia/Shanghai")
    assert cross["viewer_dates"] == ["2026-10-04"]
    assert cross["date_set_diff"]["only_venue"] == ["2026-10-03"]


# ---------------------------------------------------------------------------
# 服务层：迁移 / 回执 / 幂等
# ---------------------------------------------------------------------------

@pytest.fixture
def festival_svc():
    from app.services.festival import FestivalService
    return FestivalService()


def _create_festival(svc, *, name="喀什古尔邦节展演", venue="乌鲁木齐市国际大巴扎",
                     text="2026年10月3日（周六）20:00-次日00:30（当地时间）"):
    entry, missing = svc.create_entry({
        "节庆名称": name, "举办地点": venue, "时间安排": text,
        "参与项目": "维吾尔族歌舞", "登记编号": "FEST-SCEN-1", "负责人": "档期管理员",
    })
    assert missing == []
    return entry


def test_migration_happy_path_produces_receipt_session_and_sheet(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc)
    receipt = schedule_service.migrate_festival(entry["id"])
    assert receipt["status"] == "已迁移"
    assert receipt["receipt_no"].startswith("RCV-")
    assert receipt["sheet_no"].startswith("HBB-")
    assert receipt["session_id"].startswith("SES-")
    # 原文保留
    assert receipt["raw_text"].startswith("2026年10月3日")
    assert "当地时间" in receipt["raw_text"]

    session = schedule_repo.get_session(receipt["session_id"])
    assert session["venue_tz"] == "Asia/Urumqi"
    assert session["start_utc"] == "2026-10-03T14:00:00Z"
    assert session["occupied_dates"] == ["2026-10-03", "2026-10-04"]
    assert session["effective"] is True

    sheet = schedule_service.get_sheet(receipt["sheet_no"])
    assert sheet["status"] == "待核对"
    assert sheet["session_id"] == receipt["session_id"]
    assert sheet["cross_check"]["venue_dates"] == ["2026-10-03", "2026-10-04"]

    # 节庆行同时保留旧文本并带上新格式标注，旧工作台仍可核对
    row = festival_svc.get_entry(entry["id"])
    assert row["时间安排"].startswith("2026年10月3日")
    assert "当地时间" in row["时间安排"]
    assert row["迁移状态"] == "已迁移"
    assert row["换版单号"] == receipt["sheet_no"]
    assert row["时段"]["end_date"] == "2026-10-04"


def test_migration_weekend_and_unknown_venue_are_pending(festival_svc):
    from app.services.festival_migration import schedule_service

    weekend = _create_festival(
        festival_svc, name="周末场节庆", venue="乌鲁木齐市国际大巴扎", text="周末")
    r1 = schedule_service.migrate_festival(weekend["id"])
    assert r1["status"] == "待补"
    assert r1["session_id"] is None
    codes = {x["code"] for x in r1["reasons"]}
    assert "weekend_only" in codes
    sheet = schedule_service.get_sheet(r1["sheet_no"])
    assert sheet["status"] == "待补"
    assert sheet["session_id"] is None

    unknown = _create_festival(
        festival_svc, name="来历不明节庆", venue="某无名场地", text="2026年10月3日 20:00-22:00")
    r2 = schedule_service.migrate_festival(unknown["id"])
    assert r2["status"] == "待补"
    assert "venue_unresolved" in {x["code"] for x in r2["reasons"]}


def test_repeated_migration_is_idempotent_and_does_not_reoccupy(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc)
    r1 = schedule_service.migrate_festival(entry["id"])
    r2 = schedule_service.migrate_festival(entry["id"])
    assert r2.get("replayed") is True
    assert r2["receipt_no"] == r1["receipt_no"]
    assert r2["session_id"] == r1["session_id"]

    receipts = schedule_repo.list_receipts(source_module="festival")
    assert [r for r in receipts if r["source_id"] == entry["id"]].__len__() == 1
    sessions = schedule_repo.list_sessions(festival_key=f"festival:{entry['id']}")
    assert len(sessions) == 1
    # 档期查询次日仍能查到该跨午夜时段，但没有重复占用
    on_next_day = schedule_service.schedule_on_date("2026-10-04")
    assert len([s for s in on_next_day if s["session_id"] == r1["session_id"]]) == 1


def test_completion_receipt_before_switch_keeps_original_date(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc)
    eid = entry["id"]
    # 切换前：旧工作台先办结确认，回执采用旧文本里的日期 2026-10-03
    confirmed, msg = festival_svc.run_action(eid, "安排节庆")
    assert confirmed is not None and confirmed["status"] == "已确认"

    crs = schedule_service.list_completion_receipts("festival", eid)
    assert len(crs) == 1
    assert crs[0]["adopted_date"] == "2026-10-03"
    assert crs[0]["adopted_text"].startswith("2026年10月3日")

    # 迁移把跨午夜时段正确放到次日；旧办结回执日期不得被改写
    receipt = schedule_service.migrate_festival(eid)
    assert receipt["status"] == "已迁移"
    session = schedule_repo.get_session(receipt["session_id"])
    assert session["end_date"] == "2026-10-04"

    crs_after = schedule_service.list_completion_receipts("festival", eid)
    assert len(crs_after) == 1
    assert crs_after[0]["receipt_no"] == crs[0]["receipt_no"]
    assert crs_after[0]["adopted_date"] == "2026-10-03"


# ---------------------------------------------------------------------------
# 并行申请 / 冲突消解
# ---------------------------------------------------------------------------

def test_parallel_applications_trace_two_apps_and_one_effective_slot(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc)
    key = f"festival:{entry['id']}"

    old_payload = {
        "festival_id": entry["id"], "channel": "old_workbench",
        "raw_text": "2026年10月3日（周六）20:00-次日00:30（当地时间）",
        "venue": "乌鲁木齐市国际大巴扎",
    }
    new_payload = {
        "festival_id": entry["id"], "channel": "new_deployment",
        "submitter": "档期管理员",
        "slot": {
            "venue": "乌鲁木齐市国际大巴扎", "venue_tz": "Asia/Urumqi",
            "start_local": "2026-10-03T20:00:00+06:00",
            "end_local": "2026-10-04T00:30:00+06:00",
            "raw_text": "2026年10月3日 20:00-次日00:30 当地时间（新版格式）",
        },
    }

    # 真正并行提交（两个线程各自开连接写库）
    barrier = threading.Barrier(2)

    def submit(payload):
        barrier.wait()
        return schedule_service.submit_application(payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(submit, old_payload), pool.submit(submit, new_payload)]
        results = [f.result(timeout=30) for f in futs]

    apps = schedule_service.list_applications(key)
    assert len(apps) == 2
    channels = {a["channel"] for a in apps}
    assert channels == {"old_workbench", "new_deployment"}

    resolution = results[0]
    sheet = resolution["sheet"]
    assert set(sheet["applications"]) == {a["app_no"] for a in apps}
    effective = schedule_repo.list_sessions(festival_key=key)
    effective_ones = [s for s in effective if s.get("effective")]
    assert len(effective_ones) == 1
    # 两份信息描述同一时刻 → 指纹相同，不产生第二个时段
    assert len(effective) == 1
    assert resolution["conflict"] is False
    assert effective_ones[0]["start_utc"] == "2026-10-03T14:00:00Z"


def test_conflicting_applications_still_have_one_effective(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc)
    key = f"festival:{entry['id']}"
    r1 = schedule_service.submit_application({
        "festival_id": entry["id"], "channel": "old_workbench",
        "raw_text": "2026年10月3日 20:00-22:00", "venue": "乌鲁木齐",
    })
    r2 = schedule_service.submit_application({
        "festival_id": entry["id"], "channel": "new_deployment",
        "slot": {"venue": "乌鲁木齐", "venue_tz": "Asia/Urumqi",
                 "start_local": "2026-10-05T20:00:00+06:00",
                 "end_local": "2026-10-05T22:00:00+06:00"},
    })
    # 第二次提交后才出现两个不同时段指纹 → 冲突成立，且消解到唯一生效时段
    assert r1["conflict"] is False  # 第一次提交时只有一个候选
    assert r2["conflict"] is True
    final_resolution = schedule_service._resolve_key(key)
    assert final_resolution["conflict"] is True
    apps = schedule_service.list_applications(key)
    assert len(apps) == 2
    sessions = schedule_repo.list_sessions(festival_key=key)
    assert len([s for s in sessions if s.get("effective")]) == 1
    states = {a["app_no"]: a["state"] for a in apps}
    assert "adopted" in states.values()
    assert "conflicted" in states.values()
    sheet = schedule_service.get_sheet(r2["sheet"]["sheet_no"])
    assert len(sheet["applications"]) == 2


def test_weekend_application_is_traceable_but_never_effective(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc, name="同一节庆", text="2026年10月3日 20:00-22:00")
    key = f"festival:{entry['id']}"
    r = schedule_service.submit_application({
        "festival_id": entry["id"], "channel": "old_workbench",
        "raw_text": "周末", "venue": "乌鲁木齐市国际大巴扎",
    })
    assert r["application"]["parse_status"] == "pending"
    assert r["effective_session"] is None
    assert r["sheet"]["status"] == "待补"
    apps = schedule_service.list_applications(key)
    assert len(apps) == 1 and apps[0]["state"] == "pending"


# ---------------------------------------------------------------------------
# 回滚展示
# ---------------------------------------------------------------------------

def test_rollback_view_keeps_new_sessions(festival_svc):
    from app.services.festival_migration import schedule_service

    entry = _create_festival(festival_svc)
    schedule_service.migrate_festival(entry["id"])
    view = schedule_service.rollback_view()
    assert view["preserved_session_count"] >= 1
    assert any(s["session_id"] for s in view["new_sessions"])
    assert any(f["id"] == entry["id"] and f["时间安排"].startswith("2026年10月3日")
               for f in view["legacy_festivals"])

    rolled = schedule_service.set_display_mode("legacy")
    assert rolled["display_mode"] == "legacy" and rolled["rolled_back"] is True
    assert rolled["preserved_session_count"] == len(schedule_repo.list_sessions())
    # 回滚后新时段仍生效
    assert len(schedule_repo.list_effective_sessions()) >= 1


# ---------------------------------------------------------------------------
# HTTP 集成：换版单消费闸门 + 路由别名
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    from app.main import app
    from fastapi.testclient import TestClient
    return TestClient(app)


def _create_festival_http(client, **over):
    values = {
        "节庆名称": "喀什古尔邦节展演", "举办地点": "乌鲁木齐市国际大巴扎",
        "时间安排": "2026年10月3日（周六）20:00-次日00:30（当地时间）",
    }
    values.update(over)
    resp = client.post("/api/festival", json={"values": values})
    assert resp.status_code == 200 and resp.json()["ok"] is True, resp.text
    return resp.json()["entry"]


def _create_exhibition_http(client, sheet_no=None, name="跨地非遗展演"):
    values = {
        "活动名称": name, "展演形式": "歌舞展演", "举办时间": "2026-10-03 20:00",
        "参与传承人": "",
    }
    if sheet_no:
        values["换版单号"] = sheet_no
    resp = client.post("/api/exhibition", json={"values": values})
    assert resp.json()["ok"] is True, resp.text
    return resp.json()["entry"]


def test_http_full_workflow_consume_sheet_then_confirm(client):
    fest = _create_festival_http(client)
    # 通过通用动作接口触发迁移（旧工作台也能走的入口）
    resp = client.post(f"/api/festival/{fest['id']}/actions", json={"action": "迁移时段"})
    data = resp.json()
    assert data["ok"] is True, data
    receipt_no = data["entry"]["迁移回执号"]
    sheet_no = data["entry"]["换版单号"]
    assert receipt_no.startswith("RCV-") and sheet_no.startswith("HBB-")

    # 重复动作 → 幂等回执
    resp2 = client.post(f"/api/festival/{fest['id']}/actions", json={"action": "迁移时段"})
    assert resp2.json()["ok"] is True
    assert resp2.json()["entry"]["迁移回执号"] == receipt_no

    # 换版单详情含跨地核对
    resp = client.get(f"/api/festival-time/sheets/{sheet_no}")
    assert resp.status_code == 200
    sheet = resp.json()["sheet"]
    assert sheet["status"] == "待核对"
    assert sheet["cross_check"]["venue_dates"] == ["2026-10-03", "2026-10-04"]

    # 展演活动登记（草稿）并关联换版单
    ex = _create_exhibition_http(client, sheet_no=sheet_no)
    eid = ex["id"]
    assert ex["status"] == "草稿"

    # 未消费就确认 → 被拦截，活动仍是草稿
    resp = client.post(f"/api/exhibition/{eid}/actions", json={"action": "策划活动"})
    body = resp.json()
    assert body["ok"] is False
    assert "消费" in body["message"] or "核对" in body["message"]
    got = client.get(f"/api/exhibition/{eid}").json()
    assert got["status"] == "草稿"

    # 消费换版单（绑定本活动）
    resp = client.post(f"/api/exhibition/{eid}/consume-sheet", json={"sheet_no": sheet_no})
    assert resp.json()["ok"] is True, resp.text
    assert resp.json()["sheet"]["status"] == "已核对"

    # 再次确认 → 成功
    resp = client.post(f"/api/exhibition/{eid}/actions", json={"action": "策划活动"})
    body = resp.json()
    assert body["ok"] is True, body
    assert body["entry"]["status"] == "已确认"

    # 办结回执记录原采用日期
    cr = client.get(f"/api/festival-time/completion-receipts?module=exhibition&entry_id={eid}").json()
    assert cr["total"] == 1
    assert cr["items"][0]["adopted_date"] == "2026-10-03"


def test_http_pending_sheet_allows_draft_but_blocks_confirmation(client):
    fest = _create_festival_http(client, name="周末场", 时间安排="周末")
    resp = client.post("/api/festival-time/migrate", json={"source_id": fest["id"]})
    assert resp.json()["receipt"]["status"] == "待补"
    sheet_no = resp.json()["receipt"]["sheet_no"]

    ex = _create_exhibition_http(client, sheet_no=sheet_no, name="待补档期展演")
    assert ex["status"] == "草稿"
    assert "待补" in ex.get("备注说明", "")

    resp = client.post(f"/api/exhibition/{ex['id']}/actions", json={"action": "策划活动"})
    body = resp.json()
    assert body["ok"] is False
    assert "待补" in body["message"]
    assert "猜测" in body["message"] or "草案" in body["message"]
    assert client.get(f"/api/exhibition/{ex['id']}").json()["status"] == "草稿"

    # 直接消费待补换版单也被拒绝
    resp = client.post(f"/api/festival-time/sheets/{sheet_no}/consume", json={})
    assert resp.json()["ok"] is False and "待补" in resp.json()["message"]


def test_http_parallel_applications_endpoint_and_alias_routes(client):
    fest = _create_festival_http(client)
    payload_old = {
        "festival_id": fest["id"], "channel": "old_workbench",
        "raw_text": "2026年10月3日 20:00-次日00:30（当地时间）",
        "venue": "乌鲁木齐市国际大巴扎",
    }
    payload_new = {
        "festival_id": fest["id"], "channel": "new_deployment",
        "slot": {"venue": "乌鲁木齐市国际大巴扎", "venue_tz": "Asia/Urumqi",
                 "start_local": "2026-10-03T20:00:00+06:00",
                 "end_local": "2026-10-04T00:30:00+06:00"},
    }
    r1 = client.post("/api/festival-time/applications", json=payload_old).json()
    r2 = client.post("/api/festival/applications", json=payload_new).json()  # 别名路由
    assert r1["ok"] and r2["ok"]
    apps = client.get(f"/api/festival-time/applications?festival_key=festival:{fest['id']}").json()
    assert apps["total"] == 2
    sheets = client.get("/api/festival-time/sheets").json()
    assert sheets["total"] >= 1
    sheet_no = r1["sheet"]["sheet_no"]
    detail = client.get(f"/api/festival-time/version-sheets/{sheet_no}").json()
    assert len(detail["sheet"]["applications"]) == 2
    effective = [s for s in client.get("/api/festival-time/sessions").json()["items"]
                 if s["festival_key"] == f"festival:{fest['id']}" and s.get("effective")]
    assert len(effective) == 1


def test_http_schedule_and_rollback_and_overview(client):
    fest = _create_festival_http(client)
    client.post("/api/festival-time/migrate", json={"source_id": fest["id"]})

    on_next = client.get("/api/festival-time/schedule?date=2026-10-04").json()
    assert on_next["total"] == 1
    assert on_next["items"][0]["crosses_midnight"] is True

    rollback = client.post("/api/festival-time/rollback", json={}).json()
    assert rollback["ok"] is True and rollback["display_mode"] == "legacy"
    assert rollback["preserved_session_count"] >= 1
    assert len(rollback["new_sessions"]) == rollback["preserved_session_count"]

    overview = client.get("/api/festival-time/overview").json()
    assert overview["ok"] is True
    assert overview["migrated_total"] >= 1
    assert overview["effective_total"] >= 1


def test_http_migrate_all_includes_seed_records_as_pending_or_migrated(client):
    # 种子节庆是占位文本（地点不可辨别），批量迁移不应报错且全部出具回执
    resp = client.post("/api/festival-time/migrate", json={}).json()
    assert resp["ok"] is True
    assert resp["total"] >= 3
    receipts = client.get("/api/festival-time/receipts", params={"source_module": "festival"}).json()
    assert receipts["total"] == resp["total"]
    # 每条原记录恰好一张回执
    ids = [r["source_id"] for r in receipts["items"]]
    assert len(ids) == len(set(ids))


def test_legacy_exhibition_without_sheet_keeps_legacy_confirmation(client):
    """未关联换版单的普通展演沿用旧流程，避免破坏既有工作台行为。"""
    ex = _create_exhibition_http(client, name="普通展演")
    resp = client.post(f"/api/exhibition/{ex['id']}/actions", json={"action": "策划活动"})
    assert resp.json()["ok"] is True, resp.text
    assert resp.json()["entry"]["status"] == "已确认"


def test_extra_route_aliases_and_cross_check(client):
    fest = _create_festival_http(client)
    # 路径形别名 /api/festival/migrate/{id} 与动作别名「迁移」
    resp = client.post(f"/api/festival/migrate/{fest['id']}", json={})
    assert resp.json()["ok"] is True, resp.text
    receipt_no = resp.json()["receipt"]["receipt_no"]
    sheet_no = resp.json()["receipt"]["sheet_no"]

    # 跨地核对预查询
    cc = client.get(f"/api/festival-time/sheets/{sheet_no}/cross-check")
    assert cc.status_code == 200
    assert cc.json()["cross_check"]["venue_dates"] == ["2026-10-03", "2026-10-04"]

    # 换版单消费的 festival 前缀别名 + verify 别名
    resp = client.post(f"/api/festival/version-sheets/{sheet_no}/consume", json={})
    assert resp.json()["ok"] is True, resp.text
    resp2 = client.post(f"/api/festival-time/sheets/{sheet_no}/verify", json={})
    assert resp2.json()["ok"] is True

    # 通用动作别名「迁移」可幂等触发，回执号一致
    resp = client.post(f"/api/festival/{fest['id']}/actions", json={"action": "迁移"})
    assert resp.json()["ok"] is True
    assert resp.json()["entry"]["迁移回执号"] == receipt_no
    assert "RCV-" in resp.json()["message"]
