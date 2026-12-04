"""展演活动领域服务：策划非遗展演活动，关联传承人和传习所。

跨地展演的举办时间必须以「活动时段换版单」核对后的实际采用时段为准：

- 登记活动时可携带 ``换版单号``，待补换版单也允许登记为草稿（排演草案）；
- 任何把活动推进到「已确认」的动作，都要求关联换版单已被本活动消费核对，
  否则拒绝确认并返回可读原因——不能据猜测档期发送确认。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.business import get_inheritor_names


class ExhibitionService(BaseModuleService):
    MODULE = "exhibition"
    ENTITY = "活动方案"
    OPERATION_TERM = "策划活动"
    ACTION_HOLD = None
    LIST_FIELDS = ["活动名称", "展演形式", "举办时间", "参与传承人", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["活动名称", "展演形式", "举办时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"策划活动": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        inheritor = values.get("参与传承人", "")
        if inheritor:
            names = get_inheritor_names()
            if inheritor not in names:
                values["备注说明"] = (values.get("备注说明", "") +
                                       f"[提醒：「{inheritor}」未在已确认传承人中找到]").strip()

        sheet_no = (values.get("换版单号") or values.get("sheet_no")
                    or values.get("活动时段换版单") or values.get("换版单")
                    or values.get("version_sheet") or values.get("version_sheet_no"))
        entry, missing = super()._create_entry(values)
        if entry is not None and sheet_no:
            entry["换版单号"] = str(sheet_no).strip()
            # 待补换版单：允许保留排演草案，但显式提醒不能确认
            try:
                from app.services.festival_migration import schedule_service
                sheet = schedule_service.get_sheet(str(sheet_no).strip())
                if sheet.get("status") == "待补" or not sheet.get("session_id"):
                    note = f"[提醒：换版单 {sheet_no} 时段待补，仅可保留排演草案，不能据猜测档期确认]"
                    entry["备注说明"] = (entry.get("备注说明") or "") + note
            except Exception:
                # 换版单尚不存在时不阻断登记，确认环节会再次强制校验
                entry["备注说明"] = (entry.get("备注说明") or "") + (
                    f"[提醒：换版单 {sheet_no} 尚未完成迁移核对]")
        return entry, missing

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        target = self.ACTION_RULES.get(action)
        if target == "已确认":
            from app.store import store
            from app.services.festival_migration import schedule_service

            entry = store.find(self.MODULE, entry_id)
            if entry is not None:
                block = schedule_service.assert_exhibition_ready(entry)
                if block:
                    return None, block
        return super()._run_action(entry_id, action)
