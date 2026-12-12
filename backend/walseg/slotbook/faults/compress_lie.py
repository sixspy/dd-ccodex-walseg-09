"""切口 09 · 页型 0xa9 · walseg-09。

主链路：压缩标志撒谎 → 禁解压、禁升正式。

实验台选定方案（锁定，不再更改，禁止与路径乙混用）：

* **路径甲 ``jia_stateless_reject``**：压缩标志字节撒谎的畸形页当场
  无状态拒收，不留原始载荷副本，正式段卷零增，只累计
  ``compress_lie_counters`` 标志失实拒译数；源端清除 ``FLAG_COMPRESSED``
  （或按 zlib 契约重新压缩）后重传。
"""

CUT_ID = 9
PAGE_TYPE = 0xa9
SLUG = 'compress_lie'
TITLE = '压缩位与明文不符'
SYMPTOM = '标压缩却落明文仍过闸'
H3_AXIS = "拒页 vs 隔离页卷"

# 选定并接线的处置口径（路径甲）。
RULE_PATH = "jia_stateless_reject"
RULE_VERSION = 1
CANONICAL_SAMPLE = "WS-CMP-09"
ERROR_CODE = "COMPRESS_LIE"


def wired() -> bool:
    return True
