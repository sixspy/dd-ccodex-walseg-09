"""投喂作业：扫页、记账、隔离。

walseg-09 起，压缩标志撒谎页（``COMPRESS_LIE``）走**路径甲**口径：

* 解码闸口无状态判定为压缩标志与载荷实情不符；
* 当页当场拒收，作业页行记 ``reject/COMPRESS_LIE``，预览为空；
* **不向 quarantine_rows 写入任何原始载荷副本**；
* 正式段卷 ``used_pages`` 零增，零好页作业不产生 segment_files 行；
* 仅原子累计 ``compress_lie_counters`` 标志失实拒译数，并写
  ``compress_lie_reject`` 日志，提示源端清除压缩位后重传。

其余畸形页（CRC、魔数、长度等）维持既有隔离廊留证行为，两条口径不混用。

整个作业的记账在**单个 SQLite 事务/连接**内完成（一次提交），配合
``SqliteStore.pipeline_lock`` 进程内串行，保证连番压测下既快又不出现
并发双升格或写锁错误。
"""

from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass

from walseg.wal.compression import CODE_COMPRESS_LIE, PATH_JIA_RULE, REMEDIATION_TEXT
from walseg.store.repos import (
    CompressLieRepo,
    IngestRepo,
    JournalRepo,
    QuarantineRepo,
    SegmentRepo,
    VolumeRepo,
)
from walseg.store.sqlite_store import SqliteStore
from walseg.wal.page_codec import summarize_records
from walseg.wal.segment_scan import scan_segment_bytes


@dataclass(slots=True)
class IngestOutcome:
    job_key: str
    good_pages: int
    bad_pages: int
    state: str
    compress_lie_pages: int = 0
    compress_lie_total: int = 0
    rule_path: str = PATH_JIA_RULE
    remediation: str = ""


class IngestPipeline:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store
        self.jobs = IngestRepo(store)
        self.volumes = VolumeRepo(store)
        self.segments = SegmentRepo(store)
        self.journal = JournalRepo(store)
        self.quarantine = QuarantineRepo(store)
        self.compress_lie = CompressLieRepo(store)

    def run(
        self,
        operator_id: int,
        vol_key: str,
        source_name: str,
        raw: bytes,
        strict_crc: bool = True,
    ) -> IngestOutcome:
        # 单进程内串行化整条作业：并发双路上传同一撒谎页时，两路都只走拒收计数，
        # 不存在 check-then-act 双升格窗口；SQLite 事务 + UPSERT 再兜住跨连接竞争。
        with self.store.serialized_pipeline():
            with self.store.connection() as conn:
                return self._account(conn, operator_id, vol_key, source_name, raw, strict_crc)

    def _account(
        self,
        conn: sqlite3.Connection,
        operator_id: int,
        vol_key: str,
        source_name: str,
        raw: bytes,
        strict_crc: bool,
    ) -> IngestOutcome:
        volume = self.volumes.by_key(vol_key, conn)
        if volume is None:
            raise ValueError("段卷不存在")
        volume_id = int(volume["id"])
        job_key = f"ing-{secrets.token_hex(6)}"
        job_id = self.jobs.create_job(job_key, operator_id, volume_id, source_name, conn)
        rows = scan_segment_bytes(raw, strict_crc=strict_crc)
        good = 0
        bad = 0
        lie_pages = 0
        max_epoch = 0
        max_lsn = 0
        for row in rows:
            if row.ok and row.page is not None:
                good += 1
                header = row.page.header
                max_epoch = max(max_epoch, header.epoch)
                max_lsn = max(max_lsn, header.lsn)
                preview = summarize_records(row.page.records)
                self.jobs.add_page_row(
                    job_id, row.index, header.lsn, "accept", None, preview, conn
                )
                continue

            bad += 1
            code = row.code or "UNKNOWN"
            if code == CODE_COMPRESS_LIE:
                # 路径甲：当场拒收 + 只计数；不保留原始页字节，不进隔离廊。
                lie_pages += 1
                self.jobs.add_page_row(
                    job_id, row.index, None, "reject", CODE_COMPRESS_LIE, [], conn
                )
                self.compress_lie.increment(volume_id, job_key, row.index, conn)
                continue

            # 其他页级畸形：维持隔离廊留证（含原始十六进制片段）的既有口径。
            self.jobs.add_page_row(job_id, row.index, None, "reject", code, [], conn)
            chunk = raw[row.offset : row.offset + 512] if row.offset + 512 <= len(raw) else b""
            self.quarantine.add(volume_id, row.index, code, chunk.hex(), conn)

        state = "done" if bad == 0 else "done_with_rejects"
        self.jobs.finish_job(job_id, state, good, bad, conn)

        # 正式段卷账实：used_pages 只随真正接受的好页递增；
        # 零好页（例如整批都是压缩撒谎页）不产生 segment_files 行，正式卷零增。
        if good > 0:
            self.volumes.bump_used_pages(volume_id, good, conn)
            self.segments.upsert_segment(
                volume_id,
                seg_no=max_epoch or 1,
                epoch=max_epoch or 1,
                path_label=source_name,
                byte_size=len(raw),
                page_count=good,
                formal_status="formal" if bad == 0 else "mixed",
                conn=conn,
            )

        page_count = good + bad
        self.journal.append(
            volume_id,
            max_epoch or 1,
            max_lsn,
            "ingest",
            f"{source_name}:{good}/{page_count}",
            conn,
        )
        if lie_pages > 0:
            # 日志面显式留痕：标志失实拒译数与处置要求，便于值班在日志册核对。
            self.journal.append(
                volume_id,
                max_epoch or 1,
                max_lsn,
                "compress_lie_reject",
                (
                    f"COMPRESS_LIE x{lie_pages} job={job_key} "
                    f"压缩标志失实当场拒收，正式段卷零增且未留存载荷副本；{REMEDIATION_TEXT}"
                ),
                conn,
            )

        lie_total = self.compress_lie.count_for_volume(volume_id, conn)
        return IngestOutcome(
            job_key=job_key,
            good_pages=good,
            bad_pages=bad,
            state=state,
            compress_lie_pages=lie_pages,
            compress_lie_total=lie_total,
            rule_path=PATH_JIA_RULE,
            remediation=REMEDIATION_TEXT if lie_pages else "",
        )
