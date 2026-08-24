# Sprint 2 数据工程评测集

本评测集仅包含合成数据，用于回归验证解析、Chunk 完整性、质量评分、去重、Parent-Child 映射和 OCR 不可用行为。合成组织为“华东示例制造有限公司”，文档号为 `EVAL-POLICY-2026`，设备为 `ZX-900`。

## 冻结分布

| 类别 | dev | validation | final | 总数 |
| --- | ---: | ---: | ---: | ---: |
| parsing | 4 | 2 | 2 | 8 |
| chunk_integrity | 2 | 1 | 2 | 5 |
| quality_score | 2 | 1 | 1 | 4 |
| dedup | 2 | 1 | 1 | 4 |
| parent_child | 2 | 2 | 1 | 5 |
| ocr_unavailable | 2 | 1 | 1 | 4 |
| 合计 | 14 | 8 | 8 | 30 |

`final` 文件只进行 L1 结构校验和哈希冻结，未获受保护环境批准不得执行。

## Fixture 生成

```bash
uv run --project apps/data-worker python scripts/evaluation/generate_sprint2_fixtures.py \
  --output docs/evaluation/fixtures/sprint2
```

生成器固定 PDF 元数据与 Office ZIP 成员顺序/时间戳。已存在文件与应生成字节不同时会退出 `2`；只有明确的 `--replace` 才允许替换。

## 校验

```bash
python3 scripts/validate_sprint2_data_engineering.py
```
