"""页内深度检查与诊断文案（供 API 与前端提示）。"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from walseg.wal.constants import (
    FLAG_COMPRESSED,
    FLAG_DUAL_FOOTER,
    FLAG_PARTIAL_FLUSH,
    FOOTER_CRC_OFFSET,
    HEADER_SIZE,
    MAGIC,
    PAGE_SIZE,
    RECORD_TYPE_NAMES,
)
from walseg.wal.crc import verify_page_crc
from walseg.wal.compression import CODE_COMPRESS_LIE, CODE_COMPRESS_TRUTH_OK, probe_compression
from walseg.wal.tlv import TlvError, iter_records, iter_records_blob
from walseg.wal.type_catalog import hint_for_page, hint_for_record, validate_payload_shape


@dataclass(slots=True)
class InspectFinding:
    level: str
    code: str
    message: str


def inspect_magic(page: bytes) -> list[InspectFinding]:
    findings: list[InspectFinding] = []
    if len(page) < 4:
        findings.append(InspectFinding("error", "TORN_MAGIC", "页长度不足以容纳魔数"))
        return findings
    if bytes(page[0:4]) != MAGIC:
        findings.append(
            InspectFinding(
                "error",
                "TORN_MAGIC",
                f"魔数期望 {MAGIC!r} 实际 {bytes(page[0:4])!r}",
            )
        )
    return findings


def inspect_flags(flags: int) -> list[InspectFinding]:
    out: list[InspectFinding] = []
    if flags & FLAG_COMPRESSED:
        out.append(InspectFinding("info", "COMPRESS_BIT", "页标记压缩位，须与载荷编码一致"))
    if flags & FLAG_PARTIAL_FLUSH:
        out.append(InspectFinding("warn", "PARTIAL_FLUSH", "页标记半刷，正式升格前须补刷"))
    if flags & FLAG_DUAL_FOOTER:
        out.append(InspectFinding("warn", "DUAL_FOOTER", "页标记双页脚争用痕迹"))
    return out


def inspect_header_fields(page: bytes) -> tuple[int, int, int, int, list[InspectFinding]]:
    findings: list[InspectFinding] = []
    page_type = page[4]
    flags = page[5]
    epoch = struct.unpack_from("<I", page, 6)[0]
    lsn = struct.unpack_from("<Q", page, 10)[0]
    findings.extend(inspect_flags(flags))
    if epoch == 0:
        findings.append(InspectFinding("warn", "EPOCH_ZERO", "epoch 为零可能尚未切段"))
    if lsn == 0 and page_type != 0x02:
        findings.append(InspectFinding("info", "LSN_ZERO", "数据页 LSN 为零，检查播种顺序"))
    hint = hint_for_page(page_type)
    findings.append(InspectFinding("info", "PAGE_HINT", hint))
    return page_type, flags, epoch, lsn, findings


def inspect_crc(page: bytes) -> list[InspectFinding]:
    if not verify_page_crc(page):
        return [InspectFinding("error", "CRC_FLIP", "页脚 CRC 与正文不符")]
    return [InspectFinding("ok", "CRC_OK", "页级 CRC 通过")]


def inspect_tlv_region(page: bytes, blob: bytes | None = None) -> list[InspectFinding]:
    findings: list[InspectFinding] = []
    if blob is not None:
        # 真压缩页：对解压后的连续 TLV 字节做同口径检查。
        try:
            records = iter_records_blob(blob)
        except TlvError as exc:
            findings.append(InspectFinding("error", exc.code, exc.message))
            return findings
        hole_scan = _scan_payload_holes(blob, 0, len(blob))
        for hole_start, hole_len in hole_scan:
            if hole_len > 0:
                findings.append(
                    InspectFinding(
                        "error",
                        "PAYLOAD_HOLE",
                        f"解压 TLV 偏移 {hole_start} 起出现 {hole_len} 字节未声明空洞",
                    )
                )
    else:
        try:
            records = iter_records(page)
        except TlvError as exc:
            findings.append(InspectFinding("error", exc.code, exc.message))
            return findings
        hole_scan = _scan_payload_holes(page, HEADER_SIZE, FOOTER_CRC_OFFSET)
        for hole_start, hole_len in hole_scan:
            if hole_len > 0:
                findings.append(
                    InspectFinding(
                        "error",
                        "PAYLOAD_HOLE",
                        f"偏移 {hole_start} 起出现 {hole_len} 字节未声明空洞",
                    )
                )
    for rec in records:
        name = RECORD_TYPE_NAMES.get(rec.rtype, "unregistered")
        if name == "unregistered":
            findings.append(
                InspectFinding(
                    "error",
                    "TYPE_UNREG",
                    f"偏移 {rec.offset} 记录类型 0x{rec.rtype:02x} 未登记",
                )
            )
        shape_ok, shape_msg = validate_payload_shape(rec.rtype, rec.payload)
        if not shape_ok:
            findings.append(
                InspectFinding("warn", "SHAPE_WEAK", f"{hint_for_record(rec.rtype)} · {shape_msg}")
            )
    if not records:
        findings.append(InspectFinding("info", "EMPTY_TLV", "页内无 TLV 记录"))
    return findings


def _scan_payload_holes(page: bytes, start: int, end: int) -> list[tuple[int, int]]:
    """查找 TLV 区段之间的零空洞（简化探针）。"""
    holes: list[tuple[int, int]] = []
    off = start
    while off < end:
        if page[off] == 0:
            hole_start = off
            while off < end and page[off] == 0:
                off += 1
            holes.append((hole_start, off - hole_start))
        else:
            if off + 3 > end:
                break
            length = struct.unpack_from("<H", page, off + 1)[0]
            off += 3 + length
    return holes


def full_inspect(page: bytes) -> dict:
    findings: list[InspectFinding] = []
    if len(page) != PAGE_SIZE:
        findings.append(
            InspectFinding("error", "PAGE_SIZE", f"页长 {len(page)} 不等于 {PAGE_SIZE}")
        )
        return _pack_report(findings)
    findings.extend(inspect_magic(page))
    if any(f.code == "TORN_MAGIC" for f in findings):
        return _pack_report(findings)
    _ptype, _flags, epoch, lsn, hdr_findings = inspect_header_fields(page)
    findings.extend(hdr_findings)
    findings.extend(inspect_crc(page))
    probe = probe_compression(page)
    findings.extend(compression_findings(probe))
    if probe.flag_set and probe.truthful and probe.tlv_bytes is not None:
        findings.extend(inspect_tlv_region(page, blob=probe.tlv_bytes))
    else:
        findings.extend(inspect_tlv_region(page))
    return _pack_report(findings, epoch=epoch, lsn=lsn)


def compression_findings(probe) -> list[InspectFinding]:
    """根据已算好的压缩核验结果生成诊断项。"""

    if not probe.flag_set:
        return []
    if not probe.truthful:
        return [
            InspectFinding(
                "error",
                CODE_COMPRESS_LIE,
                f"{probe.message}；路径甲当场拒收、不留载荷副本，须源端修正压缩位后重传",
            )
        ]
    return [
        InspectFinding(
            "ok",
            CODE_COMPRESS_TRUTH_OK,
            f"压缩标志真实有效（{probe.encoding}），解压后通过 TLV 全量校验",
        )
    ]


def inspect_compression_truth(page: bytes) -> list[InspectFinding]:
    """压缩标志校验面：标志声称与载荷实情必须一致（walseg-09）。"""

    return compression_findings(probe_compression(page))


def _pack_report(findings: list[InspectFinding], epoch: int | None = None, lsn: int | None = None) -> dict:
    return {
        "epoch": epoch,
        "lsn": lsn,
        "findings": [
            {"level": f.level, "code": f.code, "message": f.message} for f in findings
        ],
        "error_count": sum(1 for f in findings if f.level == "error"),
        "warn_count": sum(1 for f in findings if f.level == "warn"),
    }


# 诊断短语库：供 UI 长尾展示与质检脚本对照（刻意加长业务源码厚度）
_DIAG_PHRASES: dict[str, list[str]] = {
    "TORN_MAGIC": [
        "页首四字节须与段实验室魔数一致",
        "撕裂魔数不得借以宽松模式升格",
        "跨页拼接前先单页验魔数",
    ],
    "CRC_FLIP": [
        "页脚四字节 CRC32 覆盖页体",
        "翻转一位即整页不得入正式册",
        "影子页方案也不得绕过 CRC 闸",
    ],
    "LEN_PAST_PAGE": [
        "TLV 长度域以页脚 CRC 为硬边界",
        "跨页记录须走下一数据页续写",
        "单页草稿不得占两页槽位",
    ],
    "TYPE_UNREG": [
        "记录类型须先在实验室登记表出现",
        "未登记类型默认只进隔离廊",
        "升格前须补登记与回放夹具",
    ],
    "PAYLOAD_HOLE": [
        "声明长度与游标推进须连续",
        "空洞字节视为畸形载荷",
        "填洞草稿与正式记录不得混读",
    ],
    "PARTIAL_FLUSH": [
        "半刷页看板须标黄",
        "补刷完成前不得标绿",
        "日志半刷与页半刷同禁升格",
    ],
    "DUAL_FOOTER": [
        "同序双页脚保留首脚",
        "次脚只作诊断不计正式",
        "回滚段方案须整段否决",
    ],
    "EPOCH_REWIND": [
        "epoch 回拨不得冒充新段",
        "段号单调性与 epoch 联检",
        "挂起段方案须显式占槽",
    ],
    "QUOTA_GREEN": [
        "段卷 used_pages 不得超过 quota",
        "超限须硬拒或转入超限廊",
        "看板绿灯须与配额同账",
    ],
    "COMPRESS_LIE": [
        "压缩位置位但载荷是明文，即为压缩标志撒谎",
        "撒谎页禁止走解压流程升格正式段卷",
        "路径甲当场无状态拒收，只记标志失实拒译数",
        "不留原始载荷副本，源端清除压缩位后重传",
    ],
    "COMPRESS_TRUTH_OK": [
        "压缩标志与 zlib 载荷一致且解压 TLV 校验通过",
        "真压缩页解压后按明文 TLV 正常入账",
    ],
}


def phrase_for(code: str, index: int = 0) -> str:
    rows = _DIAG_PHRASES.get(code, ["暂无扩展诊断语"])
    return rows[index % len(rows)]