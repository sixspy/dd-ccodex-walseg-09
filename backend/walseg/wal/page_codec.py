"""定长页打包与解析。"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from walseg.wal.constants import (
    FLAG_COMPRESSED,
    FOOTER_CRC_OFFSET,
    HEADER_SIZE,
    MAGIC,
    PAGE_SIZE,
    RECORD_TYPE_NAMES,
)
from walseg.wal.compression import (
    CODE_COMPRESS_LIE,
    compress_tlv_blob,
    probe_compression,
)
from walseg.wal.crc import crc32_bytes, verify_page_crc
from walseg.wal.tlv import TlvError, TlvRecord, iter_records, iter_records_blob, pack_record


@dataclass(slots=True)
class PageHeader:
    magic: bytes
    page_type: int
    flags: int
    epoch: int
    lsn: int


@dataclass(slots=True)
class WalPage:
    header: PageHeader
    records: list[TlvRecord]
    raw: bytes
    crc_ok: bool
    compressed: bool = False
    compression_encoding: str | None = None


class PageCodecError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_header(page: bytes) -> PageHeader:
    if len(page) != PAGE_SIZE:
        raise PageCodecError("PAGE_SIZE", f"页长应为 {PAGE_SIZE}")
    magic = bytes(page[0:4])
    if magic != MAGIC:
        raise PageCodecError("TORN_MAGIC", f"魔数异常: {magic!r}")
    page_type = page[4]
    flags = page[5]
    epoch = struct.unpack_from("<I", page, 6)[0]
    lsn = struct.unpack_from("<Q", page, 10)[0]
    return PageHeader(magic=magic, page_type=page_type, flags=flags, epoch=epoch, lsn=lsn)


def encode_page(
    page_type: int,
    epoch: int,
    lsn: int,
    records: list[tuple[int, bytes]],
    flags: int = 0,
    compress_payload: bool = False,
) -> bytes:
    buf = bytearray(PAGE_SIZE)
    buf[0:4] = MAGIC
    buf[4] = page_type & 0xFF
    buf[5] = flags & 0xFF
    struct.pack_into("<I", buf, 6, epoch & 0xFFFFFFFF)
    struct.pack_into("<Q", buf, 10, lsn & 0xFFFFFFFFFFFFFFFF)
    if compress_payload:
        # 按 walseg-09 固定契约：先把 TLV 记录连续打包，再 zlib 压缩进记录区，
        # 并置压缩标志；压缩流之后的字节保持零填充。
        tlv_blob = b"".join(pack_record(rtype, payload) for rtype, payload in records)
        if len(tlv_blob) > FOOTER_CRC_OFFSET - HEADER_SIZE:
            raise PageCodecError("LEN_PAST_PAGE", "TLV 记录序列超过页容量")
        compressed = compress_tlv_blob(tlv_blob)
        if len(compressed) > FOOTER_CRC_OFFSET - HEADER_SIZE:
            raise PageCodecError("COMPRESS_TOO_LARGE", "压缩后载荷仍超出页 TLV 区")
        buf[HEADER_SIZE : HEADER_SIZE + len(compressed)] = compressed
        buf[5] = (buf[5] | FLAG_COMPRESSED) & 0xFF
    else:
        off = HEADER_SIZE
        for rtype, payload in records:
            chunk = pack_record(rtype, payload)
            if off + len(chunk) > FOOTER_CRC_OFFSET:
                raise PageCodecError("LEN_PAST_PAGE", "记录序列超过页容量")
            buf[off : off + len(chunk)] = chunk
            off += len(chunk)
    crc = crc32_bytes(bytes(buf[:FOOTER_CRC_OFFSET]))
    struct.pack_into("<I", buf, FOOTER_CRC_OFFSET, crc)
    return bytes(buf)


def decode_page(page: bytes, strict_crc: bool = True) -> WalPage:
    header = parse_header(page)
    crc_ok = verify_page_crc(page)
    if strict_crc and not crc_ok:
        raise PageCodecError("CRC_FLIP", "页脚 CRC 与正文不符")
    compressed = False
    compression_encoding: str | None = None
    if header.flags & FLAG_COMPRESSED:
        # walseg-09 闸口：压缩标志必须与载荷实情一致。撒谎页在此无状态拒收，
        # 绝不允许落入后续解压/升格流程。
        probe = probe_compression(page)
        if not probe.truthful:
            raise PageCodecError(
                CODE_COMPRESS_LIE,
                probe.message or "压缩标志与载荷实情不符（明文冒充压缩页）",
            )
        try:
            records = iter_records_blob(probe.tlv_bytes or b"")
        except TlvError as exc:
            raise PageCodecError(exc.code, exc.message) from exc
        compressed = True
        compression_encoding = probe.encoding
    else:
        try:
            records = iter_records(page)
        except TlvError as exc:
            raise PageCodecError(exc.code, exc.message) from exc
    for rec in records:
        if rec.rtype not in RECORD_TYPE_NAMES and rec.rtype not in (0x00, 0xFF):
            raise PageCodecError("TYPE_UNREG", f"未登记记录类型 0x{rec.rtype:02x}")
    return WalPage(
        header=header,
        records=records,
        raw=page,
        crc_ok=crc_ok,
        compressed=compressed,
        compression_encoding=compression_encoding,
    )


def summarize_records(records: list[TlvRecord]) -> list[dict]:
    rows: list[dict] = []
    for item in records:
        name = RECORD_TYPE_NAMES.get(item.rtype, f"unknown_{item.rtype:02x}")
        preview = item.payload[:32].hex()
        rows.append(
            {
                "offset": item.offset,
                "rtype": item.rtype,
                "rtype_name": name,
                "length": len(item.payload),
                "preview_hex": preview,
            }
        )
    return rows
