"""仓储读写。

写方法均支持传入外部 ``conn``：投喂管线把整个作业的记账放进一个事务
（单连接、单次提交），避免逐页新开连接/逐语句 fsync 造成的写放大；
不传 ``conn`` 时保持原有「每次调用独立连接」行为，供其他调用方使用。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from walseg.store.sqlite_store import SqliteStore


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _execute(store: SqliteStore, sql: str, params: tuple = (), conn: sqlite3.Connection | None = None):
    if conn is not None:
        return conn.execute(sql, params)
    return store.execute(sql, params)


def _fetchone(
    store: SqliteStore,
    sql: str,
    params: tuple = (),
    conn: sqlite3.Connection | None = None,
) -> sqlite3.Row | None:
    if conn is not None:
        return conn.execute(sql, params).fetchone()
    return store.fetchone(sql, params)


def _fetchall(
    store: SqliteStore,
    sql: str,
    params: tuple = (),
    conn: sqlite3.Connection | None = None,
) -> list[sqlite3.Row]:
    if conn is not None:
        return list(conn.execute(sql, params).fetchall())
    return store.fetchall(sql, params)


class OperatorRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def by_login(self, login: str):
        return self.store.fetchone("SELECT * FROM operators WHERE login = ?", (login,))

    def insert(self, login: str, display_name: str, password_hash: str, role: str = "loader") -> int:
        self.store.execute(
            "INSERT INTO operators(login, display_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
            (login, display_name, password_hash, role, utc_now()),
        )
        row = self.store.fetchone("SELECT id FROM operators WHERE login = ?", (login,))
        return int(row["id"]) if row else 0


class SessionRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def save(self, token: str, operator_id: int, expires_at: str) -> None:
        self.store.execute(
            "INSERT OR REPLACE INTO sessions(token, operator_id, expires_at) VALUES (?,?,?)",
            (token, operator_id, expires_at),
        )

    def get(self, token: str):
        return self.store.fetchone("SELECT * FROM sessions WHERE token = ?", (token,))


class VolumeRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def list_volumes(self) -> list[dict[str, Any]]:
        rows = self.store.fetchall("SELECT * FROM segment_volumes ORDER BY vol_key")
        return [dict(row) for row in rows]

    def by_key(self, vol_key: str, conn: sqlite3.Connection | None = None):
        return _fetchone(
            self.store,
            "SELECT * FROM segment_volumes WHERE vol_key = ?",
            (vol_key,),
            conn,
        )

    def bump_used_pages(self, volume_id: int, delta: int, conn: sqlite3.Connection | None = None) -> None:
        _execute(
            self.store,
            "UPDATE segment_volumes SET used_pages = used_pages + ? WHERE id = ?",
            (delta, volume_id),
            conn,
        )


class SegmentRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def list_for_volume(self, volume_id: int) -> list[dict[str, Any]]:
        rows = self.store.fetchall(
            "SELECT * FROM segment_files WHERE volume_id = ? ORDER BY seg_no",
            (volume_id,),
        )
        return [dict(row) for row in rows]

    def upsert_segment(
        self,
        volume_id: int,
        seg_no: int,
        epoch: int,
        path_label: str,
        byte_size: int,
        page_count: int,
        formal_status: str,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _execute(
            self.store,
            """
            INSERT INTO segment_files(volume_id, seg_no, epoch, path_label, byte_size, page_count, formal_status)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(volume_id, seg_no) DO UPDATE SET
                epoch=excluded.epoch,
                path_label=excluded.path_label,
                byte_size=excluded.byte_size,
                page_count=excluded.page_count,
                formal_status=excluded.formal_status
            """,
            (volume_id, seg_no, epoch, path_label, byte_size, page_count, formal_status),
            conn,
        )


class IngestRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def create_job(
        self,
        job_key: str,
        operator_id: int,
        volume_id: int,
        source_name: str,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        cur = _execute(
            self.store,
            """
            INSERT INTO ingest_jobs(job_key, operator_id, volume_id, source_name, state, created_at)
            VALUES (?,?,?,?,'running',?)
            """,
            (job_key, operator_id, volume_id, source_name, utc_now()),
            conn,
        )
        if conn is not None and cur is not None and cur.lastrowid:
            return int(cur.lastrowid)
        row = self.store.fetchone("SELECT id FROM ingest_jobs WHERE job_key = ?", (job_key,))
        return int(row["id"]) if row else 0

    def finish_job(
        self,
        job_id: int,
        state: str,
        good: int,
        bad: int,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _execute(
            self.store,
            """
            UPDATE ingest_jobs
            SET state = ?, good_pages = ?, bad_pages = ?, finished_at = ?
            WHERE id = ?
            """,
            (state, good, bad, utc_now(), job_id),
            conn,
        )

    def add_page_row(
        self,
        job_id: int,
        page_index: int,
        lsn: int | None,
        verdict: str,
        error_code: str | None,
        preview: list[dict],
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _execute(
            self.store,
            """
            INSERT INTO ingest_page_rows(job_id, page_index, lsn, verdict, error_code, preview_json)
            VALUES (?,?,?,?,?,?)
            """,
            (job_id, page_index, lsn, verdict, error_code, json.dumps(preview, ensure_ascii=False)),
            conn,
        )

    def job_detail(self, job_key: str) -> dict[str, Any] | None:
        job = self.store.fetchone("SELECT * FROM ingest_jobs WHERE job_key = ?", (job_key,))
        if job is None:
            return None
        pages = self.store.fetchall(
            "SELECT * FROM ingest_page_rows WHERE job_id = ? ORDER BY page_index",
            (job["id"],),
        )
        payload = dict(job)
        payload["pages"] = [dict(row) for row in pages]
        return payload


class JournalRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def append(
        self,
        volume_id: int,
        seg_no: int,
        lsn: int,
        action: str,
        detail: str = "",
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _execute(
            self.store,
            """
            INSERT INTO journal_entries(volume_id, seg_no, lsn, action, detail, created_at)
            VALUES (?,?,?,?,?,?)
            """,
            (volume_id, seg_no, lsn, action, detail, utc_now()),
            conn,
        )

    def list_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.store.fetchall(
            "SELECT * FROM journal_entries ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]


class QuarantineRepo:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def add(
        self,
        volume_id: int,
        page_index: int,
        error_code: str,
        raw_hex: str,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        _execute(
            self.store,
            """
            INSERT INTO quarantine_rows(volume_id, page_index, error_code, raw_hex, created_at)
            VALUES (?,?,?,?,?)
            """,
            (volume_id, page_index, error_code, raw_hex, utc_now()),
            conn,
        )

    def list_for_volume(self, volume_id: int) -> list[dict[str, Any]]:
        rows = self.store.fetchall(
            "SELECT * FROM quarantine_rows WHERE volume_id = ? ORDER BY id DESC",
            (volume_id,),
        )
        return [dict(row) for row in rows]


class CompressLieRepo:
    """walseg-09 路径甲：压缩标志失实拒译计数（只计数，不存页载荷）。"""

    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def increment(
        self,
        volume_id: int,
        job_key: str,
        page_index: int,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        """原子 +1，返回该卷累计拒译数（在作业事务连接内完成）。"""

        cur = _execute(
            self.store,
            """
            INSERT INTO compress_lie_counters(
                volume_id, reject_count, last_job_key, last_page_index, updated_at
            )
            VALUES (?, 1, ?, ?, ?)
            ON CONFLICT(volume_id) DO UPDATE SET
                reject_count = reject_count + 1,
                last_job_key = excluded.last_job_key,
                last_page_index = excluded.last_page_index,
                updated_at = excluded.updated_at
            """,
            (volume_id, job_key, page_index, utc_now()),
            conn,
        )
        if conn is not None and cur is not None:
            row = conn.execute(
                "SELECT reject_count FROM compress_lie_counters WHERE volume_id = ?",
                (volume_id,),
            ).fetchone()
            return int(row["reject_count"]) if row else 0
        row = self.store.fetchone(
            "SELECT reject_count FROM compress_lie_counters WHERE volume_id = ?",
            (volume_id,),
        )
        return int(row["reject_count"]) if row else 0

    def count_for_volume(
        self,
        volume_id: int,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        row = _fetchone(
            self.store,
            "SELECT reject_count FROM compress_lie_counters WHERE volume_id = ?",
            (volume_id,),
            conn,
        )
        return int(row["reject_count"]) if row else 0

    def stats(self) -> dict[str, Any]:
        rows = self.store.fetchall(
            """
            SELECT c.volume_id AS volume_id,
                   v.vol_key AS vol_key,
                   c.reject_count AS reject_count,
                   c.last_job_key AS last_job_key,
                   c.last_page_index AS last_page_index,
                   c.updated_at AS updated_at
              FROM compress_lie_counters c
              JOIN segment_volumes v ON v.id = c.volume_id
             ORDER BY c.volume_id
            """,
        )
        items = [dict(row) for row in rows]
        return {"items": items, "total": sum(int(item["reject_count"]) for item in items)}
