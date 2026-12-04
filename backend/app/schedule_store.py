"""节庆时段换版领域的持久化仓库。

状态分五类集合，全部落在主 SQLite 库的独立表中（与 ``modules`` JSON 快照同库，
共享 ``BEGIN IMMEDIATE`` 写锁与超时重试）：

- ``ft_receipts``   迁移回执（同一原记录幂等，重复迁移不新增占用）
- ``ft_sessions``   新格式时段（场地时区 + 起止时刻；同一 UTC 指纹只保留一个生效时段）
- ``ft_sheets``     活动时段换版单（版本化，供展演活动消费核对）
- ``ft_applications``  新旧工作台/新版部署的提交申请（并行冲突可追溯两次申请）
- ``ft_completion_receipts`` 切换前/后的办结回执（一经写入不可变，保留原采用日期）
- ``ft_meta``       序号与展示模式等元数据

在 ``store.edit(...)`` 或 ``store.transaction()`` 内调用时复用活动连接，
保证与 modules JSON 的更新在同一事务提交。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from app.store import store


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today_compact() -> str:
    return datetime.now().strftime("%Y%m%d")


_DDL = [
    """CREATE TABLE IF NOT EXISTS ft_receipts (
        receipt_no TEXT PRIMARY KEY,
        idem_key TEXT UNIQUE NOT NULL,
        source_module TEXT NOT NULL,
        source_id INTEGER NOT NULL,
        source_name TEXT DEFAULT '',
        raw_text TEXT DEFAULT '',
        venue TEXT DEFAULT '',
        status TEXT NOT NULL,
        reasons TEXT DEFAULT '[]',
        session_id TEXT,
        sheet_no TEXT,
        actor TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        migrated_at TEXT,
        data TEXT DEFAULT '{}'
    )""",
    """CREATE TABLE IF NOT EXISTS ft_sessions (
        session_id TEXT PRIMARY KEY,
        festival_key TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        origin TEXT DEFAULT '',
        channel TEXT DEFAULT '',
        source_module TEXT,
        source_id INTEGER,
        app_no TEXT,
        raw_text TEXT DEFAULT '',
        venue TEXT DEFAULT '',
        venue_tz TEXT DEFAULT '',
        utc_offset TEXT DEFAULT '',
        start_local TEXT,
        end_local TEXT,
        start_utc TEXT,
        end_utc TEXT,
        start_date TEXT,
        end_date TEXT,
        occupied_dates TEXT DEFAULT '[]',
        crosses_midnight INTEGER DEFAULT 0,
        duration_minutes INTEGER,
        status TEXT DEFAULT 'candidate',
        effective INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        data TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_ft_sessions_key ON ft_sessions(festival_key)",
    "CREATE INDEX IF NOT EXISTS idx_ft_sessions_fp ON ft_sessions(fingerprint)",
    """CREATE TABLE IF NOT EXISTS ft_sheets (
        sheet_no TEXT PRIMARY KEY,
        festival_key TEXT NOT NULL,
        festival_id INTEGER,
        festival_name TEXT DEFAULT '',
        version INTEGER DEFAULT 1,
        status TEXT NOT NULL,
        old_text TEXT DEFAULT '',
        venue TEXT DEFAULT '',
        venue_tz TEXT DEFAULT '',
        session_id TEXT,
        cross_check TEXT DEFAULT '{}',
        applications TEXT DEFAULT '[]',
        receipt_nos TEXT DEFAULT '[]',
        consumption TEXT,
        history TEXT DEFAULT '[]',
        display_mode TEXT DEFAULT 'new',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        data TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_ft_sheets_key ON ft_sheets(festival_key)",
    """CREATE TABLE IF NOT EXISTS ft_applications (
        app_no TEXT PRIMARY KEY,
        idem_key TEXT UNIQUE NOT NULL,
        festival_key TEXT NOT NULL,
        channel TEXT DEFAULT 'manual',
        submitter TEXT DEFAULT '',
        source_module TEXT,
        source_id INTEGER,
        raw_text TEXT DEFAULT '',
        venue TEXT DEFAULT '',
        slot TEXT,
        parse_status TEXT DEFAULT 'received',
        reasons TEXT DEFAULT '[]',
        session_id TEXT,
        state TEXT DEFAULT 'received',
        seq INTEGER DEFAULT 0,
        submitted_at TEXT NOT NULL,
        data TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_ft_apps_key ON ft_applications(festival_key)",
    """CREATE TABLE IF NOT EXISTS ft_completion_receipts (
        receipt_no TEXT PRIMARY KEY,
        module TEXT NOT NULL,
        entry_id INTEGER NOT NULL,
        entry_name TEXT DEFAULT '',
        action TEXT DEFAULT '',
        adopted_date TEXT DEFAULT '',
        adopted_text TEXT DEFAULT '',
        status TEXT DEFAULT '',
        sheet_no TEXT,
        created_at TEXT NOT NULL,
        data TEXT DEFAULT '{}'
    )""",
    "CREATE INDEX IF NOT EXISTS idx_ft_cr_module ON ft_completion_receipts(module, entry_id)",
    """CREATE TABLE IF NOT EXISTS ft_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
]


class ScheduleRepository:
    """所有方法都通过 ``_db`` 取连接：领域事务内复用，否则自建短连接。"""

    def _create_tables(self, db: sqlite3.Connection) -> None:
        for statement in _DDL:
            db.execute(statement)

    @contextmanager
    def _db(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        active = store.active.get()
        if active is not None:
            db = active[0]
            self._create_tables(db)
            yield db
            # 事务归外层（store.edit / store.transaction）所有，此处不提交
            return
        db = store.connect()
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            self._create_tables(db)
            yield db
            db.commit()
        except Exception:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    # ---- 序号 ----
    def next_seq(self, name: str) -> int:
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO ft_meta(key, value) VALUES(?, '1') "
                "ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)",
                (f"seq:{name}",),
            )
            row = db.execute("SELECT CAST(value AS INTEGER) FROM ft_meta WHERE key=?",
                             (f"seq:{name}",)).fetchone()
            return int(row[0])

    def meta_get(self, key: str, default: str | None = None) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM ft_meta WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO ft_meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # ---- 迁移回执 ----
    def upsert_receipt(self, receipt: dict[str, Any]) -> None:
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO ft_receipts(receipt_no, idem_key, source_module, source_id, "
                "source_name, raw_text, venue, status, reasons, session_id, sheet_no, actor, "
                "created_at, migrated_at, data) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(receipt_no) DO UPDATE SET status=excluded.status, "
                "reasons=excluded.reasons, session_id=excluded.session_id, sheet_no=excluded.sheet_no, "
                "migrated_at=excluded.migrated_at, data=excluded.data",
                (receipt["receipt_no"], receipt["idem_key"], receipt["source_module"],
                 receipt["source_id"], receipt.get("source_name", ""), receipt.get("raw_text", ""),
                 receipt.get("venue", ""), receipt["status"],
                 json.dumps(receipt.get("reasons", []), ensure_ascii=False),
                 receipt.get("session_id"), receipt.get("sheet_no"), receipt.get("actor", ""),
                 receipt["created_at"], receipt.get("migrated_at"),
                 json.dumps(receipt, ensure_ascii=False)),
            )

    def get_receipt_by_idem(self, idem_key: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT data FROM ft_receipts WHERE idem_key=?", (idem_key,)).fetchone()
            return json.loads(row[0]) if row else None

    def get_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT data FROM ft_receipts WHERE receipt_no=?", (receipt_no,)).fetchone()
            return json.loads(row[0]) if row else None

    def list_receipts(self, status: str | None = None, source_module: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT data FROM ft_receipts WHERE 1=1"
        args: list[Any] = []
        if status:
            sql += " AND status=?"
            args.append(status)
        if source_module:
            sql += " AND source_module=?"
            args.append(source_module)
        sql += " ORDER BY rowid"
        with self._db() as db:
            return [json.loads(r[0]) for r in db.execute(sql, args).fetchall()]

    # ---- 时段 ----
    def insert_session(self, session: dict[str, Any]) -> None:
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO ft_sessions(session_id, festival_key, fingerprint, origin, channel, "
                "source_module, source_id, app_no, raw_text, venue, venue_tz, utc_offset, "
                "start_local, end_local, start_utc, end_utc, start_date, end_date, occupied_dates, "
                "crosses_midnight, duration_minutes, status, effective, created_at, data) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (session["session_id"], session["festival_key"], session["fingerprint"],
                 session.get("origin", ""), session.get("channel", ""),
                 session.get("source_module"), session.get("source_id"), session.get("app_no"),
                 session.get("raw_text", ""), session.get("venue", ""), session.get("venue_tz", ""),
                 session.get("utc_offset", ""), session.get("start_local"), session.get("end_local"),
                 session.get("start_utc"), session.get("end_utc"), session.get("start_date"),
                 session.get("end_date"), json.dumps(session.get("occupied_dates", []), ensure_ascii=False),
                 1 if session.get("crosses_midnight") else 0, session.get("duration_minutes"),
                 session.get("status", "candidate"), 1 if session.get("effective") else 0,
                 session["created_at"], json.dumps(session, ensure_ascii=False)),
            )

    def update_session_state(self, session_id: str, status: str, effective: bool) -> None:
        with self._db(write=True) as db:
            db.execute("UPDATE ft_sessions SET status=?, effective=? WHERE session_id=?",
                       (status, 1 if effective else 0, session_id))
            row = db.execute("SELECT data FROM ft_sessions WHERE session_id=?", (session_id,)).fetchone()
            if row:
                data = json.loads(row[0])
                data["status"] = status
                data["effective"] = effective
                db.execute("UPDATE ft_sessions SET data=? WHERE session_id=?",
                           (json.dumps(data, ensure_ascii=False), session_id))

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT data FROM ft_sessions WHERE session_id=?", (session_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def find_session_by_fingerprint(self, festival_key: str, fingerprint: tuple[str, str]) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM ft_sessions WHERE festival_key=? AND fingerprint=? ORDER BY rowid LIMIT 1",
                (festival_key, f"{fingerprint[0]}|{fingerprint[1]}"),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def list_sessions(self, festival_key: str | None = None, date: str | None = None,
                       venue_tz: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT data FROM ft_sessions WHERE 1=1"
        args: list[Any] = []
        if festival_key:
            sql += " AND festival_key=?"
            args.append(festival_key)
        if venue_tz:
            sql += " AND venue_tz=?"
            args.append(venue_tz)
        sql += " ORDER BY rowid"
        with self._db() as db:
            items = [json.loads(r[0]) for r in db.execute(sql, args).fetchall()]
        if date:
            items = [s for s in items if date in (s.get("occupied_dates") or [])]
        return items

    def list_effective_sessions(self) -> list[dict[str, Any]]:
        with self._db() as db:
            rows = db.execute("SELECT data FROM ft_sessions WHERE effective=1 ORDER BY rowid").fetchall()
            return [json.loads(r[0]) for r in rows]

    # ---- 换版单 ----
    def upsert_sheet(self, sheet: dict[str, Any]) -> None:
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO ft_sheets(sheet_no, festival_key, festival_id, festival_name, version, "
                "status, old_text, venue, venue_tz, session_id, cross_check, applications, receipt_nos, "
                "consumption, history, display_mode, created_at, updated_at, data) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(sheet_no) DO UPDATE SET version=excluded.version, status=excluded.status, "
                "session_id=excluded.session_id, cross_check=excluded.cross_check, "
                "applications=excluded.applications, receipt_nos=excluded.receipt_nos, "
                "consumption=excluded.consumption, history=excluded.history, updated_at=excluded.updated_at, "
                "data=excluded.data",
                (sheet["sheet_no"], sheet["festival_key"], sheet.get("festival_id"),
                 sheet.get("festival_name", ""), sheet.get("version", 1), sheet["status"],
                 sheet.get("old_text", ""), sheet.get("venue", ""), sheet.get("venue_tz", ""),
                 sheet.get("session_id"), json.dumps(sheet.get("cross_check", {}), ensure_ascii=False),
                 json.dumps(sheet.get("applications", []), ensure_ascii=False),
                 json.dumps(sheet.get("receipt_nos", []), ensure_ascii=False),
                 json.dumps(sheet.get("consumption"), ensure_ascii=False) if sheet.get("consumption") else None,
                 json.dumps(sheet.get("history", []), ensure_ascii=False),
                 sheet.get("display_mode", "new"), sheet["created_at"], sheet["updated_at"],
                 json.dumps(sheet, ensure_ascii=False)),
            )

    def get_sheet(self, sheet_no: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT data FROM ft_sheets WHERE sheet_no=?", (sheet_no,)).fetchone()
            return json.loads(row[0]) if row else None

    def get_latest_sheet_for_key(self, festival_key: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM ft_sheets WHERE festival_key=? ORDER BY version DESC, rowid DESC LIMIT 1",
                (festival_key,),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def list_sheets(self, status: str | None = None, festival_id: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT data FROM ft_sheets WHERE 1=1"
        args: list[Any] = []
        if status:
            sql += " AND status=?"
            args.append(status)
        if festival_id is not None:
            sql += " AND festival_id=?"
            args.append(festival_id)
        sql += " ORDER BY rowid"
        with self._db() as db:
            return [json.loads(r[0]) for r in db.execute(sql, args).fetchall()]

    # ---- 申请 ----
    def insert_application(self, app: dict[str, Any]) -> None:
        with self._db(write=True) as db:
            db.execute(
                "INSERT INTO ft_applications(app_no, idem_key, festival_key, channel, submitter, "
                "source_module, source_id, raw_text, venue, slot, parse_status, reasons, session_id, "
                "state, seq, submitted_at, data) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (app["app_no"], app["idem_key"], app["festival_key"], app.get("channel", "manual"),
                 app.get("submitter", ""), app.get("source_module"), app.get("source_id"),
                 app.get("raw_text", ""), app.get("venue", ""),
                 json.dumps(app["slot"], ensure_ascii=False) if app.get("slot") else None,
                 app.get("parse_status", "received"),
                 json.dumps(app.get("reasons", []), ensure_ascii=False), app.get("session_id"),
                 app.get("state", "received"), app.get("seq", 0), app["submitted_at"],
                 json.dumps(app, ensure_ascii=False)),
            )

    def get_application_by_idem(self, idem_key: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT data FROM ft_applications WHERE idem_key=?", (idem_key,)).fetchone()
            return json.loads(row[0]) if row else None

    def get_application(self, app_no: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT data FROM ft_applications WHERE app_no=?", (app_no,)).fetchone()
            return json.loads(row[0]) if row else None

    def update_application_state(self, app_no: str, state: str, session_id: str | None) -> None:
        with self._db(write=True) as db:
            db.execute("UPDATE ft_applications SET state=?, session_id=? WHERE app_no=?",
                       (state, session_id, app_no))
            row = db.execute("SELECT data FROM ft_applications WHERE app_no=?", (app_no,)).fetchone()
            if row:
                data = json.loads(row[0])
                data["state"] = state
                data["session_id"] = session_id
                db.execute("UPDATE ft_applications SET data=? WHERE app_no=?",
                           (json.dumps(data, ensure_ascii=False), app_no))

    def list_applications(self, festival_key: str | None = None) -> list[dict[str, Any]]:
        if festival_key:
            with self._db() as db:
                rows = db.execute(
                    "SELECT data FROM ft_applications WHERE festival_key=? ORDER BY seq, rowid",
                    (festival_key,),
                ).fetchall()
        else:
            with self._db() as db:
                rows = db.execute("SELECT data FROM ft_applications ORDER BY seq, rowid").fetchall()
        return [json.loads(r[0]) for r in rows]

    # ---- 办结回执（不可变）----
    def insert_completion_receipt(self, receipt: dict[str, Any]) -> None:
        with self._db(write=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO ft_completion_receipts(receipt_no, module, entry_id, entry_name, "
                "action, adopted_date, adopted_text, status, sheet_no, created_at, data) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (receipt["receipt_no"], receipt["module"], receipt["entry_id"],
                 receipt.get("entry_name", ""), receipt.get("action", ""),
                 receipt.get("adopted_date", ""), receipt.get("adopted_text", ""),
                 receipt.get("status", ""), receipt.get("sheet_no"), receipt["created_at"],
                 json.dumps(receipt, ensure_ascii=False)),
            )

    def list_completion_receipts(self, module: str | None = None, entry_id: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT data FROM ft_completion_receipts WHERE 1=1"
        args: list[Any] = []
        if module:
            sql += " AND module=?"
            args.append(module)
        if entry_id is not None:
            sql += " AND entry_id=?"
            args.append(entry_id)
        sql += " ORDER BY rowid"
        with self._db() as db:
            return [json.loads(r[0]) for r in db.execute(sql, args).fetchall()]


schedule_repo = ScheduleRepository()
