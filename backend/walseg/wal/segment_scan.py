"""段文件顺序扫页。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from walseg.wal.constants import FLAG_COMPRESSED, PAGE_SIZE
from walseg.wal.compression import probe_compression
from walseg.wal.page_codec import PageCodecError, WalPage, decode_page, summarize_records


@dataclass(slots=True)
class PageScanRow:
    index: int
    offset: int
    ok: bool
    code: str | None
    page: WalPage | None
    detail: str | None = None


def scan_segment_bytes(data: bytes, strict_crc: bool = True) -> list[PageScanRow]:
    rows: list[PageScanRow] = []
    if not data:
        return rows
    if len(data) % PAGE_SIZE != 0:
        extra = len(data) % PAGE_SIZE
        data = data[: len(data) - extra]
    for index, offset in enumerate(range(0, len(data), PAGE_SIZE)):
        chunk = data[offset : offset + PAGE_SIZE]
        try:
            page = decode_page(chunk, strict_crc=strict_crc)
            rows.append(PageScanRow(index=index, offset=offset, ok=True, code=None, page=page))
        except PageCodecError as exc:
            rows.append(
                PageScanRow(
                    index=index,
                    offset=offset,
                    ok=False,
                    code=exc.code,
                    page=None,
                    detail=exc.message,
                )
            )
    return rows


def scan_segment_file(path: Path, strict_crc: bool = True) -> list[PageScanRow]:
    return scan_segment_bytes(path.read_bytes(), strict_crc=strict_crc)


def scan_to_api(rows: list[PageScanRow], raw: bytes | None = None) -> list[dict]:
    """把扫页行序列化为解码预览 API 载荷。

    ``raw`` 可选：用于对失败页补跑无状态压缩核验，给出结构化的
    ``compression`` 判定（压缩标志校验面不得只靠 ok 布尔伪装）。
    """

    payload: list[dict] = []
    for row in rows:
        if row.ok and row.page is not None:
            header = row.page.header
            item = {
                "index": row.index,
                "offset": row.offset,
                "ok": True,
                "page_type": header.page_type,
                "epoch": header.epoch,
                "lsn": header.lsn,
                "flags": header.flags,
                "compress_flag": bool(header.flags & FLAG_COMPRESSED),
                "compressed": row.page.compressed,
                "compression_encoding": row.page.compression_encoding,
                "crc_ok": row.page.crc_ok,
                "records": summarize_records(row.page.records),
            }
            if row.page.compressed:
                item["compression"] = {
                    "flag_set": True,
                    "truthful": True,
                    "code": "COMPRESS_TRUTH_OK",
                    "encoding": row.page.compression_encoding,
                }
            payload.append(item)
        else:
            item = {
                "index": row.index,
                "offset": row.offset,
                "ok": False,
                "error_code": row.code,
                "error_message": row.detail or "",
            }
            if raw is not None:
                chunk = raw[row.offset : row.offset + PAGE_SIZE]
                if len(chunk) == PAGE_SIZE:
                    probe = probe_compression(chunk)
                    item["compress_flag"] = probe.flag_set
                    item["compression"] = probe.to_api()
            payload.append(item)
    return payload
