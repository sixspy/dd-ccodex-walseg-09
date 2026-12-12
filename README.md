# WAL 段实验室 · walseg

## 所属领域

- **领域**：系统与存储
- **子方向**：畸形字节流对抗编解码
- **场景**：数据库 WAL 段文件（512 字节定长页、TLV 变长记录、页脚 CRC）

## 一键起栈

```bash
docker compose up -d --build
```

浏览器访问 `http://127.0.0.1:15419/`。

环境变量：`WALSEG_DB` 默认 `data/walseg.sqlite`（容器内为 `/data/walseg.sqlite`）。

## 开发自检

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=backend WALSEG_DB=data/walseg.sqlite WALSEG_FIXTURES=fixtures \
  .venv/bin/python -m uvicorn walseg.app:app --port 15411
.venv/bin/python -m pytest -q
.venv/bin/python scripts/count_loc.py
```

## 登录

- 账号：`walseg01`
- 密码：`walseg01`
- 备用值班账号：`walseg02 / walseg02`（回放值班乙）

## 主链路

段卷列表 → 字节投喂 → TLV 解码预览 → 回放日志册。页级畸形由编解码层拒收或隔离，正式段与隔离廊分册记账。

## walseg-09 · 压缩标志撒谎（已接线 · 路径甲）

样本 `fixtures/pages/WS-CMP-09.bin`：页头 `flags` 的压缩位 `0x01` 置位，
载荷实为未经压缩的明文 TLV，CRC 有效。引擎在 `walseg/wal/compression.py`
做无状态压缩真实性核验（zlib 契约 + 解压后 TLV 全量解析），撒谎页在
`decode_page` 闸口判 `COMPRESS_LIE` 当场拒收。

实验台就该类页**选定路径甲并锁定**：当场无状态拒收、**不留原始载荷副本**、
正式段卷零增、只累计 `compress_lie_counters` 标志失实拒译数并写
`compress_lie_reject` 日志，由源端清除压缩位（样本
`fixtures/pages/WS-CMP-09-cleared.bin`）或按 zlib 契约重压缩后重传。
不启用路径乙的隔离廊留证/值班修订版本流程，两条口径不混用。

三表面同账：解码预览红判 `COMPRESS_LIE`（无解压齐套绿标）、段卷
`used_pages`/`segment_files` 零增、`/api/compress-lie/stats` 与看板计数一致。

复现与验收：

```bash
PYTHONPATH=backend .venv/bin/python scripts/build_ws_cmp_09.py   # 生成三份样本并自检
.venv/bin/python -m pytest tests/test_walseg_09_compress_lie.py -q
.venv/bin/python scripts/walseg09_acceptance.py                  # 自起 uvicorn：28 项 HTTP/并发/压测/库级对账
```

详见 [WALSEG-09.md](WALSEG-09.md) 与 `WALSEG-09-acceptance.log`。

## 页面导航

顶部导航四个收工可见页面：**段卷**（卷账与压缩失实计数）、**投喂**
（上传作业结果与拒收指引）、**日志**（含 `compress_lie_reject` 留痕）、
**解码**（扫页红/绿判定与 15 切口接线表）；未登录先见**值班登录**页。
