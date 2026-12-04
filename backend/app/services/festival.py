"""民俗节庆领域服务：安排非遗相关民俗节庆活动。

时间安排是自由文本；除通用状态流转外，本服务提供「迁移时段」动作，
把该条旧时间记录迁移为场地时区 + 起止时刻的新格式并出具迁移回执/换版单。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.festival_migration import ScheduleRuleError, schedule_service


class FestivalService(BaseModuleService):
    MODULE = "festival"
    ENTITY = "节庆安排"
    OPERATION_TERM = "安排节庆"
    ACTION_HOLD = None
    LIST_FIELDS = ["节庆名称", "举办地点", "时间安排", "参与项目", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["节庆名称", "举办地点", "时间安排"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"安排节庆": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 迁移类动作不改变节庆状态，而是产出迁移回执与活动时段换版单。
    MIGRATION_ACTIONS = {"迁移时段", "迁移时间", "执行迁移", "时段迁移", "迁移"}

    def migrate_time(self, entry_id: int, actor: str = "档期管理员") -> dict[str, Any]:
        """供服务层/脚本直接调用的单条迁移入口（自带 festival 写事务）。"""
        return schedule_service.migrate_festival(entry_id, actor=actor)

    def migrate_all_times(self, actor: str = "档期管理员") -> dict[str, Any]:
        """供服务层/脚本直接调用的全量迁移入口。"""
        return schedule_service.migrate_all(actor=actor)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action in self.MIGRATION_ACTIONS:
            entry = store_find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            try:
                # 已在 run_action 的 store.edit('festival') 事务内，直接走锁定迁移，
                # 复用同一连接提交回执/时段/换版单与行内标注。
                receipt = schedule_service._migrate_locked(entry_id)  # noqa: SLF001
            except ScheduleRuleError as exc:
                return None, str(exc)
            status_text = "已迁移" if receipt.get("status") == "已迁移" else "待补"
            suffix = "（重复迁移，沿用原回执，未重复占用档期）" if receipt.get("replayed") else ""
            return entry, (
                f"节庆「{entry.get('节庆名称')}」时间{status_text}："
                f"迁移回执 {receipt.get('receipt_no')}，换版单 {receipt.get('sheet_no') or '—'}{suffix}"
            )
        return super()._run_action(entry_id, action)


def store_find(module: str, entry_id: int) -> dict[str, Any] | None:
    from app.store import store

    return store.find(module, entry_id)
